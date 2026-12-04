"""Tests for parakeet_cage.transcriber"""
import os
from pathlib import Path
import wave

import numpy as np
import pytest

from parakeet_cage import model_store, transcriber
from parakeet_cage.transcriber import Transcriber


def _installed_model():
    """A real model directory for the slow tests, or None (they are then skipped)."""
    for candidate in (os.environ.get("PARAKEET_TEST_MODEL_DIR"), *transcriber.default_search_paths()):
        if candidate and model_store.check_weights(candidate).ok:
            return Path(candidate)
    return None


MODEL = _installed_model()
needs_model = pytest.mark.skipif(MODEL is None, reason="speech model not installed (parakeet-cage --fetch-model)")


def _weights(tmp_path, *, truncate_encoder_to=None):
    """A model directory whose files have the pinned sizes (sparse), or a broken variant."""
    directory = tmp_path / "weights"
    directory.mkdir(parents=True, exist_ok=True)
    for spec in model_store.MODEL_FILES:
        size = spec.size
        if spec.name == "encoder.int8.onnx" and truncate_encoder_to is not None:
            size = truncate_encoder_to
        with open(directory / spec.name, "wb") as handle:
            handle.truncate(size)
    return directory


def test_transcriber_initial_not_ready():
    t = Transcriber()
    assert t.ready is False
    assert t.transcribe(np.zeros(16000, dtype=np.float32)) == ""


def test_resolver_accepts_a_verified_directory(tmp_path, monkeypatch):
    monkeypatch.setattr(transcriber, "default_search_paths", lambda: [])
    directory = _weights(tmp_path)
    assert transcriber.resolve_local_model_path(str(directory)) == directory.resolve()


def test_resolver_rejects_a_truncated_file_and_explains_the_fix(tmp_path, monkeypatch):
    monkeypatch.setattr(transcriber, "default_search_paths", lambda: [])
    directory = _weights(tmp_path, truncate_encoder_to=4096)
    with pytest.raises(FileNotFoundError) as excinfo:
        transcriber.resolve_local_model_path(str(directory))
    message = str(excinfo.value)
    assert "expected 652282309 B" in message
    assert "./install.sh" in message and "parakeet-cage --fetch-model" in message


def test_resolver_skips_invalid_earlier_candidates(tmp_path, monkeypatch):
    """A broken clone path must not shadow the usable user-data copy."""
    broken = _weights(tmp_path / "clone", truncate_encoder_to=1)
    good = _weights(tmp_path / "user")
    monkeypatch.setattr(transcriber, "default_search_paths", lambda: [broken, good])
    assert transcriber.resolve_local_model_path() == good.resolve()


def test_bpe_vocab_is_derived_from_tokens(tmp_path):
    tokens = tmp_path / "tokens.txt"
    tokens.write_text("<unk> 0\n▁t 1\n▁the 2\nin 3\n<blk> 4\n", encoding="utf-8")
    vocab = transcriber.write_bpe_vocab(tokens, tmp_path / "cache" / "bpe.vocab")
    assert vocab.read_text(encoding="utf-8").splitlines() == ["▁t\t-1", "▁the\t-2", "in\t-3"]
    stamp = vocab.stat().st_mtime_ns
    transcriber.write_bpe_vocab(tokens, vocab)  # unchanged content: not rewritten
    assert vocab.stat().st_mtime_ns == stamp


def test_hotwords_are_cleaned_deduplicated_and_capped():
    words = ["kestrel", "Kestrel", "  OAuth  ", "", "a/b", "multi\tword  phrase"]
    assert transcriber.format_hotwords(words) == "kestrel/OAuth/a b/multi word phrase"
    assert transcriber.format_hotwords([f"w{i}" for i in range(10)], limit=3) == "w0/w1/w2"


def test_short_audio_is_not_split():
    audio = np.ones(16000 * 5, dtype=np.float32)
    chunks = transcriber.split_at_silences(audio)
    assert len(chunks) == 1 and len(chunks[0]) == len(audio)


def test_long_audio_is_split_at_the_quiet_point():
    rate = 16000
    loud = np.full(rate * 12, 0.5, dtype=np.float32)
    quiet = np.zeros(rate // 2, dtype=np.float32)
    audio = np.concatenate([loud, quiet, loud])  # 24.5 s, one pause at 12 s
    chunks = transcriber.split_at_silences(audio, max_seconds=20, min_seconds=8)
    assert len(chunks) == 2
    assert sum(len(c) for c in chunks) == len(audio)
    assert 12 * rate <= len(chunks[0]) <= 12.5 * rate


@needs_model
def test_real_model_transcribes_and_honours_hotwords():
    wav = MODEL / "test_wavs" / "0.wav"
    if not wav.exists():
        pytest.skip("model has no test_wavs")
    with wave.open(str(wav)) as w:
        audio = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768
    t = Transcriber()
    t.load(model_path=str(MODEL), hotwords=True)
    assert t.ready
    plain = t.transcribe(audio)
    assert "old portrait" in plain and "Phebe" in plain
    biased = t.transcribe(audio, hotwords=["Phoebe"])
    assert "Phoebe" in biased
    assert "old portrait" in t.transcribe((audio * 32767).astype(np.int16).tobytes())


@needs_model
def test_real_model_greedy_mode_ignores_hotwords():
    t = Transcriber()
    t.load(model_path=str(MODEL), hotwords=False)
    assert t.hotwords_enabled is False
    assert t.transcribe(np.zeros(16000, dtype=np.float32), hotwords=["kestrel"]) == ""
