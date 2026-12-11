"""ACARS MSK modem: 2400 bit/s, tones 1200 and 2400 Hz, carried as AM audio.

Each bit lasts one 2400 Hz cycle, so a 2400 Hz bit advances the audio phase by
2*pi and a 1200 Hz bit by pi. A 2400 Hz tone means "this bit is the same as the
previous one", 1200 Hz means "it changed". Measured against a 2400 Hz reference,
the audio's phase at the end of each bit therefore only ever takes two values,
pi apart, and which one it is gives the bit itself. Deciding each bit from that
phase (rather than from the tone and then accumulating changes) means a noise
hit spoils one bit, not every bit after it.

The receiver: analytic signal -> mix with the 2400 Hz reference -> short window
around each bit boundary -> symbol timing chosen per segment of bits ->
reference phase tracked from the squared samples (which removes the data) ->
sign of the real part = the bit.
"""

from __future__ import annotations

import numpy as np
from scipy import signal as sps

from .code import PREKEY_BITS

BAUD = 2400.0
REF_HZ = 2400.0
SEGMENT_BITS = 32           # symbol timing is re-chosen this often (follows clock offsets)
PHASE_SMOOTH_BITS = 33      # bits averaged for the reference phase
EPS = 1e-12


def msk_audio(bits, rate: int = 48_000, amplitude: float = 0.3, clock: float = 1.0,
              prekey: int = PREKEY_BITS, lead_s: float = 0.02, tail_s: float = 0.02) -> np.ndarray:
    """The demodulated-AM audio of an ACARS burst: pre-key of ones, then `bits` (test signals).

    `clock` scales the bit rate and both tones together, like a transmitter whose crystal is off.
    """
    data = [1] * prekey + [int(b) & 1 for b in bits]
    tones, prev = [], 1
    for b in data:
        tones.append(2400.0 if b == prev else 1200.0)
        prev = b
    spb = rate / (BAUD * clock)
    n = int(round(len(tones) * spb))
    idx = np.minimum((np.arange(n) / spb).astype(np.int64), len(tones) - 1)
    f = np.asarray(tones)[idx] * clock
    x = amplitude * np.sin(2 * np.pi * np.cumsum(f) / rate)
    lead = np.zeros(int(lead_s * rate))
    tail = np.zeros(int(tail_s * rate))
    return np.concatenate((lead, x, tail)).astype(np.float32)


def _boundaries(q: np.ndarray, spb: int) -> np.ndarray:
    """Sample positions of bit boundaries: per segment, the grid offset where |m| is largest."""
    pos: list[int] = []
    last = None
    start = 0
    seg_len = SEGMENT_BITS * spb
    while start + 2 * spb <= len(q):
        end = min(len(q), start + seg_len)
        k = (end - start) // spb
        mat = q[start:start + k * spb].reshape(k, spb)
        p = start + int(np.argmax(mat.sum(axis=0)))
        if last is not None:                 # keep the grid continuous across segments
            while p < last + spb // 2:
                p += spb
            while p > last + spb + spb // 2:
                p -= spb
        pts = list(range(p, end, spb))
        if not pts:
            break
        pos += pts
        last = pts[-1]
        start = end
    return np.asarray(pos, dtype=np.int64)


def demodulate(x, rate: int = 48_000) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(bits, reliabilities 0..1, sample position of each bit's decision) for a stretch of audio."""
    x = np.asarray(x, dtype=np.float64)
    spb = int(round(rate / BAUD))
    if len(x) < 8 * spb:
        z = np.zeros(0)
        return z.astype(np.int8), z, z.astype(np.int64)
    a = sps.hilbert(x - np.mean(x))
    n = np.arange(len(a))
    c = a * np.exp(-2j * np.pi * REF_HZ * n / rate)
    w = np.hanning(spb + 1)
    m = np.convolve(c, w / w.sum(), mode="same")
    pos = _boundaries(np.abs(m), spb)
    pos = pos[(pos >= 0) & (pos < len(m))]
    if len(pos) < 2:
        z = np.zeros(0)
        return z.astype(np.int8), z, z.astype(np.int64)
    mk = m[pos]
    k = np.ones(PHASE_SMOOTH_BITS)
    sq = np.convolve(mk * mk, k, mode="same")             # data removed by squaring
    theta = 0.5 * np.unwrap(np.angle(sq))
    v = np.real(mk * np.exp(-1j * theta))
    scale = np.median(np.abs(mk)) + EPS
    return (v > 0).astype(np.int8), np.clip(np.abs(v) / scale, 0.0, 1.0), pos
