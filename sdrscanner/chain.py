"""Per-channel signal processing added after the channel filter.

Every processor is streaming and stateful: it takes one block of samples at the
channel rate (48 kHz, one channelizer hop) and returns a block of the same
length, so it slots into ChannelBank's frame loop. Processors live on the
channel's DSP row and so survive bank rebuilds while the channel is unchanged.
Settings are read from the ChannelConfig every frame, so changes apply at once.

    IF stage (complex baseband, before the detector)
        IfNoiseReduction          spectral gating of the channel's IQ        (#2)
    Audio stage (after the detector, before the squelch gate)
        PeakNotch x 4             manual notches: frequency, width, depth    (#4)
        SpectralProcessor         noise reduction (#1) and automatic notch (#3)
        Equalizer                 low shelf, mid peak, high shelf            (#6)
        Leveller                  slow loudness levelling                    (#6)
    Gate
        VoiceDetector             voice-activity squelch                     (#7)

The wideband impulse noise blanker (#5) works on the whole capture before
channelization; see NoiseBlanker.
"""

from __future__ import annotations

import math
from functools import lru_cache
from typing import Optional

import numpy as np
from scipy import signal

RATE = 48_000
MAX_NOTCHES = 4
EPS = 1e-12


# ----------------------------------------------------------------------------- biquads

def _peaking(f0: float, q: float, gain_db: float, rate: float = RATE) -> tuple[np.ndarray, np.ndarray]:
    """RBJ cookbook peaking EQ biquad (b, a)."""
    a_ = 10 ** (gain_db / 40)
    w0 = 2 * math.pi * f0 / rate
    alpha = math.sin(w0) / (2 * q)
    b = np.array([1 + alpha * a_, -2 * math.cos(w0), 1 - alpha * a_])
    a = np.array([1 + alpha / a_, -2 * math.cos(w0), 1 - alpha / a_])
    return b / a[0], a / a[0]


def _shelf(f0: float, gain_db: float, high: bool, rate: float = RATE) -> tuple[np.ndarray, np.ndarray]:
    """RBJ cookbook shelving biquad (slope 1)."""
    a_ = 10 ** (gain_db / 40)
    w0 = 2 * math.pi * f0 / rate
    cw, sw = math.cos(w0), math.sin(w0)
    alpha = sw / 2 * math.sqrt(2)
    s = 2 * math.sqrt(a_) * alpha
    if high:
        b = np.array([a_ * ((a_ + 1) + (a_ - 1) * cw + s), -2 * a_ * ((a_ - 1) + (a_ + 1) * cw),
                      a_ * ((a_ + 1) + (a_ - 1) * cw - s)])
        a = np.array([(a_ + 1) - (a_ - 1) * cw + s, 2 * ((a_ - 1) - (a_ + 1) * cw), (a_ + 1) - (a_ - 1) * cw - s])
    else:
        b = np.array([a_ * ((a_ + 1) - (a_ - 1) * cw + s), 2 * a_ * ((a_ - 1) - (a_ + 1) * cw),
                      a_ * ((a_ + 1) - (a_ - 1) * cw - s)])
        a = np.array([(a_ + 1) + (a_ - 1) * cw + s, -2 * ((a_ - 1) + (a_ + 1) * cw), (a_ + 1) + (a_ - 1) * cw - s])
    return b / a[0], a / a[0]


class _Biquad:
    """A biquad whose design is redone only when its parameters change."""

    def __init__(self):
        self.params: Optional[tuple] = None
        self.b = self.a = None
        self.zi = np.zeros(2)

    def set(self, params: tuple, design) -> None:
        if params != self.params:
            self.params = params
            self.b, self.a = design()

    def run(self, x: np.ndarray) -> np.ndarray:
        y, self.zi = signal.lfilter(self.b, self.a, x, zi=self.zi)
        return y


class PeakNotch(_Biquad):
    """A notch with adjustable width and depth (a peaking filter with negative gain)."""

    def configure(self, freq: float, width: float, depth_db: float) -> None:
        freq = min(max(50.0, freq), RATE / 2 - 100)
        width = min(max(5.0, width), 2000.0)
        depth_db = min(max(3.0, depth_db), 60.0)
        self.set((freq, width, depth_db), lambda: _peaking(freq, freq / width, -depth_db))


