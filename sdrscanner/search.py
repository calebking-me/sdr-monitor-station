"""Search mode (#13): sweep a frequency range for activity you haven't listed.

The receiver steps across [start, stop] one capture at a time. At each step the
spectrum rows received during `dwell` seconds are averaged and searched for
peaks standing `threshold_db` above the local noise floor. Each peak is snapped
to the channel raster (`step_hz`) and logged with when it was first and last
seen, how often, and how strong. The edges of each capture (where the
anti-alias filter rolls off) and its centre (the DC spike) are left to the
neighbouring steps, which overlap. Spurs (#9) and frequencies locked out of
the search are ignored.

Monitored channels inside the current capture keep being received while
searching, so a find can be listened to straight away.
"""

from __future__ import annotations

import math
import threading
from dataclasses import asdict, dataclass, field
from typing import Optional

import numpy as np
from scipy import ndimage

USABLE = 0.78               # fraction of each capture searched (the rest overlaps the neighbours)
DC_GUARD_BINS = 4
MAX_HITS = 2000
MAX_LOCKOUTS = 200


@dataclass
class SearchSettings:
    start_hz: float = 144_000_000.0
    stop_hz: float = 148_000_000.0
    step_hz: float = 2_500.0            # raster hits are snapped to (2.5 kHz lands on the 5, 12.5 and
    #                                     25 kHz channel plans, and 6.25 kHz at even steps)
    dwell_s: float = 0.3                # time on each capture
    threshold_db: float = 10.0          # above the local noise floor
    lockouts: list[list[float]] = field(default_factory=list)    # [[Hz, width Hz], ...] never reported

    @classmethod
    def from_dict(cls, d, warn=None) -> "SearchSettings":
        s = cls()
        if not isinstance(d, dict):
            return s

        def num(key, lo, hi):
            try:
                v = float(d.get(key, getattr(s, key)))
                if math.isfinite(v):
                    return min(hi, max(lo, v))
            except (TypeError, ValueError):
                pass
            if warn:
                warn(f"invalid search {key} {d.get(key)!r}")
            return getattr(s, key)
        s.start_hz = num("start_hz", 100e3, 6e9)
        s.stop_hz = num("stop_hz", 100e3, 6e9)
        if s.stop_hz <= s.start_hz:
            s.start_hz, s.stop_hz = min(s.start_hz, s.stop_hz), max(s.start_hz, s.stop_hz) + 1e6
        s.step_hz = num("step_hz", 100.0, 1e6)
        s.dwell_s = num("dwell_s", 0.1, 10.0)
        s.threshold_db = num("threshold_db", 3.0, 60.0)
        from .calibrate import clean_spurs
        s.lockouts = clean_spurs(d.get("lockouts"), warn)[:MAX_LOCKOUTS]
        return s

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Hit:
    frequency: float          # snapped to the raster
    level_db: float           # strongest seen (dBFS per bin)
    snr_db: float             # strongest above the local floor
    width_hz: float           # -6 dB width when strongest
    first: float              # unix time
    last: float
    count: int = 1            # sweeps it was seen on
    channel: str = ""         # name of a channel already on this frequency


