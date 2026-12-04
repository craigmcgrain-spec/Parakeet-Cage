"""Offline speech recognition with sherpa-onnx and NVIDIA Parakeet TDT 0.6b v2.

The model is read from local disk; nothing here touches the network. sherpa-onnx
ships wheels for current CPython releases (3.15 included) and needs neither
PyTorch nor a GPU.

Words from your dictionary are passed to the decoder as *hotwords*: beam search
is biased toward them while it decodes, so a rare word can be recognised in the
first place instead of being repaired afterwards.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
import re
from typing import Iterable, List, Optional, Sequence

import numpy as np

from parakeet_cage import model_store

logger = logging.getLogger(__name__)

SAMPLE_RATE = 16000
# Parakeet degrades on very long single clips; split longer recordings at quiet points.
MAX_CHUNK_SECONDS = 20.0
MIN_CHUNK_SECONDS = 8.0
MAX_HOTWORDS = 500
DEFAULT_HOTWORDS_SCORE = 1.5


def default_search_paths() -> List[Path]:
    """Search order for the model: a dev copy inside the clone, then per-user storage."""
    return [
        Path(__file__).resolve().parent.parent / "models" / model_store.MODEL_DIR_NAME,
        model_store.user_model_dir(),
    ]


def resolve_local_model_path(custom_path: Optional[str] = None) -> Path:
    """Find the local directory holding the verified model.

    Existence is not enough: a truncated or half-extracted directory is rejected,
    so a broken copy can never shadow a usable one later in the search order.
    """
    candidates: List[Path] = []
    if custom_path:
        candidates.append(Path(custom_path).expanduser())
    candidates.extend(default_search_paths())

    seen = set()
    rejected = []
    for p in candidates:
        key = str(p)
        if key in seen:
            continue
        seen.add(key)
        check = model_store.check_weights(p)
        if check.ok:
            return p.resolve()
        rejected.append(f"  {check.detail}")

    raise FileNotFoundError(
        "The speech model is not installed.\n"
        + "\n".join(rejected)
        + "\n"
        + model_store.WEIGHTS_HINT
    )


def cache_dir() -> Path:
    root = os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache"
    return Path(root) / "parakeet-cage"


def write_bpe_vocab(tokens_path: Path, out_path: Path) -> Path:
    """Derive the BPE vocabulary sherpa-onnx needs to encode hotwords.

    The release ships `tokens.txt` (piece, id) but not SentencePiece's `.vocab`.
    Piece ids follow merge order, so `-id` is a usable score: the hotword encoder
    then prefers longer, earlier-learned pieces, as SentencePiece itself would.
    """
    lines = []
    for raw in Path(tokens_path).read_text(encoding="utf-8").splitlines():
        parts = raw.rsplit(" ", 1)
        if len(parts) != 2 or parts[0] in ("<blk>", "<unk>", "<pad>", "<s>", "</s>"):
            continue
        piece, index = parts
        lines.append(f"{piece}\t{-int(index)}")
    content = "\n".join(lines) + "\n"
    out_path = Path(out_path)
    if not out_path.is_file() or out_path.read_text(encoding="utf-8") != content:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = out_path.with_name(out_path.name + ".tmp")
        tmp.write_text(content, encoding="utf-8")
        os.replace(tmp, out_path)
    return out_path


_HOTWORD_UNSAFE = re.compile(r"[/\n\r\t]+")


def format_hotwords(words: Iterable[str], limit: int = MAX_HOTWORDS) -> str:
    """sherpa-onnx's per-stream hotword string: phrases separated by '/'."""
    seen = set()
    cleaned: List[str] = []
    for word in words:
        phrase = " ".join(_HOTWORD_UNSAFE.sub(" ", str(word)).split())
        if not phrase or phrase.casefold() in seen:
            continue
        seen.add(phrase.casefold())
        cleaned.append(phrase)
        if len(cleaned) >= limit:
            break
    return "/".join(cleaned)


def split_at_silences(
    samples: np.ndarray,
    sample_rate: int = SAMPLE_RATE,
    max_seconds: float = MAX_CHUNK_SECONDS,
    min_seconds: float = MIN_CHUNK_SECONDS,
) -> List[np.ndarray]:
    """Split long audio into chunks of at most `max_seconds`, cutting at the quietest point.

    Each cut is placed at the lowest-energy 100 ms window between `min_seconds`
    and `max_seconds` into the remaining audio, which is a pause between words in
    practice. Short audio comes back as a single chunk.
    """
    max_len = int(max_seconds * sample_rate)
    if len(samples) <= max_len:
        return [samples]
    window = sample_rate // 10
    chunks: List[np.ndarray] = []
    start = 0
    while len(samples) - start > max_len:
        lo = start + int(min_seconds * sample_rate)
        hi = start + max_len
        region = samples[lo:hi]
        n = len(region) // window
        if n == 0:
            cut = hi
        else:
            energy = (region[: n * window].astype(np.float64) ** 2).reshape(n, window).sum(axis=1)
            cut = lo + int(np.argmin(energy)) * window + window // 2
        chunks.append(samples[start:cut])
        start = cut
    chunks.append(samples[start:])
    return chunks


