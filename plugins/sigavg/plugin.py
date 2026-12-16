"""Signal average (#51): the average signal level of a channel over a period you choose.

Made for aiming antennas, comparing antennas / cables / preamps, and finding the
best spot: it measures the channel's power straight from the IQ samples (not
the squelch), averages it in linear power over the period (1 s to 10 min,
sliding or one fixed period after another), and shows a big readout with the
peak, minimum, spread, the change since the last period and the best average
seen since you reset. An optional tone rises in pitch as the signal gets
stronger, so you can aim without looking at the screen.

Uses only the public plugin API.
"""

from __future__ import annotations

import math
import time
from collections import deque
from typing import Optional

import numpy as np

from sdrscanner.plugins.api import INPUT_IQ, ChannelBlock, Plugin, Setting

IQ_RATE = 16_000.0
SLICE_S = 0.1                 # power is kept in 100 ms slices; averages are made from them
TONE_RATE = 48_000
TONE_LO, TONE_HI = 300.0, 1800.0
PUBLISH_S = 0.2


def db(p: float) -> float:
    return 10.0 * math.log10(max(p, 1e-15))


class _Chan:
    def __init__(self, name: str):
        self.name = name
        self.slices: deque = deque()          # (time, mean power) per slice
        self.acc_p = 0.0
        self.acc_n = 0
        self.acc_t = 0.0
        self.prev_avg: Optional[float] = None  # dB, the previous complete period (fixed mode)
        self.period_start = 0.0
        self.best: Optional[float] = None
        self.best_t = 0.0
        self.last_pub = 0.0
        self.phase = 0.0
        self.now_db = -150.0                  # short-term level for the tone


