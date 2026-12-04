"""Microphone capture and the signal chain that prepares speech for the model.

Two things here matter for accuracy:

* **Pre-roll and tail.** The input stream stays open while the app is idle and keeps
  the last fraction of a second in a ring buffer. Pressing the hotkey starts the
  recording *from that buffer*, so the first syllable is not lost while a stream
  opens; releasing it keeps recording a little longer so the last word is not cut.
* **A clean 16 kHz signal.** Audio is captured at 16 kHz when the device allows it
  (PipeWire resamples properly). Otherwise it is resampled here with a band-limited
  (FFT) resampler instead of linear interpolation, which would fold everything above
  8 kHz back into the speech band. DC and rumble below ~80 Hz are removed, the level
  is normalised, and a little silence is padded on both ends.
"""

from __future__ import annotations

from collections import deque
import logging
import threading
import time
from typing import Deque, Optional, Tuple, Union

import numpy as np
import sounddevice as sd

logger = logging.getLogger(__name__)

TARGET_SAMPLE_RATE = 16000
CANDIDATE_RATES = (16000, 48000, 44100, 32000, 24000, 22050, 8000)

DEFAULT_PREROLL_S = 0.4
DEFAULT_TAIL_S = 0.25
DEFAULT_PAD_S = 0.3
HIGHPASS_HZ = 80.0
TARGET_PEAK = 0.7          # about -3 dBFS
MAX_GAIN = 20.0            # +26 dB at most: lift a quiet mic, never amplify pure noise
SILENCE_PEAK = 1e-4


def _to_float(pcm: Union[bytes, bytearray, np.ndarray]) -> np.ndarray:
    if isinstance(pcm, (bytes, bytearray, memoryview)):
        return np.frombuffer(bytes(pcm), dtype=np.int16).astype(np.float32) / 32768.0
    array = np.asarray(pcm)
    if array.dtype == np.int16:
        return array.astype(np.float32) / 32768.0
    return array.astype(np.float32)


def _spectral_resample(x: np.ndarray, src_rate: int, dst_rate: int, highpass_hz: float) -> np.ndarray:
    """Band-limited resample plus a soft high-pass, both done in one FFT."""
    n = len(x)
    n_out = int(round(n * dst_rate / src_rate)) if src_rate != dst_rate else n
    if n == 0 or n_out == 0:
        return np.zeros(0, dtype=np.float32)

    spectrum = np.fft.rfft(x.astype(np.float64))
    bins_out = n_out // 2 + 1
    out = np.zeros(bins_out, dtype=np.complex128)
    keep = min(bins_out, len(spectrum))
    out[:keep] = spectrum[:keep]
    if n_out < n and n_out % 2 == 0:
        # The new Nyquist bin of a real signal must be real.
        out[-1] = out[-1].real

    if highpass_hz > 0:
        freqs = np.arange(bins_out) * (dst_rate / n_out)
        ramp = np.clip((freqs - highpass_hz / 2) / (highpass_hz / 2), 0.0, 1.0)
        out *= ramp

    return (np.fft.irfft(out, n_out) * (n_out / n)).astype(np.float32)


def prepare(
    pcm: Union[bytes, bytearray, np.ndarray],
    src_rate: int,
    *,
    normalize: bool = True,
    highpass_hz: float = HIGHPASS_HZ,
    pad_s: float = DEFAULT_PAD_S,
) -> np.ndarray:
    """Raw mono capture -> float32 16 kHz samples ready for the model."""
    x = _to_float(pcm)
    if x.size == 0:
        return np.zeros(0, dtype=np.float32)
    x = x - float(np.mean(x))
    if src_rate != TARGET_SAMPLE_RATE or highpass_hz > 0:
        x = _spectral_resample(x, src_rate, TARGET_SAMPLE_RATE, highpass_hz)

    if normalize:
        peak = float(np.max(np.abs(x))) if x.size else 0.0
        if peak > SILENCE_PEAK:
            x = x * min(TARGET_PEAK / peak, MAX_GAIN)
    x = np.clip(x, -1.0, 1.0)

    if pad_s > 0:
        pad = np.zeros(int(pad_s * TARGET_SAMPLE_RATE), dtype=np.float32)
        x = np.concatenate([pad, x.astype(np.float32), pad])
    return x.astype(np.float32)


def resample_to_16k(pcm_bytes: bytes, src_samplerate: int) -> bytes:
    """16-bit mono PCM at any rate -> 16-bit mono PCM at 16 kHz (band-limited)."""
    if not pcm_bytes or src_samplerate == TARGET_SAMPLE_RATE:
        return pcm_bytes
    x = _spectral_resample(_to_float(pcm_bytes), src_samplerate, TARGET_SAMPLE_RATE, 0.0)
    return (np.clip(x, -1.0, 1.0) * 32767.0).astype(np.int16).tobytes()


def _parse_device(device: Optional[str]):
    if device is None or device == "":
        return None
    return int(device) if str(device).isdigit() else device


