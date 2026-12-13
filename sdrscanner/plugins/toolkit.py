"""Building blocks for decoder plugins (public, like sdrscanner.plugins.api).

Clock recovery, FSK / AFSK demodulation, NRZI and HDLC framing, CRCs, Goertzel
tone detection and bit helpers - what most digital-mode decoders need. Plugins
may use these or bring their own.
"""

from __future__ import annotations

from typing import Callable, Iterable, Optional, Sequence

import numpy as np

# Offline lookups (aircraft address / ship MMSI / call sign -> country), part of the plugin API.
from ..lookups import callsign_country, icao_country, mmsi_info

__all__ = ["callsign_country", "icao_country", "mmsi_info"]     # and everything defined below

# --------------------------------------------------------------------------- bits and CRCs


def bits_to_int(bits: Sequence[int]) -> int:
    v = 0
    for b in bits:
        v = (v << 1) | (int(b) & 1)
    return v


def int_to_bits(value: int, n: int) -> list[int]:
    return [(value >> (n - 1 - i)) & 1 for i in range(n)]


def bytes_lsb_bits(data: bytes) -> list[int]:
    """Bits of each byte least significant first (HDLC / AX.25 / AIS order on air)."""
    return [(b >> i) & 1 for b in data for i in range(8)]


def lsb_bits_to_bytes(bits: Sequence[int]) -> bytes:
    out = bytearray()
    for i in range(0, len(bits) - 7, 8):
        out.append(sum((bits[i + k] & 1) << k for k in range(8)))
    return bytes(out)


def crc16_x25(data: bytes) -> int:
    """The HDLC / AX.25 / AIS frame check sequence (CRC-16/X-25)."""
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0x8408 if crc & 1 else crc >> 1
    return crc ^ 0xFFFF


def crc_generic(bits: Sequence[int], poly: int, width: int, init: int = 0) -> int:
    """MSB-first CRC over a bit sequence (poly without the top bit)."""
    crc = init
    top = 1 << (width - 1)
    mask = (1 << width) - 1
    for b in bits:
        fb = ((crc & top) != 0) ^ (b & 1)
        crc = ((crc << 1) & mask) ^ (poly if fb else 0)
    return crc


# --------------------------------------------------------------------------- NRZI + HDLC
def nrzi_decode(bits: Iterable[int], last: int = 0) -> tuple[list[int], int]:
    """NRZI (no change = 1, change = 0). Returns (bits, last level)."""
    out = []
    for b in bits:
        out.append(1 if b == last else 0)
        last = b
    return out, last


def nrzi_encode(bits: Iterable[int], level: int = 0) -> list[int]:
    out = []
    for b in bits:
        if not b:
            level ^= 1
        out.append(level)
    return out


def hdlc_frame(payload: bytes, flags: int = 2) -> list[int]:
    """Payload + FCS, bit-stuffed and flagged, LSB first (before NRZI)."""
    fcs = crc16_x25(payload)
    data = bytes_lsb_bits(payload + bytes((fcs & 0xFF, fcs >> 8)))
    stuffed, ones = [], 0
    for b in data:
        stuffed.append(b)
        ones = ones + 1 if b else 0
        if ones == 5:
            stuffed.append(0)
            ones = 0
    flag = [0, 1, 1, 1, 1, 1, 1, 0]
    return flag * flags + stuffed + flag * flags


class HdlcDeframer:
    """Finds flag-delimited frames in a bit stream (after NRZI), removes stuffing, checks the FCS."""

    def __init__(self, on_frame: Callable[[bytes], None], min_len: int = 4, max_len: int = 1024):
        self.on_frame = on_frame
        self.min_len = min_len
        self.max_len = max_len
        self._shift = 0
        self._bits: list[int] = []
        self._ones = 0
        self._in = False
        self.bad_fcs = 0

    def push(self, bits: Iterable[int]) -> None:
        for b in bits:
            self._shift = ((self._shift << 1) | b) & 0xFF
            if self._shift == 0x7E:                   # flag (01111110; we shift MSB-first here)
                if self._in and len(self._bits) >= 7:
                    self._finish(self._bits[:-7])
                self._bits, self._ones, self._in = [], 0, True
                continue
            if not self._in:
                continue
            if b:
                self._ones += 1
                if self._ones > 6:                    # abort
                    self._in, self._bits = False, []
                    continue
                self._bits.append(1)
            else:
                if self._ones == 5:                   # stuffed zero
                    self._ones = 0
                    continue
                self._ones = 0
                self._bits.append(0)
            if len(self._bits) > (self.max_len + 2) * 8 + 8:
                self._in, self._bits = False, []

    def _finish(self, bits: list[int]) -> None:
        if len(bits) % 8 or len(bits) < (self.min_len + 2) * 8:
            return
        data = lsb_bits_to_bytes(bits)
        payload, fcs = data[:-2], data[-2] | (data[-1] << 8)
        if crc16_x25(payload) == fcs:
            self.on_frame(payload)
        else:
            self.bad_fcs += 1


