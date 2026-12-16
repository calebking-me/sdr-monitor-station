"""RDS (IEC 62106): demodulation from wide-FM IQ, block sync, groups 0A/0B/2A/2B; and an encoder."""

from __future__ import annotations

from typing import Callable, Optional

import numpy as np

IQ_RATE = 240_000.0
BIT_RATE = 1187.5
POLY = 0x5B9                                   # x^10 + x^8 + x^7 + x^5 + x^4 + x^3 + 1
OFFSETS = {"A": 0x0FC, "B": 0x198, "C": 0x168, "C'": 0x350, "D": 0x1B4}
PTY = ("None", "News", "Current affairs", "Information", "Sport", "Education", "Drama", "Culture", "Science",
       "Varied", "Pop music", "Rock music", "Easy listening", "Light classical", "Serious classical",
       "Other music", "Weather", "Finance", "Children's", "Social affairs", "Religion", "Phone-in", "Travel",
       "Leisure", "Jazz", "Country", "National music", "Oldies", "Folk", "Documentary", "Alarm test", "Alarm")
DECIM = 12                                     # 240 kHz -> 20 kHz after mixing the 57 kHz subcarrier down


def check_word(data16: int) -> int:
    reg = data16 << 10
    for i in range(25, 9, -1):
        if reg & (1 << i):
            reg ^= POLY << (i - 10)
    return reg & 0x3FF


def block_ok(word26: int) -> Optional[str]:
    data, chk = word26 >> 10, word26 & 0x3FF
    c = check_word(data)
    for name, off in OFFSETS.items():
        if c ^ off == chk:
            return name
    return None


