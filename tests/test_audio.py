"""Tests for parakeet_cage.audio: the signal chain and the pre-roll recorder."""
import threading
import time

import numpy as np
import pytest

from parakeet_cage import audio
from parakeet_cage.audio import AudioRecorder, prepare


def _tone(freq, seconds, rate, amplitude=0.5):
    t = np.arange(int(seconds * rate)) / rate
    return (amplitude * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def _energy_at(x, freq, rate):
    spectrum = np.abs(np.fft.rfft(x))
    return spectrum[int(round(freq * len(x) / rate))]


def test_prepare_resamples_to_16k_and_pads():
    x = _tone(440, 1.0, 48000)
    out = prepare(x, 48000, pad_s=0.3)
    assert out.dtype == np.float32
    assert len(out) == 16000 + 2 * int(0.3 * 16000)
    assert np.all(out[:4800] == 0) and np.all(out[-4800:] == 0)


def test_prepare_does_not_alias_high_frequencies():
    """A 12 kHz tone at 48 kHz must vanish, not fold to 4 kHz as linear interpolation does."""
    x = _tone(12000, 1.0, 48000)
    out = prepare(x, 48000, normalize=False, pad_s=0)
    assert np.max(np.abs(out)) < 0.01
    speech = prepare(_tone(1000, 1.0, 48000), 48000, normalize=False, pad_s=0)
    assert _energy_at(speech, 1000, 16000) > 100 * _energy_at(speech, 4000, 16000)


def test_prepare_removes_dc_and_rumble():
    x = _tone(1000, 1.0, 16000, 0.2) + _tone(20, 1.0, 16000, 0.2) + 0.3
    out = prepare(x, 16000, normalize=False, pad_s=0)
    assert abs(float(np.mean(out))) < 1e-3
    assert _energy_at(out, 20, 16000) < 0.01 * _energy_at(out, 1000, 16000)


def test_prepare_normalizes_quiet_audio_with_a_gain_cap():
    quiet = _tone(1000, 1.0, 16000, 0.05)
    out = prepare(quiet, 16000, pad_s=0)
    assert 0.6 < np.max(np.abs(out)) <= 0.71
    whisper = _tone(1000, 1.0, 16000, 0.001)
    capped = prepare(whisper, 16000, pad_s=0)
    assert np.max(np.abs(capped)) == pytest.approx(0.001 * audio.MAX_GAIN, rel=0.05)


def test_prepare_leaves_silence_alone_and_accepts_int16_bytes():
    assert np.max(np.abs(prepare(b"\x00\x00" * 1600, 16000, pad_s=0))) == 0
    assert len(prepare(b"", 16000)) == 0


def test_resample_to_16k_keeps_duration():
    pcm = (np.zeros(48000, dtype=np.int16)).tobytes()
    assert len(audio.resample_to_16k(pcm, 48000)) == 16000 * 2


class FakeStream:
    """Stands in for sounddevice.InputStream; push() plays microphone blocks."""

    instances = []

    def __init__(self, samplerate, channels, dtype, device, callback):
        self.samplerate = samplerate
        self.callback = callback
        self.active = False
        FakeStream.instances.append(self)

    def start(self):
        self.active = True

    def stop(self):
        self.active = False

    def close(self):
        pass

    def push(self, value, seconds):
        block = np.full((int(self.samplerate * seconds), 1), value, dtype=np.int16)
        self.callback(block, len(block), None, None)


@pytest.fixture
def fake_stream(monkeypatch):
    FakeStream.instances = []
    monkeypatch.setattr(audio.sd, "InputStream", FakeStream)
    return FakeStream


def _raw_values(pcm):
    return np.frombuffer(pcm, dtype=np.int16)


def test_preroll_captures_audio_from_before_the_press(fake_stream):
    rec = AudioRecorder(preroll_s=0.4, tail_s=0, keep_open=True)
    assert rec.open("") is True
    stream = fake_stream.instances[-1]
    assert stream.samplerate == 16000  # 16 kHz first: let PipeWire resample
    stream.push(1, 1.0)    # old audio, beyond the pre-roll
    stream.push(2, 0.4)    # the pre-roll window
    rec.start("")
    stream.push(3, 0.5)
    pcm, rate = rec.stop_raw()
    values = _raw_values(pcm)
    assert rate == 16000
    assert set(np.unique(values)) == {2, 3} or set(np.unique(values)) == {1, 2, 3}
    assert np.count_nonzero(values == 2) == int(0.4 * 16000)
    assert np.count_nonzero(values == 1) <= int(0.1 * 16000)
    assert np.count_nonzero(values == 3) == 8000
    assert stream.active  # stays open for the next press


def test_tail_keeps_recording_after_release(fake_stream):
    rec = AudioRecorder(preroll_s=0, tail_s=0.2, keep_open=True)
    rec.start("")
    stream = fake_stream.instances[-1]
    stream.push(5, 0.1)
    result = {}
    worker = threading.Thread(target=lambda: result.setdefault("pcm", rec.stop_raw()))
    worker.start()
    time.sleep(0.05)
    stream.push(6, 0.1)  # arrives after release, during the tail
    worker.join()
    values = _raw_values(result["pcm"][0])
    assert np.count_nonzero(values == 6) == 1600


def test_keep_open_false_closes_after_each_recording(fake_stream):
    rec = AudioRecorder(preroll_s=0.4, tail_s=0, keep_open=False)
    rec.start("")
    stream = fake_stream.instances[-1]
    stream.push(7, 0.25)
    samples = rec.stop()
    assert stream.active is False
    assert isinstance(samples, np.ndarray) and samples.dtype == np.float32
    assert len(samples) == 4000 + 2 * int(audio.DEFAULT_PAD_S * 16000)


def test_changing_the_device_reopens_the_stream(fake_stream):
    rec = AudioRecorder(tail_s=0)
    rec.open("")
    first = fake_stream.instances[-1]
    rec.start("usb mic")
    assert fake_stream.instances[-1] is not first
    assert first.active is False
    rec.stop_raw()


def test_stop_without_start_returns_empty():
    rec = AudioRecorder()
    assert len(rec.stop()) == 0
    assert rec.is_recording is False
