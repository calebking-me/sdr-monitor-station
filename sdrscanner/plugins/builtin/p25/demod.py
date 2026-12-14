"""P25 symbol recovery from complex baseband: works for C4FM, CQPSK and simulcast (LSM) alike.

Every P25 modulation can be received as differential phase: over one symbol the
carrier phase moves by +135, +45, -45 or -135 degrees (symbols +3, +1, -1, -3).
For C4FM this is the integral of the FM deviation (+-1800 Hz, +-600 Hz at 4800
symbols/s); for CQPSK / LSM (simulcast) and Phase 2 H-DQPSK (6000 symbols/s) it
is how the modulation is defined. So one receiver handles all of them, and
unlike an FM discriminator it is not upset by the amplitude dips of linear
modulation, which is why simulcast systems decode badly with "C4FM" receivers.

Symbol timing and the carrier offset are estimated together, block by block,
from the fourth power of the one-symbol phase difference: at the right sampling
instant it is the same (-1) for every symbol, so its mean gives the frequency
offset and its periodicity gives the timing (an Oerder-Meyr style estimator,
fully vectorised; no per-sample loop).
"""

from __future__ import annotations

import numpy as np
from scipy import signal


def rrc_taps(sps: int, alpha: float = 0.2, span: int = 6) -> np.ndarray:
    t = np.arange(-span * sps, span * sps + 1) / sps
    with np.errstate(divide="ignore", invalid="ignore"):
        h = np.sinc(t) * np.cos(np.pi * alpha * t) / (1 - (2 * alpha * t) ** 2)
    sing = np.isclose(np.abs(2 * alpha * t), 1.0)
    h[sing] = np.pi / 4 * np.sinc(1 / (2 * alpha))
    return (h / h.sum()).astype(np.float32)


class SymbolDemod:
    """Complex samples (rate Hz) in, soft symbols (about -3, -1, +1, +3) out. Streaming."""

    BLOCK_SYMBOLS = 96

    def __init__(self, rate: int = 48_000, baud: int = 4800, c4fm: bool = False):
        if rate % baud:
            raise ValueError("the sample rate must be a multiple of the symbol rate")
        self.rate, self.baud, self.c4fm = rate, baud, c4fm
        self.sps = rate // baud
        # Linear modulation: the matched root-raised-cosine filter. C4FM (FM) is wider than that,
        # and its phase is wanted undistorted: a plain low-pass filter.
        self.taps = (signal.firwin(8 * self.sps + 1, 1.2 * baud, fs=rate).astype(np.float32) if c4fm
                     else rrc_taps(self.sps))
        self.reset()

    def reset(self) -> None:
        self._zi = np.zeros(len(self.taps) - 1, np.complex64)
        self._buf = np.zeros(0, np.complex64)
        self._base = 0              # absolute index of _buf[0]
        self._next = None           # absolute (fractional) sample index of the next symbol
        self._prev = None           # previous symbol's complex sample
        self._tim = 0j              # smoothed timing phasor
        self._frq = 0j              # smoothed carrier phasor (4th power)
        self.level = 0.0            # mean |sample|, for squelch-like decisions
        self.quality = 0.0          # 0..1, how tightly the symbols cluster (1 = perfect)

    def push(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, np.complex64)
        if not len(x):
            return np.zeros(0, np.float32)
        y, self._zi = signal.lfilter(self.taps, 1.0, x, zi=self._zi)
        self._buf = np.concatenate((self._buf, y.astype(np.complex64)))
        out = []
        sps = self.sps
        blk = self.BLOCK_SYMBOLS * sps
        while len(self._buf) >= blk + 2 * sps:
            out.append(self._block(blk))
        return np.concatenate(out) if out else np.zeros(0, np.float32)

    def _block(self, blk: int) -> np.ndarray:
        sps = self.sps
        z = self._buf
        seg = z[sps:sps + blk]
        p = (seg * np.conj(z[:blk])).astype(np.complex128)     # one-symbol phase difference
        mag = np.abs(p)
        u = p / np.maximum(mag, 1e-30)
        q = u ** 4 * mag
        m = -q.mean()
        self._frq = 0.6 * self._frq + m
        rot = np.angle(self._frq) / 4                    # carrier offset, radians per symbol
        r = np.real(q * np.exp(-4j * rot)) * -1.0
        n = np.arange(sps, sps + blk) + self._base
        c = np.sum(r * np.exp(-2j * np.pi * (n % sps) / sps))
        self._tim = 0.6 * self._tim + c / (abs(c) + 1e-20)
        phase = (-np.angle(self._tim) / (2 * np.pi) * sps) % sps   # symbol centres: n = phase (mod sps)
        if self._next is None:
            k = self._base + sps
            self._next = k + ((phase - k) % sps)
        else:
            err = (phase - self._next) % sps
            if err > sps / 2:
                err -= sps
            self._next += 0.3 * err
        # Symbols whose interpolation stays inside this block.
        end = self._base + sps + blk
        ts = []
        t = self._next
        while t < end:
            ts.append(t)
            t += sps
        self._next = t
        if not ts:
            self._buf, self._base = z[blk:], self._base + blk
            return np.zeros(0, np.float32)
        ts = np.array(ts) - self._base
        i0 = np.floor(ts).astype(int)
        fr = (ts - i0).astype(np.float32)
        s = z[i0] * (1 - fr) + z[np.minimum(i0 + 1, len(z) - 1)] * fr
        prev = self._prev if self._prev is not None else s[0]
        allz = np.concatenate(([prev], s))
        d = allz[1:] * np.conj(allz[:-1]) * np.exp(-1j * rot)
        self._prev = s[-1]
        soft = (np.angle(d) / (np.pi / 4)).astype(np.float32)
        self.level = float(np.mean(np.abs(s)))
        e = np.abs(soft - (2 * np.floor(soft / 2) + 1))   # distance to the nearest odd level
        self.quality = float(max(0.0, 1.0 - 2.0 * np.mean(e)))
        # Keep the tail for the next block.
        keep = blk
        self._buf = z[keep:]
        self._base += keep
        return soft


