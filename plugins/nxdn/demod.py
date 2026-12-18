"""NXDN four-level FSK: symbol recovery from complex baseband, and test signals.

NXDN sends 4FSK: NXDN48 at 2400 symbols/s with +-1050 / +-350 Hz, NXDN96 at 4800
symbols/s with +-2400 / +-800 Hz (symbols +3, +1, -1, -3). Off the air (a NEXEDGE
4800 control channel) the frequency already has Nyquist (raised-cosine) shaped
symbols, with no inter-symbol interference at the symbol centres: a matched
root-raised-cosine filter in the receiver would add some. So the receiver takes the
FM discriminator of the channel, low-passes it at about 0.65 x the symbol rate
(noise only), finds the symbol timing from the spectral line of the squared signal
at the symbol rate (Oerder-Meyr), removes the frequency offset (the mean) and
scales by the inner and outer symbols' sizes, so the symbols come out at about +-1
and +-3 whatever the deviation, the offset and the mix of symbols. Vectorised per
block; no per-sample loop.
"""

from __future__ import annotations

import numpy as np
from scipy import signal

BAUD = {"nxdn48": 2400, "nxdn96": 4800}
OUTER_HZ = {2400: 1050.0, 4800: 2400.0}         # deviation of the +-3 symbols
DIBIT_LEVEL = np.array([1.0, 3.0, -1.0, -3.0], np.float32)
LOWPASS = 0.65                                   # receive filter cut-off, x the symbol rate


def lowpass_taps(sps: int, span: int = 8) -> np.ndarray:
    """The receive filter: a low-pass at LOWPASS x the symbol rate (sps samples per symbol)."""
    return signal.firwin(span * sps + 1, LOWPASS / sps * 2, window="hamming").astype(np.float32)


def rc_taps(sps: int, alpha: float = 0.2, span: int = 8) -> np.ndarray:
    """A raised-cosine (Nyquist) pulse: how the transmitter shapes the frequency (test signals)."""
    h = np.convolve(rrc_taps(sps, alpha, span), rrc_taps(sps, alpha, span))
    return (h / h.sum()).astype(np.float32)


def rrc_taps(sps: int, alpha: float = 0.2, span: int = 8) -> np.ndarray:
    t = np.arange(-span * sps, span * sps + 1) / sps
    with np.errstate(divide="ignore", invalid="ignore"):
        h = (np.sin(np.pi * t * (1 - alpha)) + 4 * alpha * t * np.cos(np.pi * t * (1 + alpha))) / \
            (np.pi * t * (1 - (4 * alpha * t) ** 2))
    h[t == 0] = 1 - alpha + 4 * alpha / np.pi
    sing = np.isclose(np.abs(4 * alpha * t), 1.0)
    h[sing] = alpha / np.sqrt(2) * ((1 + 2 / np.pi) * np.sin(np.pi / (4 * alpha)) +
                                    (1 - 2 / np.pi) * np.cos(np.pi / (4 * alpha)))
    return (h / h.sum()).astype(np.float32)


