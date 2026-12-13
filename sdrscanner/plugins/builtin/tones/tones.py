"""Tone tables and a frame-by-frame detector for DTMF, sequential 5-tone and SELCAL."""

from __future__ import annotations

from typing import Callable, Optional

import numpy as np

RATE = 8000
FRAME = 240                 # 30 ms analysis window
HOP = 80                    # every 10 ms

DTMF_LOW = (697.0, 770.0, 852.0, 941.0)
DTMF_HIGH = (1209.0, 1336.0, 1477.0, 1633.0)
DTMF_KEYS = ("123A", "456B", "789C", "*0#D")

FIVE_TONE = {   # system -> (tones for digits 0-9, repeat tone, nominal tone length s)
    "ZVEI1": ((2400, 1060, 1160, 1270, 1400, 1530, 1670, 1830, 2000, 2200), 2600, 0.070),
    "CCIR": ((1981, 1124, 1197, 1275, 1358, 1446, 1540, 1640, 1747, 1860), 2110, 0.100),
    "EEA": ((1981, 1124, 1197, 1275, 1358, 1446, 1540, 1640, 1747, 1860), 2110, 0.040),
}
SELCAL = {"A": 312.6, "B": 346.7, "C": 384.6, "D": 426.6, "E": 473.2, "F": 524.8, "G": 582.1, "H": 645.7,
          "J": 716.1, "K": 794.3, "L": 881.0, "M": 977.2, "P": 1083.9, "Q": 1202.3, "R": 1333.5, "S": 1479.1}


SEL_FRAME = 1200            # 150 ms: SELCAL tones are close together (A-B 34 Hz) and long (1 s)


def _bank(freqs, n: int = FRAME) -> np.ndarray:
    t = np.arange(n) / RATE
    w = np.hanning(n)
    return np.exp(-2j * np.pi * np.outer(freqs, t)) * w