class Equalizer:
    """Low shelf (300 Hz), mid peak (1 kHz) and high shelf (2.5 kHz), each ±12 dB."""

    def __init__(self):
        self.bands = [_Biquad(), _Biquad(), _Biquad()]

    def process(self, x: np.ndarray, low: float, mid: float, high: float) -> np.ndarray:
        gains = (low, mid, high)
        designs = (lambda: _shelf(300.0, low, False), lambda: _peaking(1000.0, 0.8, mid),
                   lambda: _shelf(2500.0, high, True))
        for band, g, design in zip(self.bands, gains, designs):
            if abs(g) < 0.05:
                continue
            band.set((round(g, 2),), design)
            x = band.run(x)
        return x


class Leveller:
    """Slow loudness levelling: tracks the level while the channel is open and moves its gain
    towards a target, so quiet and loud channels come out alike. Holds still while closed."""

    TARGET = 0.12          # RMS after levelling (the voice filter's typical output is 0.02-0.3)
    MAX_GAIN_DB = 18.0
    MIN_GAIN_DB = -12.0
    RISE = 0.02            # per frame (≈16 ms): ~1 s to settle
    FALL = 0.2             # get quieter fast (no blasting)

    def __init__(self):
        self.gain = 1.0

    def process(self, x: np.ndarray, is_open: bool) -> np.ndarray:
        g0 = self.gain
        if is_open:
            rms = float(np.sqrt(np.mean(x * x))) + EPS
            want = min(10 ** (self.MAX_GAIN_DB / 20), max(10 ** (self.MIN_GAIN_DB / 20), self.TARGET / rms))
            rate = self.FALL if want < self.gain else self.RISE
            self.gain += rate * (want - self.gain)
        ramp = np.linspace(g0, self.gain, len(x), dtype=np.float64)
        return x * ramp


# ----------------------------------------------------------------------------- STFT processing

@lru_cache(maxsize=8)
def _sqrt_hann(n: int) -> np.ndarray:
    w = np.sqrt(np.hanning(n + 1)[:n])
    w.setflags(write=False)
    return w


class _Stft:
    """Streaming STFT with 50% overlap and a sqrt-Hann analysis/synthesis pair (perfect
    reconstruction). Output = input delayed by one frame; same length out as in."""

    def __init__(self, n: int, complex_input: bool = False):
        self.n, self.hop = n, n // 2
        self.complex = complex_input
        dt = np.complex128 if complex_input else np.float64
        self.inbuf = np.zeros(0, dtype=dt)
        self.tail = np.zeros(self.hop, dtype=dt)          # second half of the previous frame's output
        self.outbuf = np.zeros(n, dtype=dt)                # delay line: output = input one frame late
        self.win = _sqrt_hann(n)

    def run(self, x: np.ndarray, frame_fn) -> np.ndarray:
        n, hop, win = self.n, self.hop, self.win
        self.inbuf = np.concatenate((self.inbuf, x))
        m = (len(self.inbuf) - n) // hop + 1 if len(self.inbuf) >= n else 0
        if m > 0:
            # Every frame of this block in one batched transform each way; frame_fn (stateful,
            # frame by frame) still sees the frames in order.
            frames = np.lib.stride_tricks.sliding_window_view(self.inbuf, n)[::hop][:m] * win
            specs = np.fft.fft(frames, axis=1) if self.complex else np.fft.rfft(frames, axis=1)
            for i in range(m):
                specs[i] = frame_fn(specs[i])
            ys = (np.fft.ifft(specs, axis=1) if self.complex else np.fft.irfft(specs, n, axis=1)) * win
            produced = ys[:, :hop].copy()
            produced[0] += self.tail
            produced[1:] += ys[:-1, hop:]
            self.tail = ys[-1, hop:].copy()
            self.inbuf = self.inbuf[m * hop:]
            self.outbuf = np.concatenate((self.outbuf, produced.ravel()))
        out = self.outbuf[:len(x)]
        self.outbuf = self.outbuf[len(x):]
        return out


def _median(v: np.ndarray) -> float:
    """np.median of a 1-D array without its overhead (same value)."""
    k = len(v) // 2
    if len(v) % 2:
        return float(np.partition(v, k)[k])
    part = np.partition(v, (k - 1, k))
    return float((part[k - 1] + part[k]) / 2)


@lru_cache(maxsize=8)
def _shift_index(n: int, shift: int) -> np.ndarray:
    """Indices that give np.roll(v, shift) for a length-n vector."""
    idx = (np.arange(n) - shift) % n
    idx.setflags(write=False)
    return idx