def slice_dibits(soft: np.ndarray) -> np.ndarray:
    """Soft symbols -> dibits (+3 -> 01, +1 -> 00, -1 -> 10, -3 -> 11)."""
    s = np.asarray(soft)
    d = np.where(s >= 2, 1, np.where(s >= 0, 0, np.where(s >= -2, 2, 3)))
    return d.astype(np.uint8)


DIBIT_LEVEL = np.array([1.0, 3.0, -1.0, -3.0], np.float32)


def fsk4_audio(dibits: np.ndarray, sps: int, amplitude: float = 0.6) -> np.ndarray:
    """A clean 4-level FSK (discriminator-style) waveform of the dibits, e.g. for an external decoder."""
    lv = DIBIT_LEVEL[np.asarray(dibits, np.int64)] / 3.0 * amplitude
    return np.repeat(lv, sps).astype(np.float32)


def modulate(dibits, baud: int = 4800, rate: int = 48_000, cqpsk: bool = True, snr_db: float = 40.0,
             offset_hz: float = 0.0, seed: int = 0, timing: float = 0.0) -> np.ndarray:
    """Test signal: the dibits as CQPSK (RRC pulses, differential phase) or C4FM (FM), complex baseband."""
    rng = np.random.default_rng(seed)
    sps = rate // baud
    lv = DIBIT_LEVEL[np.asarray(dibits, np.int64)]
    if cqpsk:
        ph = np.cumsum(lv * np.pi / 4)
        sym = np.exp(1j * ph)
        up = np.zeros(len(sym) * sps, complex)
        up[::sps] = sym
        x = np.convolve(up, rrc_taps(sps) * sps, "same")
    else:
        up = np.zeros(len(lv) * sps)
        up[::sps] = lv * 600.0
        t = np.arange(-6 * sps, 6 * sps + 1) / sps
        with np.errstate(divide="ignore", invalid="ignore"):
            rc = np.sinc(t) * np.cos(np.pi * 0.2 * t) / (1 - (0.4 * t) ** 2)
        rc[~np.isfinite(rc)] = np.pi / 4 * np.sinc(1 / 0.4)
        f = np.convolve(up, rc, "same")             # raised-cosine (Nyquist) frequency pulses
        x = np.exp(2j * np.pi * np.cumsum(f) / rate)
    if timing:
        x = np.interp(np.arange(len(x)) + timing * sps, np.arange(len(x)), x.real) + \
            1j * np.interp(np.arange(len(x)) + timing * sps, np.arange(len(x)), x.imag)
    x = x * np.exp(2j * np.pi * offset_hz * np.arange(len(x)) / rate)
    p = np.mean(np.abs(x) ** 2)
    n = np.sqrt(p / 10 ** (snr_db / 10) / 2)
    x = x + n * (rng.standard_normal(len(x)) + 1j * rng.standard_normal(len(x)))
    return x.astype(np.complex64)
