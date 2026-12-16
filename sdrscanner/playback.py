"""Play recordings back inside the program (the Activity log's player).

A RecordingPlayer plays one file at a time on its own audio output stream, so it works whether or not the
receiver is running; the Activity log moves it from one recording to the next.
"""

from __future__ import annotations

import threading
import wave
from pathlib import Path
from typing import Optional

import numpy as np

from .audio import AUDIO_RATE, resolve_device, sd

MAX_SECONDS = 3600.0          # longer files are cut (a recording is one transmission)


def read_recording(path) -> tuple[np.ndarray, int]:
    """(mono float32 samples, sample rate) of a WAV / FLAC / Ogg / Opus recording. Raises OSError or
    ValueError if it can't be read."""
    path = Path(path)
    try:
        import soundfile as sf
    except (ImportError, OSError):
        sf = None
    if sf is not None:
        try:
            with sf.SoundFile(str(path)) as f:
                rate = int(f.samplerate)
                data = f.read(frames=int(MAX_SECONDS * rate), dtype="float32", always_2d=True)
            return np.ascontiguousarray(data.mean(axis=1), dtype=np.float32), rate
        except RuntimeError as e:          # libsndfile can't read it: try the WAV reader below
            if path.suffix.lower() != ".wav":
                raise ValueError(f"cannot read {path.name}: {e}") from e
    if path.suffix.lower() != ".wav":
        raise ValueError(f"cannot read {path.name}: FLAC / Ogg need libsndfile (the soundfile package)")
    try:
        with wave.open(str(path), "rb") as w:
            rate, width, channels = w.getframerate(), w.getsampwidth(), w.getnchannels()
            raw = w.readframes(int(MAX_SECONDS * rate))
    except (wave.Error, EOFError) as e:
        raise ValueError(f"cannot read {path.name}: {e}") from e
    if width == 2:
        x = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    elif width == 1:
        x = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    elif width == 4:
        x = np.frombuffer(raw, dtype="<i4").astype(np.float32) / 2147483648.0
    else:
        raise ValueError(f"cannot read {path.name}: {8 * width}-bit samples")
    if channels > 1:
        x = x[: len(x) // channels * channels].reshape(-1, channels).mean(axis=1)
    return np.ascontiguousarray(x, dtype=np.float32), rate


def resample(x: np.ndarray, rate: int, to: int) -> np.ndarray:
    if rate == to or not len(x):
        return x.astype(np.float32, copy=False)
    from fractions import Fraction
    from scipy.signal import resample_poly
    f = Fraction(int(to), int(rate)).limit_denominator(1000)
    return resample_poly(x, f.numerator, f.denominator).astype(np.float32)


class RecordingPlayer:
    """Plays one recording at a time on an output device (its own stream, apart from live audio)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._data = np.zeros(0, dtype=np.float32)
        self._pos = 0
        self._rate = AUDIO_RATE
        self._paused = False
        self._stream = None
        self._stream_key: Optional[tuple] = None
        self.volume = 1.0

    @staticmethod
    def available() -> bool:
        return sd is not None

    def play(self, path, device_key: str = "") -> float:
        """Start playing a file (stopping what was playing). Returns its length in seconds."""
        x, rate = read_recording(path)
        if sd is None:
            raise OSError("audio output is not available")
        index = resolve_device(device_key)
        out_rate = AUDIO_RATE
        key = (index, out_rate)
        if self._stream is None or self._stream_key != key:
            self._close_stream()
            try:
                self._open(index, out_rate)
            except Exception:
                info = sd.query_devices(index, "output") if index is not None else sd.query_devices(kind="output")
                out_rate = int(info["default_samplerate"])
                self._open(index, out_rate)
            self._stream_key = (index, AUDIO_RATE)
        else:
            out_rate = self._rate
        data = resample(x, rate, out_rate)
        with self._lock:
            self._data, self._pos, self._paused = data, 0, False
        return len(x) / rate

    def _open(self, index, rate: int) -> None:
        self._stream = sd.OutputStream(device=index, channels=1, samplerate=rate, dtype="float32",
                                       callback=self._callback)
        self._rate = rate
        self._stream.start()

    def _callback(self, outdata, frames, time_info, status) -> None:
        with self._lock:
            if self._paused or self._pos >= len(self._data):
                outdata.fill(0)
                return
            chunk = self._data[self._pos:self._pos + frames]
            self._pos += len(chunk)
            outdata[:len(chunk), 0] = chunk * self.volume
            if len(chunk) < frames:
                outdata[len(chunk):] = 0

    def set_paused(self, on: bool) -> None:
        with self._lock:
            self._paused = bool(on)

    @property
    def paused(self) -> bool:
        return self._paused

    def stop(self) -> None:
        with self._lock:
            self._data, self._pos, self._paused = np.zeros(0, dtype=np.float32), 0, False

    def position(self) -> float:
        """Seconds played of the current recording."""
        with self._lock:
            return self._pos / self._rate

    def done(self) -> bool:
        """The current recording has played to its end (or nothing is playing)."""
        with self._lock:
            return self._pos >= len(self._data)

    def _close_stream(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
        self._stream, self._stream_key = None, None

    def close(self) -> None:
        self.stop()
        self._close_stream()