@lru_cache(maxsize=8)
def _window_index(n: int, size: int) -> np.ndarray:
    """(n, size) indices of the circular window around each element (ndimage mode='wrap')."""
    half = size // 2
    idx = (np.arange(n)[:, None] + np.arange(-half, size - half)[None, :]) % n
    idx.setflags(write=False)
    return idx


class _NoiseTracker:
    """Minimum statistics: the noise in each bin is the minimum of its smoothed power over
    about a second (kept as sub-window minima), times a bias correction. It follows a
    changing noise floor in both directions and ignores speech, which is never steady."""

    SUB = 16                     # frames per sub-window
    SUBS = 8                     # sub-windows remembered

    def __init__(self, bins: int, bias: float = 1.8, smooth: float = 0.8):
        self.ps = None
        self.cur = np.full(bins, np.inf)
        self.count = 0
        self.mins: list[np.ndarray] = []
        self.bias, self.smooth = bias, smooth
        self.noise = np.full(bins, EPS)
        self._done_min: Optional[np.ndarray] = None   # minimum over self.mins (changes every SUB frames)

    def update(self, p: np.ndarray) -> np.ndarray:
        self.ps = p.copy() if self.ps is None else self.smooth * self.ps + (1 - self.smooth) * p
        self.cur = np.minimum(self.cur, self.ps)
        self.count += 1
        if self.count >= self.SUB:
            self.mins.append(self.cur)
            self.mins = self.mins[-self.SUBS:]
            self._done_min = np.min(self.mins, axis=0)
            self.cur = np.full_like(self.cur, np.inf)
            self.count = 0
        m = self.cur if self._done_min is None else np.minimum(self._done_min, self.cur)
        self.noise = np.where(np.isfinite(m), m, self.ps) * self.bias
        return self.noise


class SpectralProcessor:
    """Audio noise reduction (#1) and automatic notch (#3), sharing one STFT.

    Noise reduction: a decision-directed Wiener gain against a noise spectrum tracked with
    minimum statistics (it adapts continuously, so it needs no "learn noise" button). The
    gain has a floor so speech never turns robotic; `strength` 0..1 sets how far it goes.

    Automatic notch: a bin whose level is high, steady over about half a second, and
    standing well above its neighbours is a carrier or heterodyne, not speech; it is
    attenuated by up to 40 dB. Speech moves too much to qualify.
    """

    N = 512                                    # 10.7 ms frames, 93.75 Hz bins
    NOTCH_HISTORY = 48                         # frames of history (~0.25 s at 50% overlap)

    def __init__(self):
        self.stft = _Stft(self.N)
        nb = self.N // 2 + 1
        self.tracker = _NoiseTracker(nb)
        self.prev_clean = np.zeros(nb)
        self.hist = np.zeros((self.NOTCH_HISTORY, nb))
        self.hist_n = 0
        self.notch_gain = np.ones(nb)
        self._sum: Optional[np.ndarray] = None       # running sum / sum of squares of self.hist
        self._sumsq: Optional[np.ndarray] = None
        self.strength = 0.0
        self.notch = False

    def process(self, x: np.ndarray, strength: float, notch: bool) -> np.ndarray:
        self.strength, self.notch = float(strength), bool(notch)
        return self.stft.run(np.asarray(x, dtype=np.float64), self._frame)

    def _frame(self, spec: np.ndarray) -> np.ndarray:
        p = (spec.real ** 2 + spec.imag ** 2)
        gain = np.ones_like(p)
        if self.strength > 0:
            gain *= self._nr_gain(p)
        if self.notch:
            gain *= self._notch_gain(p)
        return spec * gain

    def _nr_gain(self, p: np.ndarray) -> np.ndarray:
        noise = self.tracker.update(p)
        post = p / (noise + EPS)
        prio = 0.98 * self.prev_clean / (noise + EPS) + 0.02 * np.maximum(post - 1, 0)
        g = prio / (1 + prio)
        floor = 10 ** (-(6 + 18 * self.strength) / 20)       # 6..24 dB of reduction at most
        g = np.maximum(g, floor) ** min(1.0, 0.5 + self.strength)
        self.prev_clean = (g ** 2) * p
        return g

    def _notch_gain(self, p: np.ndarray) -> np.ndarray:
        h = self.hist
        slot = self.hist_n % len(h)
        old = h[slot].copy()
        h[slot] = p
        self.hist_n += 1
        # Running sums of the history (recomputed exactly once per cycle, so rounding can't build up).
        if self.hist_n % len(h) == 0 or self._sum is None:
            self._sum, self._sumsq = h.sum(axis=0), np.square(h).sum(axis=0)
        else:
            self._sum += p - old
            self._sumsq += p * p - old * old
        if self.hist_n < len(h):
            return self.notch_gain
        nb = len(p)
        mean = self._sum / len(h)
        var = np.maximum(self._sumsq / len(h) - mean * mean, 0.0)
        mean = mean + EPS
        cv = np.sqrt(var) / mean                               # steadiness
        db = 10 * np.log10(mean)
        neigh = np.maximum(db[_shift_index(nb, 3)], db[_shift_index(nb, -3)])
        peak = db - neigh
        floor = _median(db)
        tonal = (cv < 0.35) & (peak > 8) & (db > floor + 15)
        tonal[:3] = False                                      # leave DC/sub-audio alone
        want = np.where(tonal, 0.01, 1.0)
        want = np.minimum(want, np.minimum(want[_shift_index(nb, 1)], want[_shift_index(nb, -1)]))  # leakage
        self.notch_gain += 0.3 * (want - self.notch_gain)
        return self.notch_gain


