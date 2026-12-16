"""Activity log, per-transmission WAV recording and IQ recording."""

from __future__ import annotations

import csv
import re
import wave
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterable, Optional

import numpy as np

from .dsp import AUDIO_RATE, complex_to_u8

RECORD_DECIMATION = 3            # 48 kHz -> 16 kHz (audio is already band-limited to 3 kHz)
RECORD_RATE = AUDIO_RATE // RECORD_DECIMATION
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r", "|", "%")


@dataclass
class ActivityEvent:
    channel_id: str
    channel_name: str
    frequency: float
    start: float                 # unix time
    end: float
    peak_dbfs: float
    tone: Optional[float] = None
    recording: str = ""
    mode: str = "FM"
    dcs: Optional[str] = None     # detected DCS code, e.g. "023N"

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)

    @property
    def tone_text(self) -> str:
        if self.dcs:
            return f"DCS {self.dcs}"
        if self.tone:
            return f"CTCSS {self.tone:.1f}"
        return ""


CSV_FIELDS = ["start", "end", "channel", "frequency_mhz", "mode", "duration_s", "peak_dbfs",
              "ctcss_hz", "dcs", "recording"]


def csv_safe(value: object) -> str:
    """Neutralise spreadsheet formula injection (cells starting with = + - @ ...).

    Text that would be evaluated by Excel/LibreOffice is prefixed with a quote.
    Plain negative numbers such as "-42.5" are left alone.
    """
    s = "" if value is None else str(value)
    if s.startswith(_FORMULA_PREFIXES):
        try:
            float(s)
            return s
        except ValueError:
            return "'" + s
    return s


def event_row(ev: ActivityEvent) -> dict:
    return {
        "start": datetime.fromtimestamp(ev.start).isoformat(sep=" ", timespec="seconds"),
        "end": datetime.fromtimestamp(ev.end).isoformat(sep=" ", timespec="seconds"),
        "channel": ev.channel_name,
        "frequency_mhz": f"{ev.frequency / 1e6:.5f}",
        "mode": ev.mode,
        "duration_s": f"{ev.duration:.1f}",
        "peak_dbfs": f"{ev.peak_dbfs:.1f}",
        "ctcss_hz": f"{ev.tone:.1f}" if ev.tone else "",
        "dcs": ev.dcs or "",
        "recording": ev.recording,
    }


def export_csv(events: Iterable[ActivityEvent], path: str | Path) -> int:
    n = 0
    # utf-8-sig so Excel recognises the encoding of non-ASCII channel names.
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        w.writeheader()
        for ev in events:
            w.writerow({k: csv_safe(v) for k, v in event_row(ev).items()})
            n += 1
    return n


def safe_filename(name: str, max_len: int = 40) -> str:
    """Reduce arbitrary text to a short, portable file-name fragment (no paths)."""
    s = re.sub(r"[^A-Za-z0-9_.-]+", "_", name).strip("._")
    return s[:max_len].rstrip("._") or "channel"


def _create_exclusive(directory: Path, stem: str, suffix: str):
    """Open a new file without ever overwriting an existing one."""
    for n in range(1, 1000):
        path = directory / (f"{stem}{suffix}" if n == 1 else f"{stem}_{n}{suffix}")
        try:
            return path, open(path, "xb")
        except FileExistsError:
            continue
    raise OSError(f"too many files named {stem}* in {directory}")


class WavRecorder:
    """Writes one transmission to a 16 kHz mono 16-bit WAV file."""

    def __init__(self, directory: Path, channel_name: str, frequency: float, start: float):
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        stamp = datetime.fromtimestamp(start).strftime("%Y%m%d_%H%M%S")
        stem = f"{stamp}_{safe_filename(channel_name)}_{frequency / 1e6:.4f}MHz"
        self.path, self._file = _create_exclusive(directory, stem, ".wav")
        self._w = wave.open(self._file, "wb")
        self._w.setnchannels(1)
        self._w.setsampwidth(2)
        self._w.setframerate(RECORD_RATE)

    def write(self, audio: np.ndarray) -> None:
        a = np.clip(audio[::RECORD_DECIMATION], -1.0, 1.0)
        self._w.writeframes((a * 32767).astype("<i2").tobytes())

    def close(self) -> None:
        for obj in (self._w, self._file):
            try:
                obj.close()
            except Exception:
                pass


class SoundFileRecorder:
    """One transmission as FLAC or Ogg (Vorbis / Opus), 16 kHz mono, via libsndfile (#37)."""

    FORMATS = {"flac": ("FLAC", "PCM_16", ".flac"), "ogg": ("OGG", "VORBIS", ".ogg"),
               "opus": ("OGG", "OPUS", ".opus")}

    def __init__(self, directory: Path, channel_name: str, frequency: float, start: float, fmt: str):
        import soundfile as sf
        container, subtype, suffix = self.FORMATS[fmt]
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        stamp = datetime.fromtimestamp(start).strftime("%Y%m%d_%H%M%S")
        stem = f"{stamp}_{safe_filename(channel_name)}_{frequency / 1e6:.4f}MHz"
        self.path, self._file = _create_exclusive(directory, stem, suffix)
        self._sf = sf.SoundFile(self._file, "w", RECORD_RATE, 1, format=container, subtype=subtype)

    def write(self, audio: np.ndarray) -> None:
        self._sf.write(np.clip(audio[::RECORD_DECIMATION], -1.0, 1.0).astype(np.float32))

    def close(self) -> None:
        for obj in (self._sf, self._file):
            try:
                obj.close()
            except Exception:
                pass