class FSK4Demod:
    """Complex samples (rate Hz) in, soft symbols (about -3, -1, +1, +3) out. Streaming."""

    # Timing loop settings: the best on an off-air NEXEDGE 4800 control channel recording (whose timing wanders
    # and jumps: lost samples, or simulcast transmitters taking turns).
    BLOCK_SYMBOLS = 48
    EYE_SMOOTH = 0.3              # memory of the per-phase eye measure, per block
    TIMING_GAIN = 0.6             # how far each block moves the sampling instant toward the best phase

    def __init__(self, rate: int = 48_000, baud: int = 2400):
        if rate % baud:
            raise ValueError("the sample rate must be a multiple of the symbol rate")
        self.rate, self.baud, self.sps = rate, baud, rate // baud
        self.taps = lowpass_taps(self.sps)
        self.reset()

    def reset(self) -> None:
        self._zi = np.zeros(len(self.taps) - 1, np.float32)
        self._last = None             # previous complex sample (for the discriminator)
        self._buf = np.zeros(0, np.float32)
        self._base = 0
        self._next = None
        self._tim = 0j
        self._eye = None              # per sampling phase: how far the symbols land from the four levels
        self._dc = None
        self._size = None
        self.offset_hz = 0.0          # the signal's frequency offset
        self.quality = 0.0            # 0..1: how tightly the symbols cluster

    def push(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, np.complex64)
        if not len(x):
            return np.zeros(0, np.float32)
        prev = self._last if self._last is not None else x[0]
        z = np.concatenate(([prev], x))
        self._last = x[-1]
        f = (np.angle(z[1:] * np.conj(z[:-1])) * (self.rate / (2 * np.pi))).astype(np.float32)   # Hz
        y, self._zi = signal.lfilter(self.taps, 1.0, f, zi=self._zi)
        self._buf = np.concatenate((self._buf, y.astype(np.float32)))
        out = []
        blk = self.BLOCK_SYMBOLS * self.sps
        while len(self._buf) >= blk + 2 * self.sps:
            out.append(self._block(blk))
        return np.concatenate(out) if out else np.zeros(0, np.float32)

    def _block(self, blk: int) -> np.ndarray:
        sps, z = self.sps, self._buf
        seg = z[:blk].astype(np.float64)
        if self._size is None:
            # No symbol levels yet: the timing from the spectral line of the squared signal (Oerder-Meyr).
            m = seg.mean()
            n = np.arange(blk) + self._base
            c = np.sum((seg - m) ** 2 * np.exp(-2j * np.pi * (n % sps) / sps))
            self._tim = 0.7 * self._tim + c / (abs(c) + 1e-20)
            phase = (-np.angle(self._tim) / (2 * np.pi) * sps) % sps      # symbol centres: n = phase (mod sps)
        else:
            # Then where the symbols come closest to the four levels (the eye is most open): off the air this
            # is about a tenth of a symbol from where Oerder-Meyr puts it. _base is a multiple of sps.
            u = (seg.reshape(-1, sps) - self._dc) * (2.0 / self._size)
            a = np.abs(u)
            err = np.mean(np.minimum(np.minimum(np.abs(a - 1.0), np.abs(a - 3.0)), 1.0) ** 2, axis=0)
            k = self.EYE_SMOOTH
            self._eye = err if self._eye is None else k * self._eye + (1 - k) * err
            p = int(np.argmin(self._eye))
            e0, e1, e2 = self._eye[(p - 1) % sps], self._eye[p], self._eye[(p + 1) % sps]
            den = e0 - 2 * e1 + e2
            phase = (p + (0.5 * (e0 - e2) / den if den > 1e-12 else 0.0)) % sps
        if self._next is None:
            self._next = self._base + ((phase - self._base) % sps)
        else:
            err = (phase - self._next) % sps
            if err > sps / 2:
                err -= sps
            self._next += self.TIMING_GAIN * err
        end = self._base + blk
        ts = []
        t = self._next
        while t < end:
            ts.append(t)
            t += sps
        self._next = t
        self._buf, self._base = z[blk:], self._base + blk
        if not ts:
            return np.zeros(0, np.float32)
        ts = np.array(ts) - (self._base - blk)
        i0 = np.floor(ts).astype(int)
        fr = ts - i0
        s = z[i0] * (1 - fr) + z[np.minimum(i0 + 1, len(z) - 1)] * fr
        dc = float(np.mean(s))
        self._dc = dc if self._dc is None else 0.9 * self._dc + 0.1 * dc
        a = np.abs(s - self._dc)
        mean = float(np.mean(a))                         # (an even mix of inner and outer symbols: 2 x the unit)
        if mean > 1.0:                                   # (Hz: silence or a bare carrier says nothing)
            if self._size is None or not 0.33 < mean / self._size < 3.0:
                self._size = mean                        # a new signal: start from its size at once
                self._eye = None
            else:
                # The inner (+-1) and outer (+-3) symbols' own sizes: the data needn't have as many of each, and a
                # block may have only one kind (then it says nothing about the scale).
                inner, outer = a[a < self._size], a[a >= self._size]
                if len(inner) >= 4 and len(outer) >= 4:
                    self._size = 0.8 * self._size + 0.2 * float(np.mean(inner) + np.mean(outer)) / 2
        soft = ((s - self._dc) * (2.0 / (self._size or 1.0))).astype(np.float32)   # inner at +-1, outer at +-3
        self.offset_hz = self._dc
        e = np.abs(soft - (2 * np.floor(soft / 2) + 1))
        self.quality = float(max(0.0, 1.0 - 2.0 * np.mean(np.minimum(e, 1.0))))
        return soft


def slice_dibits(soft: np.ndarray) -> np.ndarray:
    """Soft symbols -> dibits (+3 -> 01, +1 -> 00, -1 -> 10, -3 -> 11)."""
    s = np.asarray(soft)
    return np.where(s >= 2, 1, np.where(s >= 0, 0, np.where(s >= -2, 2, 3))).astype(np.uint8)


def fsk4_audio(dibits: np.ndarray, sps: int, amplitude: float = 0.6) -> np.ndarray:
    """A clean 4-level FSK (discriminator-style) waveform of the dibits, for an external decoder."""
    lv = DIBIT_LEVEL[np.asarray(dibits, np.int64)] / 3.0 * amplitude
    return np.repeat(lv, sps).astype(np.float32)


def modulate(dibits, baud: int = 2400, rate: int = 48_000, snr_db: float = 40.0, offset_hz: float = 0.0,
             seed: int = 0, timing: float = 0.0, deviation_scale: float = 1.0) -> np.ndarray:
    """Test signal: the dibits as NXDN 4FSK (raised-cosine shaped frequency pulses), complex baseband."""
    rng = np.random.default_rng(seed)
    sps = rate // baud
    lv = DIBIT_LEVEL[np.asarray(dibits, np.int64)] * (OUTER_HZ[baud] / 3.0) * deviation_scale
    up = np.zeros(len(lv) * sps)
    start = int(round(timing * sps))
    up[start::sps] = lv[:len(up[start::sps])]
    f = np.convolve(up, rc_taps(sps) * sps, "same")
    x = np.exp(2j * np.pi * np.cumsum(f + offset_hz) / rate)
    n = np.sqrt(1 / 10 ** (snr_db / 10) / 2)
    x = x + n * (rng.standard_normal(len(x)) + 1j * rng.standard_normal(len(x)))
    return x.astype(np.complex64)
