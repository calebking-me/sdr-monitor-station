"""Receiver calibration: frequency error, DC offset, IQ imbalance and spurs (#8, #9).

* IqCorrector removes the DC offset (the spike at the centre of every RTL-SDR
  spectrum) and corrects gain/phase imbalance between I and Q (the mirror images
  of strong signals), from running statistics of the capture itself.
* measure_peak finds a reference carrier's exact frequency in IQ around it, to
  work out the dongle's frequency error in ppm.
* find_spurs picks out the receiver's own spurs (birdies) from an averaged
  spectrum taken with no real signals around, for the spur blacklist.
"""

from __future__ import annotations

import math
from typing import Optional

import numpy as np

MAX_SPURS = 64


class IqCorrector:
    """DC removal and IQ-imbalance correction with slowly updated statistics."""

    ALPHA = 0.05                  # per chunk (~55 ms): settles in about a second

    def __init__(self):
        self.dc = 0j
        self.ii = self.qq = self.iq = 0.0
        self.ready = False

    def process(self, x: np.ndarray, dc: bool, iq: bool) -> np.ndarray:
        if not (dc or iq) or len(x) == 0:
            return x
        a = self.ALPHA if self.ready else 1.0
        m = complex(np.mean(x))
        self.dc += a * (m - self.dc)
        y = x - np.complex64(self.dc) if dc else x
        if iq:
            i, q = y.real.astype(np.float64), y.imag.astype(np.float64)
            self.ii += a * (float(np.mean(i * i)) - self.ii)
            self.qq += a * (float(np.mean(q * q)) - self.qq)
            self.iq += a * (float(np.mean(i * q)) - self.iq)
            if self.ii > 0 and self.qq > 0:
                g = math.sqrt(self.qq / self.ii)                       # Q gain relative to I
                s = max(-0.5, min(0.5, self.iq / math.sqrt(self.ii * self.qq)))   # sin(phase error)
                c = math.sqrt(1 - s * s)
                qc = (q / g - i * s) / c
                y = (i + 1j * qc).astype(np.complex64)
        self.ready = True
        return y


def image_rejection_db(x: np.ndarray, rate: float, tone_hz: float) -> float:
    """How far below a tone its mirror image is (dB): tests and the calibration dialog."""
    X = np.abs(np.fft.fft(x * np.hanning(len(x))))
    f = np.fft.fftfreq(len(x), 1 / rate)
    tone = X[np.argmin(np.abs(f - tone_hz))]
    image = X[np.argmin(np.abs(f + tone_hz))]
    return 20 * math.log10(tone / max(image, 1e-12))


def measure_peak(iq: np.ndarray, rate: float, search_hz: float) -> Optional[tuple[float, float]]:
    """(frequency offset Hz, peak above the median dB) of the strongest carrier within ±search_hz
    of 0 Hz in `iq` (complex, centred on the reference frequency), or None if there is none."""
    n = len(iq)
    if n < 1024:
        return None
    w = np.hanning(n)
    # No mean removal: once the receiver is calibrated the carrier sits at exactly 0 Hz here.
    # (The dongle's own DC spike is at the capture's centre, not at the reference.)
    X = np.abs(np.fft.fft(iq * w)) ** 2
    f = np.fft.fftfreq(n, 1 / rate)
    band = np.abs(f) <= search_hz
    if not band.any():
        return None
    idx = np.flatnonzero(band)
    k = idx[np.argmax(X[idx])]
    floor = float(np.median(X)) + 1e-30
    snr_db = 10 * math.log10(X[k] / floor)
    if snr_db < 15:
        return None
    # Parabolic interpolation on the log spectrum for sub-bin accuracy.
    a, b, c = (math.log(max(X[(k + d) % n], 1e-30)) for d in (-1, 0, 1))
    den = a - 2 * b + c
    delta = 0.5 * (a - c) / den if den != 0 else 0.0
    return float(f[k] + delta * rate / n), snr_db


def ppm_error(offset_hz: float, reference_hz: float) -> float:
    """The receiver's frequency error in ppm, from where a carrier at reference_hz appeared."""
    return offset_hz / reference_hz * 1e6


def find_spurs(spectrum_db: np.ndarray, freqs_hz: np.ndarray, threshold_db: float = 10.0,
               width_hz: float = 2_000.0) -> list[list[float]]:
    """Narrow peaks standing `threshold_db` above the local floor: the receiver's own spurs.

    Use an averaged spectrum taken with no real signals present (antenna disconnected,
    or a quiet band). Returns [[frequency Hz, width Hz], ...], strongest first.
    """
    s = np.asarray(spectrum_db, dtype=np.float64)
    f = np.asarray(freqs_hz, dtype=np.float64)
    if len(s) < 16:
        return []
    from scipy import ndimage
    floor = ndimage.median_filter(s, size=max(15, len(s) // 64), mode="nearest")
    excess = s - floor
    peaks = [i for i in range(1, len(s) - 1)
             if excess[i] >= threshold_db and s[i] >= s[i - 1] and s[i] >= s[i + 1]]
    bin_hz = abs(f[1] - f[0])
    peaks.sort(key=lambda i: -excess[i])
    out: list[list[float]] = []
    for i in peaks:
        fr = float(f[i])
        if all(abs(fr - o[0]) > max(width_hz, 3 * bin_hz) for o in out):
            out.append([round(fr), float(max(width_hz, 2 * bin_hz))])
        if len(out) >= MAX_SPURS:
            break
    return out


def clean_spurs(value, warn=None) -> list[list[float]]:
    """Validated spur list: up to MAX_SPURS [frequency Hz, width Hz]."""
    out: list[list[float]] = []
    if not isinstance(value, (list, tuple)):
        return out
    for item in value[:MAX_SPURS]:
        try:
            fr, w = (float(v) for v in item)
            if not (math.isfinite(fr) and math.isfinite(w)) or not 100e3 <= fr <= 6e9:
                raise ValueError
        except (TypeError, ValueError):
            if warn:
                warn(f"invalid spur {item!r} skipped")
            continue
        out.append([round(fr), min(max(w, 50.0), 50_000.0)])
    return out