def _as_float32(audio) -> np.ndarray:
    """Accept float32 samples in [-1, 1] or raw 16-bit little-endian PCM bytes."""
    if isinstance(audio, (bytes, bytearray, memoryview)):
        return np.frombuffer(bytes(audio), dtype=np.int16).astype(np.float32) / 32768.0
    return np.asarray(audio, dtype=np.float32)


def _join(parts: Sequence[str]) -> str:
    return " ".join(part.strip() for part in parts if part and part.strip())


def _preload_onnxruntime() -> None:
    """Load the ONNX Runtime that ships with sherpa-onnx before sherpa-onnx itself.

    sherpa-onnx's extension finds `libonnxruntime.so` through `$ORIGIN`, i.e. only
    when both land in the same site-packages directory. On Fedora a venv keeps
    platform wheels in `lib64/` and pure ones in `lib/`, so the two can end up apart,
    and the loader then picks up a system `/lib64/libonnxruntime.so` of another
    version ("version `VERS_1.x' not found"). Loading the bundled copy first by
    absolute path makes the loader reuse it for that dependency (same soname).
    """
    import ctypes
    import importlib.metadata

    try:
        dist = importlib.metadata.distribution("sherpa-onnx-core")
    except importlib.metadata.PackageNotFoundError:
        return
    for entry in dist.files or ():
        if Path(str(entry)).name.startswith("libonnxruntime.so"):
            path = Path(dist.locate_file(entry))
            if path.is_file():
                try:
                    ctypes.CDLL(str(path), mode=ctypes.RTLD_GLOBAL)
                    logger.debug("Preloaded %s", path)
                except OSError as e:
                    logger.warning("Could not preload %s: %s", path, e)
                return


class Transcriber:
    """Wraps a sherpa-onnx offline recognizer for 16 kHz mono speech."""

    def __init__(self):
        self._recognizer = None
        self.hotwords_enabled = False

    def load(
        self,
        model_path: Optional[str] = None,
        device: str = "cpu",
        num_threads: int = 0,
        hotwords: bool = True,
        hotwords_score: float = DEFAULT_HOTWORDS_SCORE,
    ) -> None:
        """Build the recognizer from the local model directory."""
        _preload_onnxruntime()
        import sherpa_onnx

        model_dir = resolve_local_model_path(model_path)
        threads = num_threads or max(1, min(4, os.cpu_count() or 1))
        logger.info("Loading %s from %s (%d threads)", model_store.MODEL_DESCRIPTION, model_dir, threads)

        options = dict(
            encoder=str(model_dir / "encoder.int8.onnx"),
            decoder=str(model_dir / "decoder.int8.onnx"),
            joiner=str(model_dir / "joiner.int8.onnx"),
            tokens=str(model_dir / "tokens.txt"),
            num_threads=threads,
            sample_rate=SAMPLE_RATE,
            model_type="nemo_transducer",
            provider="cpu" if device in ("", "cpu") else device,
        )
        if hotwords:
            vocab = write_bpe_vocab(
                model_dir / "tokens.txt", cache_dir() / model_store.MODEL_DIR_NAME / "bpe.vocab"
            )
            options.update(
                decoding_method="modified_beam_search",
                hotwords_score=float(hotwords_score),
                modeling_unit="bpe",
                bpe_vocab=str(vocab),
            )
        else:
            options.update(decoding_method="greedy_search")

        self._recognizer = sherpa_onnx.OfflineRecognizer.from_transducer(**options)
        self.hotwords_enabled = bool(hotwords)
        logger.info("Speech model ready (%s decoding).", options["decoding_method"])

    def transcribe(self, audio, hotwords: Sequence[str] = ()) -> str:
        """Transcribe 16 kHz mono audio (float32 samples or int16 PCM bytes)."""
        if self._recognizer is None:
            return ""
        samples = _as_float32(audio)
        if samples.size == 0:
            return ""

        hotword_string = format_hotwords(hotwords) if self.hotwords_enabled else ""
        try:
            texts = []
            for chunk in split_at_silences(samples):
                stream = (
                    self._recognizer.create_stream(hotword_string)
                    if hotword_string
                    else self._recognizer.create_stream()
                )
                stream.accept_waveform(SAMPLE_RATE, chunk)
                self._recognizer.decode_stream(stream)
                texts.append(stream.result.text)
            return _join(texts)
        except Exception as e:
            logger.error("Inference failed: %s", e)
            return ""

    @property
    def ready(self) -> bool:
        return self._recognizer is not None
