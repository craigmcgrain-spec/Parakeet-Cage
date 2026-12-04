"""Measure recognition accuracy on your own voice.

    parakeet-cage --bench-record ~/parakeet-bench   # read phrases aloud, one WAV each
    parakeet-cage --bench ~/parakeet-bench          # word error rate per configuration

A benchmark directory holds `phrases.txt` (one reference sentence per line) and,
after recording, `NNN.wav` + `NNN.txt` pairs. Recordings are stored raw, at the
microphone's own rate, so every audio setting can be compared on the same takes.

Word error rate (WER) = (substitutions + deletions + insertions) / reference words,
after lower-casing and removing punctuation. Lower is better.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
import sys
import time
from typing import Callable, Dict, List, Optional, Sequence, Tuple
import wave

import numpy as np

from parakeet_cage.config import Config

STARTER_PHRASES = """\
# One sentence per line; lines starting with # are ignored.
# Replace these with things you actually dictate: names, jargon, product names.
Can you send me the quarterly report before Friday afternoon?
I think we should schedule the meeting for nine thirty tomorrow morning.
The patient was prescribed amoxicillin twice a day for ten days.
Please remind Sarah that the invoice is still outstanding.
We need to update the documentation before the next release.
My flight lands at six fifteen, so I'll call you from the airport.
The new configuration file lives in the home directory.
Let's grab coffee after the standup and talk about the roadmap.
Turn left at the second light and the office is on your right.
I'm not sure whether the package arrived yesterday or today.
The temperature dropped below freezing overnight in Minneapolis.
Could you double check the spelling of the client's last name?
Our team shipped three features and fixed eleven bugs this sprint.
The recipe calls for two cups of flour and a pinch of salt.
Thanks for your patience while we investigate the outage.
"""

_PUNCT = re.compile(r"[^\w\s']+", re.UNICODE)


def normalize_words(text: str) -> List[str]:
    """Lower-case words with punctuation removed (apostrophes kept)."""
    return _PUNCT.sub(" ", text.lower().replace("’", "'")).split()


def word_errors(reference: str, hypothesis: str) -> Tuple[int, int]:
    """(edit distance in words, reference word count)."""
    ref = normalize_words(reference)
    hyp = normalize_words(hypothesis)
    previous = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        current = [i] + [0] * len(hyp)
        for j, h in enumerate(hyp, 1):
            current[j] = min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (r != h))
        previous = current
    return previous[-1], len(ref)


def read_phrases(path: Path) -> List[str]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return [line.strip() for line in lines if line.strip() and not line.lstrip().startswith("#")]


def write_wav(path: Path, pcm: bytes, rate: int) -> None:
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(pcm)


def read_wav(path: Path) -> Tuple[bytes, int]:
    with wave.open(str(path), "rb") as src:
        if src.getsampwidth() != 2:
            raise ValueError(f"{path}: expected 16-bit PCM")
        pcm = src.readframes(src.getnframes())
        if src.getnchannels() > 1:
            frames = np.frombuffer(pcm, dtype=np.int16).reshape(-1, src.getnchannels())
            pcm = frames.mean(axis=1).astype(np.int16).tobytes()
        return pcm, src.getframerate()


@dataclass
class Sample:
    name: str
    reference: str
    pcm: bytes
    rate: int


def load_samples(directory: Path) -> List[Sample]:
    samples = []
    for wav_path in sorted(directory.glob("*.wav")):
        ref_path = wav_path.with_suffix(".txt")
        if not ref_path.is_file():
            continue
        pcm, rate = read_wav(wav_path)
        samples.append(Sample(wav_path.stem, ref_path.read_text(encoding="utf-8").strip(), pcm, rate))
    return samples


# -- recording ----------------------------------------------------------------


def record_cli(directory: Path, config: Config, ask: Callable[[str], str] = input) -> int:
    from parakeet_cage.audio import AudioRecorder

    directory = Path(directory).expanduser()
    directory.mkdir(parents=True, exist_ok=True)
    phrases_path = directory / "phrases.txt"
    if not phrases_path.exists():
        phrases_path.write_text(STARTER_PHRASES, encoding="utf-8")
        print(f"Wrote starter phrases to {phrases_path}.")
        print("Edit it to match what you really dictate, then run this command again.")
        return 0

    phrases = read_phrases(phrases_path)
    recorder = AudioRecorder(preroll_s=0, tail_s=0.3, keep_open=False)
    print(f"{len(phrases)} phrases. For each: press Enter, read it at your normal pace, press Enter.")
    print("Already-recorded phrases are skipped; delete a .wav to redo it. Ctrl+C stops.\n")
    try:
        for index, phrase in enumerate(phrases, 1):
            stem = directory / f"{index:03d}"
            if stem.with_suffix(".wav").exists():
                continue
            print(f"[{index}/{len(phrases)}] {phrase}")
            ask("  Enter to start... ")
            recorder.start(device=config.audio_device)
            ask("  recording - Enter to stop ")
            pcm, rate = recorder.stop_raw()
            if not pcm:
                print("  nothing was recorded; check the microphone and try again.")
                return 1
            write_wav(stem.with_suffix(".wav"), pcm, rate)
            stem.with_suffix(".txt").write_text(phrase + "\n", encoding="utf-8")
            print(f"  saved {len(pcm) / 2 / rate:.1f} s")
    except KeyboardInterrupt:
        print("\nStopped; recorded phrases are kept.")
    finally:
        recorder.close()
    print(f"\nScore them with: parakeet-cage --bench {directory}")
    return 0


# -- scoring ----------------------------------------------------------------


@dataclass
class Variant:
    label: str
    processed: bool
    hotwords: bool
    dictionary: bool


VARIANTS = (
    Variant("plain audio", processed=False, hotwords=False, dictionary=False),
    Variant("cleaned audio", processed=True, hotwords=False, dictionary=False),
    Variant("+ hotwords", processed=True, hotwords=True, dictionary=False),
    Variant("+ dictionary fixes", processed=True, hotwords=True, dictionary=True),
)


def plain_audio(pcm: bytes, rate: int) -> np.ndarray:
    """What a naive pipeline would feed the model: resampled, nothing else."""
    from parakeet_cage.audio import prepare

    return prepare(pcm, rate, normalize=False, highpass_hz=0.0, pad_s=0.0)


def score(
    samples: Sequence[Sample],
    transcribe: Callable[[np.ndarray, Sequence[str]], str],
    hotwords: Sequence[str],
    postprocess: Callable[[str], str],
    variants: Sequence[Variant] = VARIANTS,
) -> Dict[str, Tuple[int, int, float]]:
    """{variant label: (errors, words, seconds)}, printing a line per sample."""
    from parakeet_cage.audio import prepare

    totals: Dict[str, List[float]] = {v.label: [0, 0, 0.0] for v in variants}
    for sample in samples:
        print(f"\n{sample.name}: {sample.reference}")
        for variant in variants:
            audio = prepare(sample.pcm, sample.rate) if variant.processed else plain_audio(sample.pcm, sample.rate)
            started = time.monotonic()
            text = transcribe(audio, hotwords if variant.hotwords else ())
            elapsed = time.monotonic() - started
            if variant.dictionary:
                text = postprocess(text)
            errors, words = word_errors(sample.reference, text)
            totals[variant.label][0] += errors
            totals[variant.label][1] += words
            totals[variant.label][2] += elapsed
            print(f"  {variant.label:<20} {errors:>2} err  {text}")
    return {label: (int(e), int(w), t) for label, (e, w, t) in totals.items()}


def run_cli(directory: Path, config: Config) -> int:
    from parakeet_cage.app import tokenizer_path_for
    from parakeet_cage.postprocess import build_pipeline
    from parakeet_cage.transcriber import Transcriber

    directory = Path(directory).expanduser()
    samples = load_samples(directory)
    if not samples:
        print(f"No recorded samples in {directory}. Record some with:")
        print(f"  parakeet-cage --bench-record {directory}")
        return 1

    transcriber = Transcriber()
    transcriber.load(
        model_path=config.speech_model,
        device=config.device,
        num_threads=config.num_threads,
        hotwords=True,
        hotwords_score=config.hotwords_score,
    )
    pipeline = build_pipeline(config.text, tokenizer_path=tokenizer_path_for(config))
    hotwords = pipeline.hotwords()
    print(f"{len(samples)} samples, {len(hotwords)} dictionary words used as hotwords.")

    def postprocess(text: str) -> str:
        try:
            return pipeline.process(text).final
        except Exception:
            return text

    totals = score(samples, lambda audio, words: transcriber.transcribe(audio, hotwords=words), hotwords, postprocess)

    print("\nWord error rate (lower is better)")
    for label, (errors, words, seconds) in totals.items():
        wer = 100.0 * errors / words if words else 0.0
        print(f"  {label:<20} {wer:5.1f}%   ({errors}/{words} words, {seconds:.1f} s decoding)")
    if not hotwords:
        print("\nTip: add your jargon to the dictionary (parakeet-cage --dictionary) and re-run;")
        print("the '+ hotwords' line then shows what biasing the decoder buys you.")
    return 0