class AudioRecorder:
    """Push-to-talk recorder with an always-open input stream and a pre-roll buffer.

    With ``keep_open`` (the default) the stream is opened once and kept running, so
    KDE shows the microphone as in use while Parakeet Cage runs. Set
    ``[audio] keep_open = false`` to open it only while the hotkey is held; the
    pre-roll then does not exist and the first syllable may be clipped again.
    """

    def __init__(
        self,
        preroll_s: float = DEFAULT_PREROLL_S,
        tail_s: float = DEFAULT_TAIL_S,
        keep_open: bool = True,
        normalize: bool = True,
    ):
        self.preroll_s = preroll_s
        self.tail_s = tail_s
        self.keep_open = keep_open
        self.normalize = normalize

        self._lock = threading.Lock()          # stream lifecycle
        self._buf_lock = threading.Lock()      # buffers, shared with the audio callback
        self._stream: Optional[sd.InputStream] = None
        self._device = None
        self._rate = TARGET_SAMPLE_RATE
        self._recording = False
        self._buffer = bytearray()
        self._ring: Deque[bytes] = deque()
        self._ring_bytes = 0

    # -- stream ---------------------------------------------------------------

    def _callback(self, indata, frames, time_info, status) -> None:
        if status:
            logger.debug("Audio callback status: %s", status)
        chunk = indata.tobytes()
        with self._buf_lock:
            if self._recording:
                self._buffer.extend(chunk)
                return
            self._ring.append(chunk)
            self._ring_bytes += len(chunk)
            limit = int(self.preroll_s * self._rate) * 2
            while self._ring and self._ring_bytes - len(self._ring[0]) >= limit:
                self._ring_bytes -= len(self._ring.popleft())

    def _open_locked(self, device) -> bool:
        rates = list(CANDIDATE_RATES)
        if device is not None:
            try:
                native = int(sd.query_devices(device, "input").get("default_samplerate", 48000))
                if native in rates:
                    rates.remove(native)
                rates.insert(1, native)  # after 16 kHz, before the generic list
            except Exception:
                pass

        for rate in rates:
            try:
                self._rate = rate
                stream = sd.InputStream(
                    samplerate=rate, channels=1, dtype=np.int16, device=device, callback=self._callback
                )
                stream.start()
            except Exception as err:
                logger.debug("Sample rate %d Hz not supported on device %s: %s", rate, device, err)
                continue
            self._stream = stream
            self._device = device
            with self._buf_lock:
                self._ring.clear()
                self._ring_bytes = 0
            logger.info("Audio input open on %s at %d Hz", device if device is not None else "default", rate)
            return True

        logger.error("Failed to open audio input stream on device %s at any sample rate.", device)
        self._stream = None
        return False

    def _close_locked(self) -> None:
        if self._stream is None:
            return
        try:
            self._stream.stop()
            self._stream.close()
        except Exception as e:
            logger.error("Error closing audio stream: %s", e)
        finally:
            self._stream = None

    def _stream_alive(self) -> bool:
        return self._stream is not None and bool(getattr(self._stream, "active", True))

    def open(self, device: Optional[str] = None) -> bool:
        """Open the idle stream now so the pre-roll is filled before the first press."""
        if not self.keep_open:
            return False
        with self._lock:
            device = _parse_device(device)
            if self._stream_alive() and device == self._device:
                return True
            self._close_locked()
            return self._open_locked(device)

    def close(self) -> None:
        with self._lock:
            self._close_locked()
            with self._buf_lock:
                self._recording = False

    # -- push to talk -----------------------------------------------------------

    def start(self, device: Optional[str] = None) -> None:
        """Begin a recording; with a warm stream it starts from the pre-roll buffer."""
        with self._lock:
            device = _parse_device(device)
            if not (self._stream_alive() and device == self._device):
                self._close_locked()
                if not self._open_locked(device):
                    return
            with self._buf_lock:
                self._buffer = bytearray(b"".join(self._ring)) if self.keep_open else bytearray()
                self._ring.clear()
                self._ring_bytes = 0
                self._recording = True

    def stop_raw(self) -> Tuple[bytes, int]:
        """Finish the recording (after the tail): raw 16-bit mono PCM and its rate."""
        if not self.is_recording:
            return b"", self._rate
        if self.tail_s > 0:
            time.sleep(self.tail_s)
        with self._lock:
            with self._buf_lock:
                self._recording = False
                raw = bytes(self._buffer)
                self._buffer = bytearray()
            rate = self._rate
            if not self.keep_open:
                self._close_locked()
        return raw, rate

    def stop(self) -> np.ndarray:
        """Finish the recording (after the tail) and return float32 16 kHz samples."""
        if not self.is_recording:
            return np.zeros(0, dtype=np.float32)
        raw, rate = self.stop_raw()
        samples = prepare(raw, rate, normalize=self.normalize)
        logger.info(
            "Captured %.2f s at %d Hz -> %.2f s at 16 kHz (padded)",
            len(raw) / 2 / rate if rate else 0.0, rate, len(samples) / TARGET_SAMPLE_RATE,
        )
        return samples

    @property
    def is_recording(self) -> bool:
        with self._buf_lock:
            return self._recording