class Demod:
    """Wide-FM IQ -> RDS data bits (differentially decoded), continuous across blocks."""

    def __init__(self, rate: float = IQ_RATE):
        from scipy.signal import firwin
        self.rate = rate
        self.prev = np.complex64(0)
        self.n = 0
        self.lp = firwin(129, 2400, fs=rate).astype(np.float32)
        self.zi = np.zeros(len(self.lp) - 1, np.complex64)
        self.fs2 = rate / DECIM
        self.spb = self.fs2 / BIT_RATE                     # samples per bit at 20 kHz (16.84)
        half = int(round(self.spb / 2))
        self.mf = np.concatenate((np.ones(half), -np.ones(half)))
        self.buf = np.zeros(0, np.complex64)
        self.yhist = np.zeros(len(self.mf) - 1, np.complex64)
        self.t = 0.0                                       # position of the next bit centre in buf
        self.last = None
        self.phase_est = None
        self._dec_off = 0

    def process(self, x: np.ndarray) -> list[int]:
        from scipy.signal import lfilter
        x = np.asarray(x, dtype=np.complex64)
        ph = np.angle(x * np.conj(np.concatenate(([self.prev], x[:-1]))))
        self.prev = x[-1] if len(x) else self.prev
        idx = self.n + np.arange(len(ph))
        self.n += len(ph)
        bb = ph * np.exp(-2j * np.pi * 57_000.0 * idx / self.rate)
        y, self.zi = lfilter(self.lp, 1.0, bb, zi=self.zi)
        start = (-self._dec_off) % DECIM
        y = y[start::DECIM]
        self._dec_off = (self._dec_off + len(ph)) % DECIM
        y = np.concatenate((self.yhist, y))
        m = np.convolve(y, self.mf[::-1], "valid") if len(y) >= len(self.mf) else np.zeros(0)
        self.yhist = y[len(y) - (len(self.mf) - 1):] if len(y) >= len(self.mf) - 1 else y
        self.buf = np.concatenate((self.buf, m.astype(np.complex64)))
        if self.phase_est is None and len(self.buf) > 200 * self.spb:
            # Bit timing: the sampling phase with the largest matched-filter output (skipping the
            # filters' start-up).
            skip = int(20 * self.spb)
            k = int((len(self.buf) - skip) // self.spb) - 1
            best = max(np.linspace(0, self.spb, 34, endpoint=False),
                       key=lambda p: np.mean(np.abs(self.buf[(skip + p + np.arange(k) * self.spb).astype(int)])))
            self.phase_est = best
            self.t = skip + best
        if self.phase_est is None:
            return []
        bits = []
        while self.t + 2 < len(self.buf):
            i = int(self.t)
            # Early-late timing nudge.
            e = abs(self.buf[min(i + 2, len(self.buf) - 1)]) - abs(self.buf[max(i - 2, 0)])
            v = self.buf[i]
            if self.last is not None:
                bits.append(1 if (v * np.conj(self.last)).real < 0 else 0)
            self.last = v
            self.t += self.spb + 0.05 * np.sign(e)
        drop = min(int(self.t), len(self.buf)) - 4         # never past the end of what we have
        if drop > 0:
            self.buf = self.buf[drop:]
            self.t -= drop
        return bits


class GroupDecoder:
    """Bits -> station info. on_update(state dict) is called when something changes."""

    def __init__(self, on_update: Callable[[dict], None]):
        self.on_update = on_update
        self.reg = 0
        self.nbits = 0
        self.synced = False
        self.expect = 0
        self.blocks: list = []
        self.errors = 0
        self.ps = [" "] * 8
        self.rt = [" "] * 64
        self.rt_ab = None
        self.state: dict = {"pi": "", "ps": "", "pty": "", "rt": "", "tp": False, "ta": False}

    def push(self, bits) -> None:
        for b in bits:
            self.reg = ((self.reg << 1) | b) & 0x3FFFFFF
            self.nbits += 1
            if not self.synced:
                if self.nbits >= 26 and block_ok(self.reg) == "A":
                    self.synced, self.expect, self.blocks, self.nbits = True, 1, [self.reg >> 10], 0
                continue
            if self.nbits < 26:
                continue
            self.nbits = 0
            want = "ABCD"[self.expect]
            got = block_ok(self.reg)
            if got == want or (want == "C" and got == "C'"):
                self.blocks.append(self.reg >> 10)
                self.errors = max(0, self.errors - 1)
            else:
                self.blocks.append(None)
                self.errors += 1
                if self.errors > 8:
                    self.synced, self.errors = False, 0
                    continue
            self.expect = (self.expect + 1) % 4
            if self.expect == 0:
                self._group(self.blocks)
                self.blocks = []

    def _group(self, g) -> None:
        a, b, c, d = g
        changed = False
        if a is not None and self.state["pi"] != f"{a:04X}":
            self.state["pi"] = f"{a:04X}"
            changed = True
        if b is None:
            return
        gtype, ver = b >> 12, (b >> 11) & 1
        pty = PTY[(b >> 5) & 0x1F]
        tp = bool(b & 0x400)
        if pty != self.state["pty"] or tp != self.state["tp"]:
            self.state.update(pty=pty, tp=tp)
            changed = True
        if gtype == 0 and d is not None:
            addr = b & 3
            self.ps[addr * 2:addr * 2 + 2] = [chr(d >> 8), chr(d & 0xFF)]
            self.state["ta"] = bool(b & 0x10)
            ps = "".join(ch if 32 <= ord(ch) < 127 else " " for ch in self.ps)
            if addr == 3 and ps.strip() and ps != self.state["ps"]:
                self.state["ps"] = ps
                changed = True
        elif gtype == 2:
            ab = (b >> 4) & 1
            if self.rt_ab is not None and ab != self.rt_ab:
                self.rt = [" "] * 64
            self.rt_ab = ab
            addr = b & 0xF
            if ver == 0 and c is not None and d is not None:
                self.rt[addr * 4:addr * 4 + 4] = [chr(c >> 8), chr(c & 0xFF), chr(d >> 8), chr(d & 0xFF)]
            elif ver == 1 and d is not None:
                self.rt[addr * 2:addr * 2 + 2] = [chr(d >> 8), chr(d & 0xFF)]
            text = "".join(self.rt).split("\r")[0]
            text = "".join(ch if 32 <= ord(ch) < 127 else " " for ch in text).strip()
            if text != self.state["rt"] and (addr == 15 or "\r" in "".join(self.rt) or len(text) > 8):
                self.state["rt"] = text
                changed = True
        if changed:
            self.on_update(dict(self.state))


# ------------------------------------------------------------------ encoding (test signals)
def group_words(pi: int, gtype: int, ver: int, pty: int, b_low: int, c: int, d: int) -> list[int]:
    b = (gtype << 12) | (ver << 11) | (pty << 5) | (b_low & 0x1F)
    words = [(pi, "A"), (b, "B"), (c, "C"), (d, "D")]
    return [(w << 10) | (check_word(w) ^ OFFSETS[o]) for w, o in words]


def station_groups(pi: int, ps: str, rt: str, pty: int = 10) -> list[int]:
    out = []
    ps = ps.ljust(8)[:8]
    for addr in range(4):
        out += group_words(pi, 0, 0, pty, addr, 0xE0CD, (ord(ps[2 * addr]) << 8) | ord(ps[2 * addr + 1]))
    rt = (rt + "\r").ljust(64)[:64]
    for addr in range(16):
        s = rt[addr * 4:addr * 4 + 4]
        out += group_words(pi, 2, 0, pty, addr, (ord(s[0]) << 8) | ord(s[1]), (ord(s[2]) << 8) | ord(s[3]))
    return out


def fm_signal(words: list[int], seconds: float, rate: float = IQ_RATE, seed: int = 0) -> np.ndarray:
    bits = []
    while len(bits) < seconds * BIT_RATE + 26:
        for w in words:
            bits += [(w >> (25 - i)) & 1 for i in range(26)]
    bits = bits[: int(seconds * BIT_RATE)]
    d, diff = 0, []
    for b in bits:
        d ^= b
        diff.append(d)
    n = int(seconds * rate)
    t = np.arange(n) / rate
    chip = (t * BIT_RATE * 2).astype(int)
    sym = np.array(diff)[np.minimum(chip // 2, len(diff) - 1)] * 2 - 1
    manch = sym * np.where(chip % 2 == 0, 1, -1)
    from scipy.signal import firwin, lfilter
    manch = lfilter(firwin(101, 2400, fs=rate), 1.0, manch)
    rng = np.random.default_rng(seed)
    audio = 0.3 * np.sin(2 * np.pi * 1000 * t)
    mpx = 0.5 * audio + 0.09 * np.sin(2 * np.pi * 19_000 * t) + 0.05 * manch * np.sin(2 * np.pi * 57_000 * t)
    phase = 2 * np.pi * 75_000 * np.cumsum(mpx) / rate
    x = np.exp(1j * phase) + 0.02 * (rng.normal(size=n) + 1j * rng.normal(size=n))
    return x.astype(np.complex64)
