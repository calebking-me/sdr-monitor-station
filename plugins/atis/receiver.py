"""Non-coherent AFSK (1300/2100 Hz, 1200 baud) demodulator for ATIS/DSC-VHF.

Takes FM-discriminator samples at 48 kHz and returns one soft bit per symbol
period, with a reliability 0..1. A non-coherent FSK detector correlates each
window with the mark and space tones and compares their magnitudes; the symbol
clock is recovered by picking the sampling phase with the strongest decisions.
"""

from __future__ import annotations

import numpy as np

from .signal import BAUD, MARK_HZ, SPACE_HZ

EPS = 1e-9


def _tone_magnitude(x: np.ndarray, freq: float, rate: float, win: int) -> np.ndarray:
    """Sliding-window magnitude of the correlation of x with a tone at `freq` (length == len(x))."""
    n = np.arange(len(x))
    osc = np.exp(-2j * np.pi * freq * n / rate)
    prod = x * osc
    kernel = np.ones(win)
    # 'same' keeps alignment with x; the magnitude is what matters, not the phase.
    i = np.convolve(prod.real, kernel, mode="same")
    q = np.convolve(prod.imag, kernel, mode="same")
    return np.hypot(i, q)


def soft_signal(x: np.ndarray, rate: int = 48_000, baud: float = BAUD,
                mark: float = MARK_HZ, space: float = SPACE_HZ) -> np.ndarray:
    """Per-sample soft decision in [-1, 1]: >0 favours a 1 (mark), <0 a 0 (space)."""
    x = np.asarray(x, dtype=np.float64)
    if len(x) < 4:
        return np.zeros(0)
    win = max(4, int(round(rate / baud)))
    m = _tone_magnitude(x, mark, rate, win)
    s = _tone_magnitude(x, space, rate, win)
    return (m - s) / (m + s + EPS)


def demodulate(x: np.ndarray, rate: int = 48_000, baud: float = BAUD) -> tuple[np.ndarray, np.ndarray]:
    """(bits, reliabilities): one entry per symbol period, clock recovered over the whole burst.

    The sampling phase is the offset whose mid-symbol decisions are most confident
    (largest mean |soft|), which locks cleanly on a short burst with a stable clock.
    """
    soft = soft_signal(x, rate, baud)
    spb = rate / baud
    nbits = int(len(soft) / spb)
    if nbits < 2:
        return np.zeros(0, dtype=np.int8), np.zeros(0)
    centres = (np.arange(nbits) * spb)
    best_phase, best_conf = 0.0, -1.0
    for frac in np.linspace(0.0, 1.0, 16, endpoint=False):
        idx = np.clip((centres + frac * spb).astype(int), 0, len(soft) - 1)
        conf = float(np.mean(np.abs(soft[idx])))
        if conf > best_conf:
            best_conf, best_phase = conf, frac
    idx = np.clip((centres + best_phase * spb).astype(int), 0, len(soft) - 1)
    samp = soft[idx]
    bits = (samp > 0).astype(np.int8)
    rels = np.clip(np.abs(samp), 0.0, 1.0)
    return bits, rels