def find_peaks(row_db: np.ndarray, freqs: np.ndarray, threshold_db: float) -> list[tuple[float, float, float, float]]:
    """(frequency, level, above floor, -6 dB width) of each peak in an averaged spectrum row."""
    floor = ndimage.median_filter(row_db, size=max(31, len(row_db) // 32), mode="nearest")
    above = row_db - floor
    hot = above >= threshold_db
    if not hot.any():
        return []
    labels, n = ndimage.label(hot)
    out = []
    bin_hz = float(freqs[1] - freqs[0])
    for k in range(1, n + 1):
        idx = np.flatnonzero(labels == k)
        top = idx[np.argmax(row_db[idx])]
        lvl = row_db[top]
        lo = top
        while lo > 0 and row_db[lo - 1] > lvl - 6:
            lo -= 1
        hi = top
        while hi < len(row_db) - 1 and row_db[hi + 1] > lvl - 6:
            hi += 1
        # Power-weighted centre of the -6 dB span (an FM signal's peak bin wanders with modulation).
        span = np.arange(lo, hi + 1)
        w = 10 ** (row_db[span] / 10)
        f = float(np.sum(freqs[span] * w) / np.sum(w))
        out.append((f, float(lvl), float(above[top]), (hi - lo + 1) * bin_hz))
    return out


class SearchController:
    """Which capture to tune to next, and what was found. Updated from the DSP thread."""

    def __init__(self, settings: SearchSettings, sample_rate: float, spurs=(), channels=()):
        self.s = settings
        self.fs = float(sample_rate)
        width = self.fs * USABLE
        lo, hi = settings.start_hz, settings.stop_hz
        n = max(1, int(math.ceil((hi - lo) / width)))
        self.centers = [lo + width * (i + 0.5) for i in range(n)]
        self.index = 0
        self.sweeps = 0
        self._rows: list[np.ndarray] = []
        self._t = 0.0
        self.spurs = [list(x) for x in spurs]
        self.channels = [(c.frequency, c.bandwidth, c.name) for c in channels]
        self.hits: dict[float, Hit] = {}
        self._lock = threading.Lock()

    @property
    def center(self) -> float:
        return self.centers[self.index]

    def update(self, center: float, row_db: np.ndarray, dt: float, now: float) -> Optional[float]:
        """Account for one spectrum row taken at `center`; returns the next centre when it's time to move."""
        if abs(center - self.center) > 1.0:
            return self.center                      # not there yet (or someone retuned): go there
        self._rows.append(np.asarray(row_db, dtype=np.float64))
        self._t += dt
        if self._t < self.s.dwell_s:
            return None
        avg = 10 * np.log10(np.mean([10 ** (r / 10) for r in self._rows], axis=0))
        self._analyse(center, avg, now)
        self._rows, self._t = [], 0.0
        self.index += 1
        if self.index >= len(self.centers):
            self.index = 0
            self.sweeps += 1
        return self.center

    def _ignored(self, f: float) -> bool:
        if not self.s.start_hz <= f <= self.s.stop_hz:
            return True
        return any(abs(f - sf) <= w / 2 for sf, w in self.spurs + self.s.lockouts)

    def _analyse(self, center: float, row: np.ndarray, now: float) -> None:
        n = len(row)
        freqs = center + (np.arange(n) + 0.5 - n / 2) * self.fs / n
        keep = np.abs(freqs - center) <= self.fs * USABLE / 2
        dc = np.abs(freqs - center) <= DC_GUARD_BINS * self.fs / n
        for f, lvl, snr, width in find_peaks(row, freqs, self.s.threshold_db):
            i = int(np.argmin(np.abs(freqs - f)))
            if not keep[i] or dc[i] or self._ignored(f):
                continue
            snapped = round(round(f / self.s.step_hz) * self.s.step_hz)
            name = next((nm for cf, bw, nm in self.channels if abs(cf - snapped) <= bw / 2), "")
            with self._lock:
                h = self.hits.get(snapped)
                if h is None:
                    if len(self.hits) >= MAX_HITS:
                        continue
                    self.hits[snapped] = Hit(snapped, lvl, snr, width, now, now, 1, name)
                else:
                    if now - h.last > self.s.dwell_s:      # a new sweep, not the same capture again
                        h.count += 1
                    h.last = now
                    if snr > h.snr_db:
                        h.level_db, h.snr_db, h.width_hz = lvl, snr, width
                    h.channel = name

    def snapshot(self) -> list[Hit]:
        with self._lock:
            return [Hit(**asdict(h)) for h in self.hits.values()]

    def clear(self) -> None:
        with self._lock:
            self.hits.clear()


def channel_for_hit(hit: Hit):
    """A ChannelConfig for a search find (#14): usual mode for the band, bandwidth from its width."""
    from .config import DEFAULT_BANDWIDTH, MODE_AM, MODE_FM, ChannelConfig, guess_mode
    mode = guess_mode(hit.frequency)
    if mode == MODE_FM:
        bw = 25_000.0 if hit.width_hz > 16_000 else 12_500.0
    elif mode == MODE_AM:
        bw = 10_000.0 if hit.width_hz > 9_000 else 8_000.0
    else:
        bw = DEFAULT_BANDWIDTH[mode]
    return ChannelConfig(name=f"Found {hit.frequency / 1e6:.4f}", frequency=float(hit.frequency), mode=mode,
                         bandwidth=bw)