class SignalAveragePlugin(Plugin):
    id = "sigavg"
    name = "Signal average"
    description = ("Average signal level of a channel over a period you choose (1 s to 10 min), with peak, "
                   "minimum, spread, change and best-so-far. For aiming antennas and comparing setups; an "
                   "optional tone rises in pitch as the signal gets stronger.")
    version = "1.0"
    author = "SDR Scanner"
    api_version = 3
    input = INPUT_IQ
    iq_rate = IQ_RATE
    modes = ("FM", "AM", "USB", "LSB")
    replaces_audio = True
    columns = (("channel", "Channel"), ("avg", "Average (dBFS)"), ("peak", "Peak"), ("min", "Minimum"),
               ("spread", "Spread (dB)"), ("delta", "Change (dB)"), ("best", "Best average"),
               ("period", "Period (s)"))
    settings = (
        Setting("period", "Averaging period (seconds)", "float", 10.0,
                "How long each average covers", minimum=1.0, maximum=600.0),
        Setting("mode", "Averaging", "choice", "sliding",
                "Sliding: always the last period. Fixed: one complete period after another (the change "
                "column then compares with the previous period)",
                choices=(("sliding", "Sliding window"), ("fixed", "Fixed periods"))),
        Setting("width", "Measured bandwidth (kHz)", "float", 12.5,
                "The width around the channel frequency whose power is measured", minimum=0.5, maximum=15.0),
        Setting("tone", "Aiming tone", "bool", False,
                "Replace the channel's audio with a tone whose pitch follows the signal level"),
        Setting("tone_lo", "Tone: level at the lowest pitch (dBFS)", "float", -100.0, minimum=-150.0,
                maximum=0.0),
        Setting("tone_hi", "Tone: level at the highest pitch (dBFS)", "float", -40.0, minimum=-150.0,
                maximum=0.0),
    )

    def __init__(self, host):
        super().__init__(host)
        self._ch: dict[str, _Chan] = {}
        self._taps: Optional[np.ndarray] = None
        self.settings_changed()

    def settings_changed(self) -> None:
        self._period = float(self.host.setting("period"))
        self._fixed = self.host.setting("mode") == "fixed"
        self._tone = bool(self.host.setting("tone"))
        self._lo = float(self.host.setting("tone_lo"))
        self._hi = max(self._lo + 1.0, float(self.host.setting("tone_hi")))
        width = float(self.host.setting("width")) * 1e3
        self._taps = self._filter(width)
        self._zi: dict[str, np.ndarray] = {}

    @staticmethod
    def _filter(width: float) -> Optional[np.ndarray]:
        if width >= IQ_RATE * 0.9:
            return None
        from scipy.signal import firwin
        return firwin(63, width / 2, fs=IQ_RATE).astype(np.float32)

    def reset(self) -> None:
        """Forget the best value and the history (the panel's Reset button)."""
        for c in self._ch.values():
            c.slices.clear()
            c.best, c.prev_avg = None, None

    def wants_audio_for(self, channel_id: str) -> bool:
        return self._tone and channel_id in self._ch

    def channel_removed(self, channel_id: str) -> None:
        self._ch.pop(channel_id, None)
        self._zi.pop(channel_id, None)

    def process(self, block: ChannelBlock) -> None:
        x = np.asarray(block.samples)
        if not len(x):
            return
        cid = block.channel_id
        ch = self._ch.get(cid)
        if ch is None:
            ch = self._ch[cid] = _Chan(block.channel_name)
            ch.period_start = block.time
        ch.name = block.channel_name
        if self._taps is not None:
            from scipy.signal import lfilter
            zi = self._zi.get(cid)
            if zi is None:
                zi = np.zeros(len(self._taps) - 1, np.complex64)
            x, self._zi[cid] = lfilter(self._taps, 1.0, x, zi=zi)
        p = np.abs(x) ** 2
        rate = block.rate or IQ_RATE
        n_slice = max(1, int(rate * SLICE_S))
        t = block.time
        i = 0
        while i < len(p):
            take = min(len(p) - i, n_slice - ch.acc_n)
            ch.acc_p += float(p[i:i + take].sum())
            ch.acc_n += take
            i += take
            if ch.acc_n >= n_slice:
                ts = t + i / rate
                ch.slices.append((ts, ch.acc_p / ch.acc_n))
                ch.now_db = db(ch.acc_p / ch.acc_n)
                ch.acc_p, ch.acc_n = 0.0, 0
        end = t + len(p) / rate
        self._trim(ch, end)
        if self._tone:
            self._play_tone(cid, ch, len(p) / rate)
        if end - ch.last_pub >= PUBLISH_S:
            ch.last_pub = end
            self._publish(cid, ch, end)

    def _trim(self, ch: _Chan, now: float) -> None:
        if self._fixed:
            if now - ch.period_start >= self._period and ch.slices:
                vals = [v for ts, v in ch.slices if ts > ch.period_start]
                if vals:
                    ch.prev_avg = db(float(np.mean(vals)))
                    self._note_best(ch, ch.prev_avg, now)
                ch.period_start = now
                ch.slices.clear()
        else:
            while ch.slices and now - ch.slices[0][0] > self._period:
                ch.slices.popleft()

    def _note_best(self, ch: _Chan, value: float, now: float) -> None:
        if ch.best is None or value > ch.best:
            ch.best, ch.best_t = value, now

    def stats(self, cid: str) -> Optional[dict]:
        ch = self._ch.get(cid)
        if ch is None or not ch.slices:
            return None
        vals = np.array([v for _, v in ch.slices])
        avg = db(float(vals.mean()))
        dbs = 10 * np.log10(np.maximum(vals, 1e-15))
        covered = ch.slices[-1][0] - ch.slices[0][0] + SLICE_S
        return {"avg": avg, "peak": float(dbs.max()), "min": float(dbs.min()), "spread": float(dbs.std()),
                "covered": covered}

    def _publish(self, cid: str, ch: _Chan, now: float) -> None:
        st = self.stats(cid)
        if st is None:
            return
        full = st["covered"] >= self._period * 0.95
        if not self._fixed and full:
            self._note_best(ch, st["avg"], now)
        delta = None
        if self._fixed:
            delta = st["avg"] - ch.prev_avg if ch.prev_avg is not None else None
        else:
            old = [v for ts, v in ch.slices if ts <= ch.slices[0][0] + 1.0]
            new = [v for ts, v in ch.slices if ts >= ch.slices[-1][0] - 1.0]
            if full and old and new:
                delta = db(float(np.mean(new))) - db(float(np.mean(old)))
        self.host.publish({
            "_key": cid, "channel": ch.name, "avg": round(st["avg"], 1), "peak": round(st["peak"], 1),
            "min": round(st["min"], 1), "spread": round(st["spread"], 1),
            "delta": "" if delta is None else round(delta, 1),
            "best": "" if ch.best is None else round(ch.best, 1),
            "period": round(min(st["covered"], self._period), 1), "_full": full, "_now": round(ch.now_db, 1),
            "_lo": self._lo, "_hi": self._hi, "_time": time.time()})

    def _play_tone(self, cid: str, ch: _Chan, seconds: float) -> None:
        frac = min(1.0, max(0.0, (ch.now_db - self._lo) / (self._hi - self._lo)))
        f = TONE_LO * (TONE_HI / TONE_LO) ** frac            # equal steps in pitch per dB
        n = int(round(seconds * TONE_RATE))
        if n <= 0:
            return
        ph = ch.phase + 2 * np.pi * f / TONE_RATE * np.arange(1, n + 1)
        ch.phase = float(ph[-1] % (2 * np.pi))
        self.host.play(cid, (0.25 * np.sin(ph)).astype(np.float32), TONE_RATE)

    def create_panel(self, parent=None):
        from .panel import AveragePanel
        return AveragePanel(self, parent)

    @classmethod
    def self_test(cls, run):
        rng = np.random.default_rng(1)
        n = int(IQ_RATE * 3)
        x = (0.01 * np.exp(2j * np.pi * 1000 * np.arange(n) / IQ_RATE)
             + 1e-4 * (rng.normal(size=n) + 1j * rng.normal(size=n))).astype(np.complex64)
        rows = run(x)
        if not rows:
            raise RuntimeError("no reading")
        avg = float(rows[-1]["avg"])
        if abs(avg + 40.0) > 1.0:
            raise RuntimeError(f"average {avg} dBFS (expected -40)")
        return f"average {avg:.1f} dBFS for a -40 dBFS carrier"
