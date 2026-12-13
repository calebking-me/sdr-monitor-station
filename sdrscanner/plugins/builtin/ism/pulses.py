"""On-off keyed packets (433 / 868 / 915 MHz sensors, remotes, doorbells): pulse extraction and
the three common codings - pulse width (PWM), pulse position / gap width (PPM) and Manchester."""

from __future__ import annotations

from typing import Optional

import numpy as np


def two_clusters(v: np.ndarray) -> Optional[tuple[float, float]]:
    """(short, long) centres if the values form two clearly separate groups, else None (one group)."""
    v = np.sort(np.asarray(v, float))
    if len(v) < 4:
        return None
    gaps = np.diff(v)
    k = int(np.argmax(gaps))
    lo, hi = v[:k + 1], v[k + 1:]
    if len(lo) == 0 or len(hi) == 0 or hi.mean() < 1.5 * lo.mean():
        return None
    return float(np.median(lo)), float(np.median(hi))


def analyse(pulses: list[int], gaps: list[int], rate: float) -> Optional[dict]:
    """Classify and decode one packet. pulses[i] is followed by gaps[i] (samples)."""
    if len(pulses) < 8:
        return None
    p = np.array(pulses, float) / rate * 1e6
    g = np.array(gaps[:-1], float) / rate * 1e6 if len(gaps) > 1 else np.zeros(0)
    pc, gc = two_clusters(p), two_clusters(g)
    bits: list[int] = []
    kind = ""
    if pc and not gc:
        kind = "PWM"
        thr = (pc[0] + pc[1]) / 2
        bits = [int(w > thr) for w in p]
        short, long_ = pc
    elif gc and not pc:
        kind = "PPM"
        thr = (gc[0] + gc[1]) / 2
        bits = [int(w > thr) for w in g]
        short, long_ = gc
    elif pc and gc and abs(pc[1] / pc[0] - 2) < 0.4 and abs(gc[1] / gc[0] - 2) < 0.4:
        kind = "Manchester"
        half = (pc[0] + gc[0]) / 2
        levels = []
        for i, w in enumerate(p):
            levels += [1] * int(round(w / half))
            if i < len(g):
                levels += [0] * int(round(g[i] / half))
        bits = [levels[i] for i in range(0, len(levels) - 1, 2)]
        short, long_ = half, 2 * half
    else:
        return None
    nbits = len(bits)
    pad = bits + [0] * (-nbits % 4)
    hexs = "".join(f"{int(''.join(map(str, pad[i:i + 4])), 2):X}" for i in range(0, len(pad), 4))
    return {"coding": kind, "short_us": round(short), "long_us": round(long_), "bits": nbits, "hex": hexs}


class PulseFinder:
    """Magnitude samples -> packets (lists of pulse / gap lengths), with a tracked noise floor."""

    def __init__(self, rate: float, end_gap_s: float = 0.006):
        self.rate = rate
        self.floor = None
        self.state = 0
        self.run = 0
        self.pulses: list[int] = []
        self.gaps: list[int] = []
        self.end_gap = int(end_gap_s * rate)
        self.min_pulse = max(2, int(40e-6 * rate))
        self.max_pulses = 2048                    # a packet longer than this is noise: start over
        self.max_pulse = int(0.05 * rate)         # a "pulse" longer than 50 ms is a carrier, not OOK

    def push(self, mag: np.ndarray) -> list[tuple[list[int], list[int]]]:
        out = []
        q = float(np.median(mag)) if len(mag) else 0.0
        self.floor = q if self.floor is None else 0.9 * self.floor + 0.1 * min(q, self.floor * 3 + 1e-12)
        on_t, off_t = self.floor * 6 + 1e-9, self.floor * 3 + 1e-9
        for v in mag:
            if self.state == 0:
                if v > on_t:
                    if self.pulses and self.run <= self.end_gap:
                        self.gaps.append(self.run)
                    self.state, self.run = 1, 1
                else:
                    self.run += 1
                    if self.pulses and self.run == self.end_gap:
                        self.gaps.append(self.run)
                        out.append((self.pulses, self.gaps))
                        self.pulses, self.gaps = [], []
            else:
                if v < off_t:
                    if self.run >= self.min_pulse:
                        self.pulses.append(self.run)
                        self.state, self.run = 0, 1
                        if len(self.pulses) > self.max_pulses:
                            self.pulses, self.gaps = [], []
                    else:                                   # a noise spike: part of the gap
                        self.state = 0
                        self.run = (self.gaps.pop() if self.gaps else self.end_gap + 1) + self.run
                else:
                    self.run += 1
                    if self.run > self.max_pulse:          # a steady carrier: drop the packet
                        self.pulses, self.gaps = [], []
                        self.run = self.max_pulse
        return out


def ook_signal(bits, coding: str = "PWM", rate: int = 48000, short_us: int = 400, long_us: int = 1200,
               amp: float = 0.3, seed: int = 0) -> np.ndarray:
    """A test packet (complex baseband) with a lead and tail of noise."""
    s, l = int(short_us * rate / 1e6), int(long_us * rate / 1e6)
    env: list[float] = [0.0] * int(0.01 * rate)
    for b in bits:
        if coding == "PWM":
            env += [1.0] * (l if b else s) + [0.0] * s
        elif coding == "PPM":
            env += [1.0] * s + [0.0] * (l if b else s)
        else:                                     # Manchester: 1 = high-low, 0 = low-high
            env += ([1.0] * s + [0.0] * s) if b else ([0.0] * s + [1.0] * s)
    env += [0.0] * int(0.02 * rate)
    rng = np.random.default_rng(seed)
    e = np.array(env)
    n = len(e)
    return (amp * e + 0.005 * (rng.normal(size=n) + 1j * rng.normal(size=n))).astype(np.complex64)