class IfNoiseReduction:
    """Spectral gating of a channel's complex baseband before the detector (#2).

    Bins that stay near the noise floor are attenuated; the signal's own bins pass.
    Works best on SSB and weak AM; on FM it lowers the hiss under weak signals.
    """

    N = 256                                    # 5.3 ms frames at 48 kHz, 187.5 Hz bins

    def __init__(self):
        self.stft = _Stft(self.N, complex_input=True)
        self.tracker = _NoiseTracker(self.N)
        self.gain = np.ones(self.N)

    def process(self, y: np.ndarray, strength: float) -> np.ndarray:
        self.strength = float(strength)
        return self.stft.run(np.asarray(y, dtype=np.complex128), self._frame).astype(np.complex64)

    def _frame(self, spec: np.ndarray) -> np.ndarray:
        p = spec.real ** 2 + spec.imag ** 2
        noise = self.tracker.update(p)
        # Judge the floor across ~1.7 kHz of neighbours: a carrier is steady, so per-bin minimum
        # statistics would call it noise and remove it (fatal for AM); a median across frequency
        # ignores anything narrow. Decide on smoothed power so noise bins don't flicker open.
        floor = np.partition(noise[_window_index(len(noise), 9)], 4, axis=1)[:, 4]   # median of 9, wrapping
        snr = self.tracker.ps / (floor + EPS)
        floor = 10 ** (-(4 + 16 * self.strength) / 20)
        want = np.clip((snr - 1.5) / 3.0, floor, 1.0)
        self.gain = np.where(want > self.gain, want, 0.6 * self.gain + 0.4 * want)   # fast open, slow close
        return spec * self.gain


# ----------------------------------------------------------------------------- voice activity

class VoiceDetector:
    """Voice-activity squelch (#7): is this speech, rather than noise, a steady tone or data?

    Speech is periodic (voiced sounds have a pitch between 60 and 400 Hz) *and* its level
    moves at syllable rate. Noise fails the first test; carriers, tones and most data fail
    the second. The decision holds for `hang` seconds so pauses between words don't chop.
    """

    WIN = 1536                    # 32 ms analysis window
    HISTORY = 30                  # frames of level history for the modulation test (~0.5 s)

    def __init__(self):
        self.buf = np.zeros(self.WIN)
        self.levels: list[float] = []
        self.hang_left = 0.0
        self.active = False
        self.score = 0.0

    def update(self, x: np.ndarray, dt: float, hang: float = 0.6) -> bool:
        x = np.asarray(x, dtype=np.float64)
        self.buf = np.concatenate((self.buf, x))[-self.WIN:]
        b = self.buf - self.buf.mean()
        energy = float(np.dot(b, b)) + EPS
        self.levels.append(10 * math.log10(energy))
        if len(self.levels) > self.HISTORY:
            self.levels.pop(0)
        # Periodicity: normalised autocorrelation peak at pitch lags (2.5-16 ms).
        spec = np.fft.rfft(b, 2 * self.WIN)
        ac = np.fft.irfft(spec.real ** 2 + spec.imag ** 2)[:self.WIN]
        lo, hi = int(RATE / 400), int(RATE / 60)
        periodic = float(ac[lo:hi].max() / (ac[0] + EPS))
        # Syllabic modulation: spread of the level over the last half second.
        spread = (max(self.levels) - min(self.levels)) if len(self.levels) >= 8 else 0.0
        self.score = periodic
        voiced = periodic > 0.45 and spread > 6.0
        if voiced:
            self.hang_left = hang
            self.active = True
        else:
            self.hang_left -= dt
            if self.hang_left <= 0:
                self.active = False
        return self.active


