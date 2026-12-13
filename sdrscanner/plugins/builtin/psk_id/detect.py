"""Identify differential PSK carriers by symbol rate and constellation (TETRA, VDL Mode 2)."""

from __future__ import annotations

import numpy as np

RATE = 72_000.0
# name -> (symbol rate, phase steps per symbol, extra rotation per symbol)
SYSTEMS = {"TETRA": (18_000.0, 4, np.pi / 4), "VDL Mode 2": (10_500.0, 8, 0.0)}


def score(x: np.ndarray, rate: float, baud: float, m: int, rot: float) -> float:
    """How well x looks like M-ary differential PSK at `baud`: |mean(exp(j*M*(dphi - rot)))| at the best timing."""
    sps = rate / baud
    n = int(len(x) / sps) - 2
    if n < 50:
        return 0.0
    best = 0.0
    for off in np.linspace(0, sps, 8, endpoint=False):
        idx = (off + np.arange(n) * sps).astype(int)
        s = x[idx]
        s = s[np.abs(s) > 0.3 * np.median(np.abs(s)) + 1e-12]
        if len(s) < 50:
            continue
        d = np.angle(s[1:] * np.conj(s[:-1]))
        best = max(best, float(np.abs(np.mean(np.exp(1j * m * (d - rot))))))
    return best


def identify(x: np.ndarray, rate: float = RATE) -> list[tuple[str, float]]:
    """[(system, score)] for the systems that fit, best first."""
    out = []
    t = score(x, rate, *SYSTEMS["TETRA"])
    v8 = score(x, rate, *SYSTEMS["VDL Mode 2"])
    v4 = score(x, rate, 10_500.0, 4, 0.0)
    if t > 0.5:
        out.append(("TETRA", t))
    if v8 > 0.5 and v4 < 0.35:
        out.append(("VDL Mode 2", v8))
    return sorted(out, key=lambda r: -r[1])


def test_signal(system: str, seconds: float = 0.3, seed: int = 0, offset_hz: float = 300.0) -> np.ndarray:
    """A DPSK burst of the system, raised-cosine shaped, at 72 kHz."""
    from scipy.signal import resample_poly
    baud, m, rot = SYSTEMS[system]
    rng = np.random.default_rng(seed)
    nsym = int(seconds * baud)
    steps = rng.integers(0, m, nsym) * (2 * np.pi / m) + rot
    sym = np.exp(1j * np.cumsum(steps))
    sps = 8
    up = np.zeros(nsym * sps, complex)
    up[::sps] = sym
    t = np.arange(-4 * sps, 4 * sps + 1) / sps
    h = np.sinc(t) * np.cos(np.pi * 0.35 * t) / (1 - (0.7 * t) ** 2 + 1e-9)
    y = np.convolve(up, h, "same")
    hi = baud * sps
    from fractions import Fraction
    f = Fraction(int(RATE), int(hi)).limit_denominator(200)
    y = resample_poly(y, f.numerator, f.denominator)
    tt = np.arange(len(y)) / RATE
    y = y * np.exp(2j * np.pi * offset_hz * tt) + 0.02 * (rng.normal(size=len(y)) + 1j * rng.normal(size=len(y)))
    return y.astype(np.complex64)