class ToneDetector:
    """Feed 8 kHz audio; calls on_event(kind, text) for each DTMF digit string, 5-tone sequence or SELCAL code."""

    def __init__(self, on_event: Callable[[str, str], None], dtmf: bool = True, five: Optional[str] = "ZVEI1",
                 selcal: bool = True):
        self.on_event = on_event
        self.dtmf, self.five, self.selcal = dtmf, five, selcal
        self._buf = np.zeros(0)
        self._t = 0.0
        self.B_d = _bank(DTMF_LOW + DTMF_HIGH)
        if five:
            digits, rep, self.five_len = FIVE_TONE[five]
            self.five_freqs = list(digits) + [rep]
            self.B_5 = _bank(self.five_freqs)
        self.sel_names = list(SELCAL)
        self.B_s = _bank(list(SELCAL.values()), SEL_FRAME)
        self._hist = np.zeros(SEL_FRAME)
        self._d = {"cur": None, "n": 0, "gap": 0, "text": "", "emitted": False}
        self._f = {"cur": None, "n": 0, "gap": 0, "seq": []}
        self._s = {"cur": None, "n": 0, "pairs": [], "last": -1e9}

    def push(self, x: np.ndarray) -> None:
        buf = np.concatenate((self._buf, x))
        i = 0
        while i + FRAME <= len(buf):
            fr = buf[i:i + FRAME]
            e = float(np.dot(fr, fr)) / FRAME
            self._hist = np.concatenate((self._hist[HOP:], buf[i + FRAME - HOP:i + FRAME]))
            self._frame(fr, e)
            i += HOP
            self._t += HOP / RATE
        self._buf = buf[i:]

    def flush(self) -> None:
        for _ in range(60):
            self._hist = np.concatenate((self._hist[HOP:], np.zeros(HOP)))
            self._frame(np.zeros(FRAME), 0.0)
            self._t += HOP / RATE

    # -- per frame
    @staticmethod
    def _powers(B, fr):
        n = len(fr)
        return np.abs(B @ fr) ** 2 / (n * n / 8)      # = the tone's mean-square level

    def _frame(self, fr: np.ndarray, e: float) -> None:
        quiet = e < 1e-6
        if self.dtmf:
            key = None
            if not quiet:
                p = self._powers(self.B_d, fr)
                lo, hi = int(np.argmax(p[:4])), int(np.argmax(p[4:]))
                plo, phi = p[lo], p[4 + hi]
                others = np.sort(p[:4])[-2], np.sort(p[4:])[-2]
                if plo + phi > 0.6 * e and plo > 6 * others[0] and phi > 6 * others[1] \
                        and 0.16 < phi / plo < 6.3:
                    key = DTMF_KEYS[lo][hi]
            self._dtmf_step(key)
        if self.five:
            tone = None
            if not quiet:
                p = self._powers(self.B_5, fr)
                k = int(np.argmax(p))
                if p[k] > 0.6 * e and p[k] > 8 * np.sort(p)[-2]:
                    tone = k
            self._five_step(tone)
        if self.selcal:
            pair = None
            h = self._hist
            eh = float(np.dot(h, h)) / len(h)
            if eh > 1e-6:
                p = self._powers(self.B_s, h)
                e = eh
                order = np.argsort(p)[::-1]
                a, b = order[0], order[1]
                if p[a] + p[b] > 0.6 * e and p[b] > 4 * p[order[2]] and p[b] > 0.2 * p[a]:
                    pair = "".join(sorted((self.sel_names[a], self.sel_names[b])))
            self._sel_step(pair)

    def _dtmf_step(self, key) -> None:
        d = self._d
        if key is not None and key == d["cur"]:
            d["n"] += 1
            if d["n"] == 4 and not d["emitted"]:            # 40 ms of one key
                d["text"] += key
                d["emitted"] = True
            d["gap"] = 0
        elif key is not None:
            d["cur"], d["n"], d["emitted"], d["gap"] = key, 1, False, 0
        else:
            d["gap"] += 1
            if d["gap"] >= 3:
                d["cur"], d["emitted"] = None, False
            if d["text"] and d["gap"] >= 150:              # 1.5 s after the last key
                self.on_event("DTMF", d["text"])
                d["text"] = ""

    def _five_step(self, tone) -> None:
        f = self._f
        need = max(2, int(self.five_len * 100 * 0.6))
        if tone is not None and tone == f["cur"]:
            f["n"] += 1
            if f["n"] == need:
                rep = tone == len(self.five_freqs) - 1
                if rep and f["seq"]:
                    f["seq"].append(f["seq"][-1])
                elif not rep:
                    f["seq"].append(str(tone))
            f["gap"] = 0
        elif tone is not None:
            f["cur"], f["n"], f["gap"] = tone, 1, 0
        else:
            f["gap"] += 1
            f["cur"] = None
            if f["seq"] and f["gap"] >= max(6, int(self.five_len * 100 * 3)):
                if len(f["seq"]) >= 5:
                    self.on_event(f"5-tone {self.five}", "".join(f["seq"]))
                f["seq"] = []

    def _sel_step(self, pair) -> None:
        s = self._s
        if pair is not None and pair == s["cur"]:
            s["n"] += 1
            if s["n"] == 60:                               # 0.6 s of the same two tones
                s["pairs"].append(pair)
                s["last"] = self._t
                if len(s["pairs"]) == 2:
                    self.on_event("SELCAL", f"{s['pairs'][0]}-{s['pairs'][1]}")
                    s["pairs"] = []
        else:
            s["cur"], s["n"] = pair, 1 if pair else 0
            if s["pairs"] and self._t - s["last"] > 3.0:
                s["pairs"] = []


# ------------------------------------------------------------------ test signals
def dtmf_signal(keys: str, rate: int = 48000, on: float = 0.08, off: float = 0.08) -> np.ndarray:
    out = []
    for k in keys:
        r = next(i for i, row in enumerate(DTMF_KEYS) if k in row)
        c = DTMF_KEYS[r].index(k)
        t = np.arange(int(on * rate)) / rate
        out += [0.3 * np.sin(2 * np.pi * DTMF_LOW[r] * t) + 0.3 * np.sin(2 * np.pi * DTMF_HIGH[c] * t),
                np.zeros(int(off * rate))]
    return np.concatenate(out).astype(np.float32)


def five_tone_signal(digits: str, system: str = "ZVEI1", rate: int = 48000) -> np.ndarray:
    tones, rep, dur = FIVE_TONE[system]
    seq, prev = [], None
    for ch in digits:
        f = rep if ch == prev else tones[int(ch)]
        seq.append(f)
        prev = ch
    t = np.arange(int(dur * rate)) / rate
    return np.concatenate([0.5 * np.sin(2 * np.pi * f * t) for f in seq]).astype(np.float32)


def selcal_signal(code: str, rate: int = 48000) -> np.ndarray:
    a, b = code.replace("-", "")[:2], code.replace("-", "")[2:4]
    t = np.arange(rate) / rate
    gap = np.zeros(int(0.2 * rate))
    tone = [0.3 * (np.sin(2 * np.pi * SELCAL[p[0]] * t) + np.sin(2 * np.pi * SELCAL[p[1]] * t)) for p in (a, b)]
    return np.concatenate((tone[0], gap, tone[1])).astype(np.float32)