# ----------------------------------------------------------------------------- per-channel chain

class ChannelChain:
    """Everything above, for one channel. `active(cfg)` says whether any of it is switched on."""

    def __init__(self):
        self.if_nr: Optional[IfNoiseReduction] = None
        self.notches = [PeakNotch() for _ in range(MAX_NOTCHES)]
        self.spectral: Optional[SpectralProcessor] = None
        self.eq = Equalizer()
        self.level = Leveller()
        self.vad: Optional[VoiceDetector] = None

    @staticmethod
    def if_active(cfg) -> bool:
        return getattr(cfg, "if_nr", 0.0) > 0

    @staticmethod
    def audio_active(cfg) -> bool:
        return bool(getattr(cfg, "nr", 0.0) > 0 or getattr(cfg, "auto_notch", False)
                    or getattr(cfg, "notches", None)
                    or any(abs(getattr(cfg, k, 0.0)) >= 0.05 for k in ("eq_low_db", "eq_mid_db", "eq_high_db"))
                    or getattr(cfg, "level", False))

    def process_if(self, y: np.ndarray, cfg) -> np.ndarray:
        if self.if_nr is None:
            self.if_nr = IfNoiseReduction()
        return self.if_nr.process(y, cfg.if_nr)

    def process_audio(self, x: np.ndarray, cfg, is_open: bool) -> np.ndarray:
        y = np.asarray(x, dtype=np.float64)
        for notch, spec in zip(self.notches, (getattr(cfg, "notches", None) or [])[:MAX_NOTCHES]):
            notch.configure(*spec)
            y = notch.run(y)
        nr, an = getattr(cfg, "nr", 0.0), getattr(cfg, "auto_notch", False)
        if nr > 0 or an:
            if self.spectral is None:
                self.spectral = SpectralProcessor()
            y = self.spectral.process(y, nr, an)
        y = self.eq.process(y, getattr(cfg, "eq_low_db", 0.0), getattr(cfg, "eq_mid_db", 0.0),
                            getattr(cfg, "eq_high_db", 0.0))
        if getattr(cfg, "level", False):
            y = self.level.process(y, is_open)
        return np.clip(y, -1.0, 1.0).astype(np.float32)

    def voice(self, x: np.ndarray, dt: float, hang: float) -> bool:
        if self.vad is None:
            self.vad = VoiceDetector()
        return self.vad.update(x, dt, max(0.3, hang))


# ----------------------------------------------------------------------------- wideband noise blanker

class NoiseBlanker:
    """Impulse noise blanker on the wideband capture (#5), before the channels are separated.

    An impulse (ignition, arcing, switching noise) is a burst far above the capture's
    typical magnitude. Those samples, plus a short guard either side, are replaced by a
    linear interpolation, so every channel loses a few microseconds instead of getting a
    click. `threshold` is how many times the median magnitude counts as an impulse.
    """

    GUARD = 3

    def __init__(self):
        self.level = 0.0
        self.blanked = 0

    def process(self, x: np.ndarray, threshold: float) -> np.ndarray:
        if threshold <= 0 or len(x) == 0:
            return x
        mag = np.abs(x)
        med = float(np.median(mag[:: max(1, len(mag) // 4096)])) + 1e-9
        self.level = med if self.level == 0 else 0.9 * self.level + 0.1 * med
        hit = mag > threshold * self.level
        if not hit.any():
            return x
        k = np.ones(2 * self.GUARD + 1, dtype=bool)
        bad = np.convolve(hit, k, mode="same") > 0
        self.blanked += int(bad.sum())
        good = np.flatnonzero(~bad)
        if len(good) < 2:
            return np.zeros_like(x)
        idx = np.flatnonzero(bad)
        y = x.copy()
        y[idx] = (np.interp(idx, good, x.real[good]) + 1j * np.interp(idx, good, x.imag[good])).astype(x.dtype)
        return y