# --------------------------------------------------------------------------- clock recovery
class BitClock:
    """Recovers bits from a soft symbol stream (one value per sample, sign = bit) with a DPLL that
    nudges its phase at every zero crossing (like a UART / Dire Wolf's PLL)."""

    def __init__(self, rate: float, baud: float, gain: float = 0.3):
        self.step = baud / rate
        self.phase = 0.0
        self.gain = gain
        self.prev = 0.0

    def push(self, x: np.ndarray) -> list[int]:
        out = []
        step, gain, ph, prev = self.step, self.gain, self.phase, self.prev
        for v in np.asarray(x, dtype=np.float64):
            if (v >= 0) != (prev >= 0):
                # Bits are sampled when the phase wraps (mid-bit), so transitions belong at phase 0.5.
                ph -= gain * (ph - 0.5)
            prev = v
            ph += step
            if ph >= 1.0:
                ph -= 1.0
                out.append(1 if v >= 0 else 0)
        self.phase, self.prev = ph, prev
        return out


# --------------------------------------------------------------------------- AFSK / FSK
class AfskDemod:
    """Two-tone AFSK to a soft stream (> 0 = mark): quadrature correlators over one bit, low-passed."""

    def __init__(self, rate: float, mark: float, space: float, baud: float):
        from scipy.signal import firwin
        n = max(4, int(round(rate / baud)))
        t = np.arange(n) / rate
        self.km = np.exp(-2j * np.pi * mark * t)
        self.ks = np.exp(-2j * np.pi * space * t)
        self.hist = np.zeros(n - 1)
        self.lp = firwin(31, baud * 1.2, fs=rate)
        self.lp_hist = np.zeros(len(self.lp) - 1)

    def process(self, x: np.ndarray) -> np.ndarray:
        from scipy.signal import fftconvolve
        buf = np.concatenate((self.hist, np.asarray(x, dtype=np.float64)))
        m = np.abs(fftconvolve(buf, self.km, "valid"))
        s = np.abs(fftconvolve(buf, self.ks, "valid"))
        self.hist = buf[len(buf) - len(self.hist):]
        d = m - s
        buf2 = np.concatenate((self.lp_hist, d))
        y = fftconvolve(buf2, self.lp, "valid")
        self.lp_hist = buf2[len(buf2) - len(self.lp_hist):]
        return y


def afsk_modulate(bits: Sequence[int], rate: float, mark: float, space: float, baud: float,
                  amp: float = 0.5) -> np.ndarray:
    """Continuous-phase AFSK of a bit sequence (1 = mark)."""
    spb = rate / baud
    n = int(round(len(bits) * spb))
    idx = np.minimum((np.arange(n) / spb).astype(int), len(bits) - 1)
    f = np.where(np.asarray(bits)[idx] == 1, mark, space)
    return (amp * np.sin(2 * np.pi * np.cumsum(f) / rate)).astype(np.float32)


def fsk_baseband(bits: Sequence[int], rate: float, baud: float, bt: Optional[float] = None) -> np.ndarray:
    """NRZ +-1 at `rate` (optionally Gaussian-filtered with BT, for GMSK-like test signals)."""
    spb = rate / baud
    n = int(round(len(bits) * spb))
    idx = np.minimum((np.arange(n) / spb).astype(int), len(bits) - 1)
    y = np.where(np.asarray(bits)[idx] == 1, 1.0, -1.0)
    if bt:
        sigma = np.sqrt(np.log(2)) / (2 * np.pi * bt) * spb
        k = np.arange(-int(4 * sigma), int(4 * sigma) + 1)
        g = np.exp(-k ** 2 / (2 * sigma ** 2))
        y = np.convolve(y, g / g.sum(), "same")
    return y.astype(np.float32)


# --------------------------------------------------------------------------- tones
def goertzel_power(x: np.ndarray, freq: float, rate: float) -> float:
    n = len(x)
    if n == 0:
        return 0.0
    k = np.exp(-2j * np.pi * freq / rate * np.arange(n))
    return float(np.abs(np.dot(x, k)) ** 2) / (n * n)


def tone_powers(x: np.ndarray, freqs: Sequence[float], rate: float) -> np.ndarray:
    n = len(x)
    t = np.arange(n) / rate
    m = np.exp(-2j * np.pi * np.outer(freqs, t))
    return np.abs(m @ x) ** 2 / (n * n)


# --------------------------------------------------------------------------- 6-bit text (AIS / ADS-B)
AIS_CHARS = "@ABCDEFGHIJKLMNOPQRSTUVWXYZ[\\]^_ !\"#$%&'()*+,-./0123456789:;<=>?"


def sixbit_text(bits: Sequence[int], start: int, nchars: int) -> str:
    out = []
    for i in range(nchars):
        v = bits_to_int(bits[start + 6 * i:start + 6 * i + 6])
        out.append(AIS_CHARS[v])
    return "".join(out).replace("@", " ").strip()


def signed(value: int, bits: int) -> int:
    return value - (1 << bits) if value & (1 << (bits - 1)) else value