def make_recorder(directory: Path, channel_name: str, frequency: float, start: float, fmt: str = "wav"):
    """A recorder for the chosen format; WAV if libsndfile isn't available."""
    if fmt in SoundFileRecorder.FORMATS:
        try:
            return SoundFileRecorder(directory, channel_name, frequency, start, fmt)
        except ImportError:
            pass
    return WavRecorder(directory, channel_name, frequency, start)


RECORDING_SUFFIXES = (".wav", ".flac", ".ogg", ".opus")
_RECORDING_NAME = re.compile(r"^\d{8}_\d{6}_[A-Za-z0-9_.-]*_\d+\.\d{4}MHz(_\d+)?\.(wav|flac|ogg|opus)$")


KEEP_RECENT_S = 120.0          # a recording this new may still be being written: never deleted


def _our_recordings(directory: Path) -> tuple[list[tuple[float, int, Path]], int]:
    """([(mtime, size, path)] of this program's transmission recordings directly in `directory`, bytes of
    the other files directly in it). Links and sub-folders are ignored."""
    ours, other = [], 0
    try:
        entries = list(directory.iterdir())
    except OSError:
        return [], 0
    for f in entries:
        try:
            if f.is_symlink() or not f.is_file():
                continue
            st = f.stat()
        except OSError:
            continue
        if _RECORDING_NAME.match(f.name):
            ours.append((st.st_mtime, st.st_size, f))
        else:
            other += st.st_size
    return ours, other


def recordings_usage(directory: Path) -> tuple[int, int, int]:
    """(bytes, count) of this program's transmission recordings in the folder, and the bytes of the other
    files in it (IQ recordings, the user's own files), which the clean-up never deletes."""
    ours, other = _our_recordings(Path(directory))
    return sum(size for _, size, _ in ours), len(ours), other


def cleanup_recordings(directory: Path, max_age_days: float = 0.0, max_gb: float = 0.0,
                       now: Optional[float] = None, keep_recent_s: float = KEEP_RECENT_S) -> tuple[int, int]:
    """Delete old recordings (#37): older than max_age_days, then oldest first while the folder's
    recordings exceed max_gb. Only touches files this program wrote (its naming pattern, its
    audio formats) directly in `directory`; never follows links or descends into folders, and
    never deletes a recording changed in the last `keep_recent_s` seconds (it may still be
    being written). Returns (files deleted, bytes freed)."""
    import time as _time
    directory = Path(directory)
    if (max_age_days <= 0 and max_gb <= 0) or not directory.is_dir():
        return 0, 0
    now = _time.time() if now is None else now
    files, _ = _our_recordings(directory)
    files.sort()
    deleted = freed = 0
    keep = []
    for mtime, size, f in files:
        if max_age_days > 0 and now - mtime > max_age_days * 86400:
            try:
                f.unlink()
                deleted, freed = deleted + 1, freed + size
            except OSError:
                pass
        else:
            keep.append((mtime, size, f))
    if max_gb > 0:
        total = sum(sz for _, sz, _ in keep)
        limit = max_gb * 1024 ** 3
        for mtime, size, f in keep:
            if total <= limit:
                break
            if now - mtime < keep_recent_s:
                continue
            try:
                f.unlink()
                deleted, freed, total = deleted + 1, freed + size, total - size
            except OSError:
                pass
    return deleted, freed


class RecordingsCleaner:
    """Runs cleanup_recordings on a worker thread (listing a big folder takes a while), one run at a time.

    Each run's result, (files deleted, bytes freed, recordings_usage() after it or None, error text or
    None), is collected with take_results().
    """

    def __init__(self) -> None:
        import threading
        self._thread: Optional[threading.Thread] = None
        self._results: deque = deque(maxlen=20)

    def busy(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self, directory: Path, max_age_days: float, max_gb: float) -> bool:
        """Start a clean-up unless one is running. Returns True if one was started."""
        import threading
        if self.busy() or (max_age_days <= 0 and max_gb <= 0):
            return False
        directory = Path(directory)

        def run() -> None:
            try:
                n, freed = cleanup_recordings(directory, max_age_days, max_gb)
                self._results.append((n, freed, recordings_usage(directory), None))
            except Exception as e:             # a clean-up must never take the program down
                self._results.append((0, 0, None, f"{type(e).__name__}: {e}"))
        self._thread = threading.Thread(target=run, name="recordings-cleanup", daemon=True)
        self._thread.start()
        return True

    def wait(self, timeout: float = 10.0) -> bool:
        t = self._thread
        if t is not None:
            t.join(timeout)
        return not self.busy()

    def take_results(self) -> list:
        out = []
        while self._results:
            out.append(self._results.popleft())
        return out


class IqRecorder:
    """Records the raw wideband IQ as SigMF cu8 for later playback."""

    def __init__(self, base: Path, sample_rate: float, center: float):
        from .sources import sigmf_base, write_sigmf_meta
        base = Path(base)
        base.parent.mkdir(parents=True, exist_ok=True)
        self.sample_rate = sample_rate
        self.center = center
        path, self._f = _create_exclusive(base.parent, Path(sigmf_base(base)).name, ".sigmf-data")
        self.path = path
        self.base = sigmf_base(path)
        self.samples = 0
        write_sigmf_meta(self.base, sample_rate, center, "sdrscanner IQ recording")

    def write(self, x: np.ndarray) -> None:
        self._f.write(complex_to_u8(x).tobytes())
        self.samples += len(x)

    def close(self) -> None:
        try:
            self._f.close()
        except Exception:
            pass
