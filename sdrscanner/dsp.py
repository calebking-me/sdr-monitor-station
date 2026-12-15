"""Signal processing: channelizer, FM/AM demodulation, squelch, CTCSS detection.

Channelization uses a fast-convolution (overlap-save) filter bank. One large
FFT of the wideband IQ is shared by every channel; each channel then selects
the FFT bins around its frequency, applies its low-pass filter in the
frequency domain and runs a small inverse FFT. Selecting only `nc` of `n` bins
decimates the channel straight down to the audio rate (48 kHz).

All channels are processed together as rows of matrices (`ChannelBank`): one
batched IFFT, one batched discriminator, one batched voice filter, and so on.
The per-frame cost is therefore almost independent of the number of channels,
which matters for presets such as the 40 CB channels.
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass, field
from functools import lru_cache
from fractions import Fraction
from typing import Any, Optional, Sequence

import numpy as np
import scipy.fft as sfft
from scipy import signal

from . import dcs
from .chain import ChannelChain
from .config import (  # noqa: F401  (CTCSS_TONES re-exported)
    CTCSS_TONES, MAX_FINE_TUNE, MODE_AM, MODE_FM, MODE_LSB, MODE_USB, SSB_LOW_HZ, SSB_MODES,
)

AUDIO_RATE = 48_000
# Threads for the wideband FFTs (batched over a chunk's frames): a couple of cores help, more don't.
FFT_WORKERS = max(1, min(4, (os.cpu_count() or 1)))
HEADROOM = 0.5         # full deviation / 100% AM -> -6 dBFS audio, leaves room for mixing


def _largest_prime_factor(n: int) -> int:
    p, largest = 2, 1
    while p * p <= n:
        while n % p == 0:
            largest, n = p, n // p
        p += 1
    return max(largest, n) if n > 1 else largest


def choose_fft_sizes(fs: float, out_rate: int = AUDIO_RATE) -> tuple[int, int]:
    """Pick (n, nc): input FFT size and per-channel IFFT size.

    The channel output rate is fs * nc / n, which should equal `out_rate`.
    nc must be a multiple of 4*q (q = denominator of fs/out_rate) so that the
    75% hop is an integer number of samples at both rates.
    """
    if not (math.isfinite(fs) and 60_000 <= fs <= 100e6):
        raise ValueError(f"unsupported sample rate {fs!r}")
    ratio = Fraction(int(round(fs)), out_rate).limit_denominator(64)
    p, q = ratio.numerator, ratio.denominator
    step = 4 * q
    best = None
    nc = step * max(1, math.ceil(768 / step))
    while nc <= 2048 or best is None:
        n = nc * p // q
        score = (_largest_prime_factor(n) > 7, _largest_prime_factor(n), abs(nc - 1024))
        if best is None or score < best[0]:
            best = (score, n, nc)
        nc += step
        if nc > 8192:
            break
    return best[1], best[2]


class Channelizer:
    """Overlap-save fast-convolution front end (75% hop)."""

    def __init__(self, fs: float, center: float):
        self.fs = float(fs)
        self.center = float(center)
        self.n, self.nc = choose_fft_sizes(fs)
        self.hop_c = 3 * self.nc // 4
        self.overlap_c = self.nc - self.hop_c
        self.hop = self.hop_c * self.n // self.nc
        self.rate = self.fs * self.nc / self.n
        self.frame_seconds = self.hop / self.fs
        self._buf = np.zeros(self.n - self.hop, dtype=np.complex64)
        self._frame_index = 0

    def max_offset(self) -> float:
        """Largest |offset| at which a channel's bins do not wrap around."""
        return self.fs / 2 - self.rate / 2

    def accepts(self, freq_hz: float) -> bool:
        return abs(freq_hz - self.center) <= self.max_offset()

    def frames(self, x: np.ndarray):
        """Yield (frame_index, X) for every complete frame available.

        All of a chunk's frames are transformed in one batched FFT, spread over a few cores
        (the FFT library runs its own threads, outside Python's lock).
        """
        buf = np.concatenate((self._buf, x.astype(np.complex64, copy=False)))
        m = (len(buf) - self.n) // self.hop + 1 if len(buf) >= self.n else 0
        if m:
            windows = np.lib.stride_tricks.sliding_window_view(buf, self.n)[::self.hop][:m]
            spectra = sfft.fft(windows, axis=1, workers=FFT_WORKERS if m > 1 else 1)
            for k in range(m):
                yield self._frame_index, spectra[k]
                self._frame_index += 1
        self._buf = buf[m * self.hop:].copy()


def channel_cutoff(bandwidth: float, mode: str = MODE_FM) -> float:
    """One-sided channel filter cutoff for a channel of the given width.

    For SSB this is half the passband: the low-pass is then shifted onto one sideband
    (see ssb_shift).
    """
    if mode in SSB_MODES:
        return bandwidth / 2
    if mode == MODE_AM:
        return max(1_500.0, bandwidth / 2)
    if bandwidth <= 12_500:
        return 0.44 * bandwidth                       # 12.5 kHz -> 5.5 kHz
    return 5_500.0 + (bandwidth - 12_500.0) * 0.24    # 25 kHz -> 8.5 kHz


def ssb_shift(bandwidth: float, mode: str) -> float:
    """Centre of an SSB channel's passband relative to its (suppressed) carrier, Hz (0 = not SSB)."""
    if mode == MODE_USB:
        return SSB_LOW_HZ + bandwidth / 2
    if mode == MODE_LSB:
        return -(SSB_LOW_HZ + bandwidth / 2)
    return 0.0


def nominal_deviation(bandwidth: float) -> float:
    return 2_500.0 if bandwidth < 18_000 else 5_000.0


class Squelch:
    """Carrier-level squelch with hysteresis, optional tone gate and hang time."""

    def __init__(self):
        self.carrier = False
        self.open = False
        self._hang_left = 0.0

    def update(self, rssi_db: float, level_db: float, hysteresis_db: float,
               hang_time: float, tone_ok: bool, dt: float) -> bool:
        threshold = level_db - hysteresis_db if self.carrier else level_db
        self.carrier = rssi_db >= threshold
        if self.carrier and tone_ok:
            self.open = True
            self._hang_left = hang_time
        elif self.open:
            self._hang_left -= dt
            if self._hang_left <= 0:
                self.open = False
        return self.open


def _frozen(a: np.ndarray) -> np.ndarray:
    a.setflags(write=False)
    return a


# Filter designs depend only on the channel rate and are shared by every bank: scanning
# rebuilds the bank at every retune, so designing them once keeps a retune cheap.
@lru_cache(maxsize=64)
def _channel_filter(ntaps: int, cutoff: float, rate: float, nc: int, n: int, shift: float = 0.0,
                    spurs: tuple = ()) -> np.ndarray:
    """Channel filter in the frequency domain; `shift` moves the passband (SSB sidebands).

    `spurs`: ((offset Hz, width Hz), ...) relative to the channel's frequency, notched out by
    subtracting a narrow band-pass from the taps, so the filter stays a proper FIR of the
    same length (zeroing FFT bins would break the overlap-save convolution).
    """
    taps = signal.firwin(ntaps, cutoff, fs=rate, window=("kaiser", 7.0))
    k = np.arange(ntaps) - (ntaps - 1) / 2
    if shift:
        taps = taps * np.exp(2j * np.pi * shift * k / rate)
    for off, width in spurs:
        bp = signal.firwin(ntaps, max(width / 2, 2 * rate / ntaps), fs=rate, window=("kaiser", 7.0))
        bp = bp * np.exp(2j * np.pi * off * k / rate)
        gain = np.sum(taps * np.exp(-2j * np.pi * off * k / rate))       # the filter's own gain there
        taps = taps - bp * gain
    return _frozen((sfft.fft(taps, nc) * (nc / n)).astype(np.complex64))


@lru_cache(maxsize=8)
def _iir_designs(rate: float) -> tuple[np.ndarray, np.ndarray]:
    """(voice band-pass, sub-audio low-pass) second-order sections."""
    voice = signal.butter(4, [300.0, 3000.0], btype="bandpass", fs=rate, output="sos")
    sub = signal.butter(4, 270.0, fs=rate, output="sos")
    return voice, sub           # not frozen: scipy's sosfilt wants writable coefficients (never modified)


@lru_cache(maxsize=16)
def _deemphasis(tau_us: float, rate: float) -> tuple[np.ndarray, np.ndarray]:
    alpha = 1.0 - math.exp(-1.0 / (rate * tau_us * 1e-6))
    b, a = np.array([alpha]), np.array([1.0, alpha - 1.0])
    _, h = signal.freqz(b, a, worN=[1000.0], fs=rate)   # 0 dB at 1 kHz
    return b / abs(h[0]), a


@lru_cache(maxsize=32)
def _ctcss_basis(ct_n: int, ct_rate: float) -> tuple[np.ndarray, np.ndarray, float, float]:
    """(window, tone basis (n, tones), amplitude norm, power norm) for the CTCSS detector."""
    win = np.hanning(ct_n)
    t = np.arange(ct_n) / ct_rate
    basis = (np.exp(-2j * np.pi * np.outer(CTCSS_TONES, t)) * win).T
    return _frozen(win), _frozen(np.ascontiguousarray(basis)), float((win.sum() / 2) ** 2), \
        float((win ** 2).sum() / 2)


@lru_cache(maxsize=32)
def _dcs_bounds(n: int, samples_per_bit: float, phases: int) -> np.ndarray:
    """Bit boundaries (phases, bits + 1) for slicing the last n sub-audio samples at each clock phase."""
    sp = samples_per_bit
    nbits = int((n - sp) // sp)
    return _frozen(np.array([[int(round(ph * sp / phases + k * sp)) for k in range(nbits + 1)]
                             for ph in range(phases)], dtype=np.int64))


@dataclass
class _Row:
    """Per-channel scalar state; survives bank rebuilds while the channel's key is unchanged."""
    cfg: Any
    key: tuple
    squelch: Squelch = field(default_factory=Squelch)
    noise_db: float = -100.0
    noise_init: bool = False
    gain: float = 0.0
    tone: Optional[float] = None
    candidate: Optional[float] = None
    streak: int = 0
    filled: int = 0                      # samples in the sub-audio ring buffer
    dcs_class: Optional[int] = None      # confirmed DCS class (see dcs.py)
    dcs_candidate: Optional[int] = None
    dcs_streak: int = 0
    dcs_miss: int = 0
    # Fast check of the channel's own CTCSS tone / DCS code on a short window (see _fast_eval).
    fast_ok: bool = False
    fast_streak: int = 0
    fast_miss: int = 0
    fast_wrong: bool = False             # a different tone/code is clearly there
    wrong_streak: int = 0
    fine: float = 0.0                    # fine tune the row is tuned with (follows cfg.fine_tune_hz)
    chain: Optional[ChannelChain] = None  # NR, notches, EQ, VAD... (created when first switched on)


@dataclass
class BankFrame:
    audio: np.ndarray        # (C, hop) float32, squelch-gated, before volume/pan
    rssi: np.ndarray         # (C,) dBFS
    noise: np.ndarray        # (C,) dBFS noise-floor estimate
    open: list[bool]
    carrier: list[bool]
    tones: list[Optional[float]]
    dcs: list[Optional[str]] = field(default_factory=list)    # detected DCS code, e.g. "023N"
    raw: Optional[np.ndarray] = None       # (C, hop) audio before the squelch gate
    # Tone-squelched channel with a carrier whose tone/code is not accepted yet.
    pending: list[bool] = field(default_factory=list)
    # 1 = the channel's tone/code is present, -1 = a different one was decoded, 0 = unknown / none set.
    tone_state: list[int] = field(default_factory=list)
    # (C, hop) FM discriminator output (1.0 = the channel's nominal deviation), before de-emphasis and
    # audio filtering: what data decoders (plugins) work on. Meaningless for AM / SSB rows.
    disc: Optional[np.ndarray] = None
    # (C, hop) audio before the squelch gate *after* the channel's processing (NR, notches, EQ...):
    # what the listener hears. `raw` stays unprocessed for decoders.
    pre: Optional[np.ndarray] = None


class ChannelBank:
    """Receives every channel of one Channelizer as rows of shared matrices."""

    CT_WINDOW_S = 0.5
    CT_OPEN_RATIO = 0.35
    CT_CLOSE_RATIO = 0.2
    CT_CONFIRM = 3           # consecutive agreeing estimates (~0.25 s) before reporting a tone
    CT_EVERY = 4             # evaluate tones every 4th frame (~16 Hz)
    DCS_WINDOW_S = 0.75      # ~100 bits = 4 code words at 134.4 bit/s
    DCS_PHASES = 6           # bit-clock phases tried per evaluation
    DCS_EVERY = 8            # evaluate DCS every 8th frame (~8 Hz)
    DCS_MIN_HITS = 23        # a clean stream matches on every 23-bit window
    DCS_DOMINANCE = 0.8
    # Fast path: a channel with tone squelch only needs to know whether *its* tone or code is
    # there. That is checked on a shorter window (0.25-0.3 s for CTCSS; from 0.35 s up to the
    # full window for DCS) and more often, so a tone-squelched channel opens in about 0.3 s
    # instead of 0.5-0.9 s. The full detectors keep running and can veto it.
    CT_FAST_MIN_S = 0.25
    CT_FAST_MAX_S = 0.3
    CT_FAST_STEP_S = 0.05    # window lengths are multiples of this (their bases are cached)
    CT_FAST_EVERY = 2
    DCS_FAST_MIN_S = 0.35
    DCS_FAST_EVERY = 4
    DCS_FAST_MIN_HITS = 12   # about half a code word of windows matching the wanted code
    FAST_CONFIRM = 2         # agreeing fast checks in a row before the squelch may open
    SSB_HANG_S = 0.6         # SSB AGC: hold the level this long after a peak...
    SSB_DECAY_DB_S = 12.0    # ...then let it fall this fast
    SSB_LEVEL_MIN = 3e-5     # most gain (-90 dBFS), so the noise between words isn't blown up

    def __init__(self, chz: Channelizer, cfgs: Sequence[Any], previous: Optional["ChannelBank"] = None,
                 spurs: Sequence = ()):
        self.chz = chz
        n, nc, hop = chz.n, chz.nc, chz.hop_c
        rate = chz.rate
        self.rejected: list[Any] = [c for c in cfgs if not chz.accepts(c.frequency)]
        cfgs = [c for c in cfgs if chz.accepts(c.frequency)]
        C = len(cfgs)
        self.rows: list[_Row] = []
        prev_map = {}
        if previous is not None and previous.chz is chz:
            prev_map = {r.key: i for i, r in enumerate(previous.rows)}

        self.modes = [c.mode for c in cfgs]
        self.am_idx = np.array([i for i, c in enumerate(cfgs) if c.mode == MODE_AM], dtype=np.int64)
        self.ssb_idx = np.array([i for i, c in enumerate(cfgs) if c.mode in SSB_MODES], dtype=np.int64)
        self.fm_mask = np.array([c.mode == MODE_FM for c in cfgs], dtype=bool)

        self._bins = np.fft.fftfreq(nc, 1.0 / nc).astype(np.int64)
        self.idx = np.empty((C, nc), dtype=np.int64)
        self.k0_hop = np.empty(C, dtype=np.int64)
        self.nco_step = np.empty(C)
        self.nco_rot = np.empty((C, hop), dtype=np.complex64)
        self._tune(list(range(C)), [self._fine(c) for c in cfgs], cfgs)
        self.ramp01 = np.linspace(0.0, 1.0, hop, dtype=np.float32)

        ntaps = min(nc - hop - 1, 255) | 1
        H = np.empty((C, nc), dtype=np.complex64)
        for i, c in enumerate(cfgs):
            lo, hi = c.passband()
            here = tuple((round(f - (c.frequency + self._fine(c)), 1), float(w)) for f, w in spurs
                         if lo - w / 2 <= f <= hi + w / 2)
            H[i] = _channel_filter(ntaps, channel_cutoff(c.bandwidth, c.mode), rate, nc, n,
                                   ssb_shift(c.bandwidth, c.mode), here)
        self.H = H
        self.scale = np.array([rate / (2 * np.pi * nominal_deviation(c.bandwidth)) for c in cfgs],
                              dtype=np.float32)

        # De-emphasis: one-pole low-pass per distinct time constant (FM rows only).
        groups: dict[float, list[int]] = {}
        for i, c in enumerate(cfgs):
            if c.mode == MODE_FM and c.deemphasis_us > 0:
                groups.setdefault(float(c.deemphasis_us), []).append(i)
        self.deemph = []
        for tau, rows in groups.items():
            b, a = _deemphasis(tau, rate)
            self.deemph.append((b, a, np.array(rows, dtype=np.int64)))
        self.de_zi = np.zeros((C, 1))

        self.voice_sos, self.ct_sos = _iir_designs(rate)
        self.voice_zi = np.zeros((self.voice_sos.shape[0], C, 2))

        self.ct_dec = max(1, int(round(rate / 3000.0)))
        ct_rate = rate / self.ct_dec
        self.ct_zi = np.zeros((self.ct_sos.shape[0], C, 2))
        self.ct_n = int(self.CT_WINDOW_S * ct_rate)
        self.dcs_n = int(self.DCS_WINDOW_S * ct_rate)
        # One ring buffer of the low-passed, decimated discriminator output feeds both
        # the CTCSS (last 0.5 s) and DCS (last 0.75 s) detectors.
        self.ring_n = max(self.ct_n, self.dcs_n)
        self.ring = np.zeros((C, self.ring_n))
        self.ring_pos = previous.ring_pos if prev_map else 0
        sp = ct_rate / dcs.BIT_RATE                       # ~22.3 samples per bit
        self.ct_rate, self.dcs_sp = ct_rate, sp
        self.dcs_bounds = _dcs_bounds(self.dcs_n, sp, self.DCS_PHASES)
        self.ct_fast_step = max(1, int(round(self.CT_FAST_STEP_S * ct_rate)))
        self.ct_fast_min = int(round(self.CT_FAST_MIN_S / self.CT_FAST_STEP_S)) * self.ct_fast_step
        self.ct_fast_max = int(round(self.CT_FAST_MAX_S / self.CT_FAST_STEP_S)) * self.ct_fast_step
        self.dcs_fast_min = int(self.DCS_FAST_MIN_S * ct_rate)
        self.dcs_weights = (1 << np.arange(dcs.WORD_BITS)).astype(np.int64)
        self.dcs_patterns, self.dcs_pattern_class = dcs.lookup_arrays()
        self.ct_win, self.ct_basis, self.ct_norm_amp, self.ct_norm_pow = _ctcss_basis(self.ct_n, ct_rate)
        self.ct_phase = previous.ct_phase if prev_map else 0
        self.ct_counter = previous.ct_counter if prev_map else 0

        self.nco_phase = np.zeros(C)
        self.prev = np.ones(C, dtype=np.complex64)
        self.am_carrier = np.zeros(C)
        self.ssb_level = np.zeros(C)          # SSB AGC: tracked peak level and hang frames left
        self.ssb_hang = np.zeros(C)
        self.ssb_hang_frames = max(1, int(round(self.SSB_HANG_S / chz.frame_seconds)))
        self.ssb_decay = 10 ** (-self.SSB_DECAY_DB_S * chz.frame_seconds / 20)

        for i, c in enumerate(cfgs):
            key = c.dsp_key()
            j = prev_map.get(key)
            if j is None:
                self.rows.append(_Row(cfg=c, key=key, fine=self._fine(c)))
                continue
            old = previous.rows[j]
            old.cfg = c
            self.rows.append(old)
            self.nco_phase[i] = previous.nco_phase[j]
            self.prev[i] = previous.prev[j]
            self.am_carrier[i] = previous.am_carrier[j]
            self.ssb_level[i] = previous.ssb_level[j]
            self.ssb_hang[i] = previous.ssb_hang[j]
            old.fine = self._fine(c)                       # tuned with the current fine tune above
            self.de_zi[i] = previous.de_zi[j]
            self.voice_zi[:, i] = previous.voice_zi[:, j]
            self.ct_zi[:, i] = previous.ct_zi[:, j]
            self.ring[i] = previous.ring[j]

    def __len__(self) -> int:
        return len(self.rows)

    @staticmethod
    def _fine(c) -> float:
        return float(min(MAX_FINE_TUNE, max(-MAX_FINE_TUNE, getattr(c, "fine_tune_hz", 0.0) or 0.0)))

    def _tune(self, rows: list[int], fines: list[float], cfgs) -> None:
        """Point rows at their frequency (+ fine tune): FFT bins, block phase step and fine NCO."""
        if not rows:
            return
        chz = self.chz
        n, hop = chz.n, chz.hop_c
        lim = chz.max_offset()
        off = np.array([c.frequency + f - chz.center for c, f in zip(cfgs, fines)], dtype=np.float64)
        off = np.clip(off, -lim, lim)
        k0 = np.round(off * n / chz.fs).astype(np.int64)
        residual = off - k0 * chz.fs / n
        r = np.asarray(rows, dtype=np.int64)
        self.idx[r] = (k0[:, None] + self._bins[None, :]) % n
        self.k0_hop[r] = (k0 * chz.hop) % n
        self.nco_step[r] = -residual / chz.rate
        ramp = np.arange(hop, dtype=np.float64)
        self.nco_rot[r] = np.exp(2j * np.pi * self.nco_step[r][:, None] * ramp[None, :]).astype(np.complex64)

    def _follow_fine_tune(self) -> None:
        """Apply fine-tune changes made while running, without a rebuild (no gap, same recording)."""
        moved = [i for i, r in enumerate(self.rows) if self._fine(r.cfg) != r.fine]
        if moved:
            fines = [self._fine(self.rows[i].cfg) for i in moved]
            self._tune(moved, fines, [self.rows[i].cfg for i in moved])
            for i, f in zip(moved, fines):
                self.rows[i].fine = f

    def ids(self) -> list[str]:
        return [r.cfg.id for r in self.rows]

    # ------------------------------------------------------------------ processing
    def process(self, X: np.ndarray, frame_index: int) -> BankFrame:
        chz = self.chz
        C, hop, n = len(self.rows), chz.hop_c, chz.n
        if C == 0:
            e = np.zeros((0, hop), dtype=np.float32)
            return BankFrame(e, np.zeros(0), np.zeros(0), [], [], [], [])

        self._follow_fine_tune()
        # Extract every channel: gather bins, filter, batched inverse FFT.
        y = sfft.ifft(X[self.idx] * self.H, axis=1)[:, chz.overlap_c:]
        ph = ((self.k0_hop * (frame_index % n)) % n) / n
        rot = np.exp(2j * np.pi * (self.nco_phase - ph)).astype(np.complex64)
        y = (y * self.nco_rot) * rot[:, None]
        self.nco_phase = (self.nco_phase + self.nco_step * hop) % 1.0

        power = np.mean(y.real ** 2 + y.imag ** 2, axis=1)
        rssi = 10.0 * np.log10(power + 1e-20)
        bank_rows = self.rows
        for i, r in enumerate(bank_rows):           # pre-detector noise reduction (after the level)
            if ChannelChain.if_active(r.cfg):
                if r.chain is None:
                    r.chain = ChannelChain()
                y[i] = r.chain.process_if(y[i], r.cfg)

        # FM discriminator for all rows (AM rows are overwritten below).
        prev = np.concatenate((self.prev[:, None], y[:, :-1]), axis=1)
        self.prev = y[:, -1].copy()
        d = (np.angle(y * np.conj(prev)) * self.scale[:, None]).astype(np.float64)

        s = d.copy()
        for b, a, rows in self.deemph:
            s[rows], self.de_zi[rows] = signal.lfilter(b, a, d[rows], axis=1, zi=self.de_zi[rows])
        if len(self.am_idx):
            s[self.am_idx] = self._am_detect(y[self.am_idx])
        if len(self.ssb_idx):
            s[self.ssb_idx] = self._ssb_detect(y[self.ssb_idx])

        audio, self.voice_zi = signal.sosfilt(self.voice_sos, s, axis=1, zi=self.voice_zi)
        audio = (audio * HEADROOM).astype(np.float32)
        raw = audio.copy()                     # before the squelch gate, unprocessed (decoders)
        dt = chz.frame_seconds
        voice: dict[int, bool] = {}
        for i, r in enumerate(bank_rows):
            cfg = r.cfg
            if cfg.vad:
                if r.chain is None:
                    r.chain = ChannelChain()
                voice[i] = r.chain.voice(raw[i], dt, cfg.hang_time)
            if ChannelChain.audio_active(cfg):
                if r.chain is None:
                    r.chain = ChannelChain()
                audio[i] = r.chain.process_audio(audio[i], cfg, r.squelch.open)
        pre = audio.copy()                     # before the squelch gate, processed (pre-buffering)

        self._subaudio(d)

        # Noise floor: fast down, slow up.
        rssi_l = rssi.tolist()
        opened, carrier, tones, codes, targets = [], [], [], [], np.empty(C, dtype=np.float32)
        pending, tone_states = [], []
        gains = np.empty(C, dtype=np.float32)
        noise = np.empty(C)
        for i, r in enumerate(self.rows):
            v = rssi_l[i]
            if not r.noise_init:
                r.noise_db, r.noise_init = v, True
            else:
                r.noise_db += (0.25 if v < r.noise_db else 0.002) * (v - r.noise_db)
            noise[i] = r.noise_db
            cfg = r.cfg
            is_fm = self.fm_mask[i]
            tone = r.tone if is_fm else None
            code = r.dcs_class if is_fm else None
            tone_ok, state, squelched = True, 0, False
            if is_fm and cfg.dcs_code:
                squelched = True
                if code is not None:
                    state = 1 if code in dcs.accept_classes(cfg.dcs_code, cfg.dcs_polarity) else -1
            elif is_fm and cfg.ctcss_hz:
                squelched = True
                if tone is not None:
                    state = 1 if abs(tone - cfg.ctcss_hz) < 0.6 else -1
            if squelched:
                # The full detector decides when it has a result; until then the fast check may.
                if state == 0 and r.fast_ok:
                    state = 1
                elif state == 0 and r.fast_wrong:
                    state = -1
                tone_ok = state == 1
            if i in voice:
                tone_ok = tone_ok and voice[i]      # voice squelch: speech, not just a carrier
            is_open = r.squelch.update(v, cfg.squelch_db, cfg.hysteresis_db, cfg.hang_time, tone_ok, dt)
            pending.append(squelched and r.squelch.carrier and not is_open)
            tone_states.append(state)
            gains[i] = r.gain
            targets[i] = 1.0 if is_open else 0.0
            r.gain = float(targets[i])
            opened.append(is_open)
            carrier.append(r.squelch.carrier)
            tones.append(tone if code is None else None)
            codes.append(dcs.class_name(code) if code is not None else None)

        g = gains[:, None] + (targets - gains)[:, None] * self.ramp01[None, :]
        audio *= g
        return BankFrame(audio, rssi, noise, opened, carrier, tones, codes, raw, pending, tone_states, d, pre)

    def _am_detect(self, y: np.ndarray) -> np.ndarray:
        """Envelope detector with carrier-tracking AGC: output = modulation index."""
        env = np.abs(y)                       # float32
        m = env.mean(axis=1, dtype=np.float64)
        old = self.am_carrier[self.am_idx]
        reset = (old <= 0) | (m > 2.0 * old) | (m < 0.5 * old)
        new = np.where(reset, m, old + 0.25 * (m - old))
        start = np.where(reset, m, old)
        car = (start[:, None] + (new - start)[:, None] * self.ramp01[None, :]).astype(np.float32)
        self.am_carrier[self.am_idx] = new
        return env / np.maximum(car, np.float32(1e-9)) - np.float32(1.0)

    def _ssb_detect(self, y: np.ndarray) -> np.ndarray:
        """SSB: the sideband filter already removed the other side, so audio = real part.

        AGC on the peak level: louder peaks take effect at once (no overshoot), then the level
        is held for SSB_HANG_S and released at SSB_DECAY_DB_S, so speech pauses don't pump.
        """
        idx = self.ssb_idx
        peak = np.abs(y).max(axis=1).astype(np.float64)
        lvl, hang = self.ssb_level[idx], self.ssb_hang[idx]
        louder = peak > lvl
        released = np.where(hang > 0, lvl, np.maximum(lvl * self.ssb_decay, peak))
        new = np.maximum(np.where(louder, peak, released), self.SSB_LEVEL_MIN)
        g_old = 1.0 / np.maximum(lvl, self.SSB_LEVEL_MIN)
        g_new = 1.0 / new
        g0 = np.where(louder, g_new, g_old)                 # attack at once, release gradually
        g = (g0[:, None] + (g_new - g0)[:, None] * self.ramp01[None, :]).astype(np.float32)
        self.ssb_level[idx] = new
        self.ssb_hang[idx] = np.where(louder, self.ssb_hang_frames, hang - 1)
        return y.real * g

    def _subaudio(self, d: np.ndarray) -> None:
        """Feed the sub-audio ring buffer and run the CTCSS / DCS detectors when due."""
        if not self.fm_mask.any():
            return
        lp, self.ct_zi = signal.sosfilt(self.ct_sos, d, axis=1, zi=self.ct_zi)
        dec = lp[:, self.ct_phase::self.ct_dec]
        self.ct_phase = (self.ct_phase - d.shape[1]) % self.ct_dec
        k = dec.shape[1]
        if k:
            if k > self.ring_n:
                dec, k = dec[:, -self.ring_n:], self.ring_n
            idx = (self.ring_pos + np.arange(k)) % self.ring_n
            self.ring[:, idx] = dec
            self.ring_pos = (self.ring_pos + k) % self.ring_n
        for r in self.rows:
            r.filled = min(self.ring_n, r.filled + k)
        self.ct_counter += 1
        if self.ct_counter % self.CT_EVERY == 0:
            self._ctcss_eval()
        if self.ct_counter % self.DCS_EVERY == 2:
            self._dcs_eval()
        if self.ct_counter % self.CT_FAST_EVERY == 1:
            self._fast_eval()

    def _recent(self, rows: list[int], n: int) -> np.ndarray:
        """The last n ring-buffer samples of `rows`, oldest first."""
        idx = (self.ring_pos - n + np.arange(n)) % self.ring_n
        return self.ring[np.ix_(rows, idx)]

    def _ctcss_eval(self) -> None:
        ready = [i for i, r in enumerate(self.rows) if r.filled >= self.ct_n and self.fm_mask[i]]
        if not ready:
            return
        x = self._recent(ready, self.ct_n)
        x = x - x.mean(axis=1, keepdims=True)
        powers = np.abs(x @ self.ct_basis) ** 2 / self.ct_norm_amp          # (R, tones)
        total = np.square(x * self.ct_win).sum(axis=1) / self.ct_norm_pow   # (R,)
        best = np.argmax(powers, axis=1)
        for j, i in enumerate(ready):
            ratio = float(powers[j, best[j]] / total[j]) if total[j] > 1e-12 else 0.0
            self._tone_state(self.rows[i], CTCSS_TONES[int(best[j])], ratio)

    def _dcs_eval(self) -> None:
        """Slice the sub-audio stream into bits and look up every 23-bit window."""
        ready, idle = [], []
        for i, r in enumerate(self.rows):
            if not self.fm_mask[i]:
                continue
            if r.filled >= self.dcs_n and r.squelch.carrier:
                ready.append(i)
            elif r.dcs_class is not None or r.dcs_candidate is not None:
                idle.append(i)
        for i in idle:
            self._dcs_state(self.rows[i], None)
        if not ready:
            return
        cls = self._dcs_classes(ready, self.dcs_n, self.dcs_bounds)
        best_phase = np.argmax((cls >= 0).sum(axis=2), axis=1)
        for j, i in enumerate(ready):
            c = cls[j, best_phase[j]]
            c = c[c >= 0]
            found = None
            if len(c) >= self.DCS_MIN_HITS:
                counts = np.bincount(c)
                top = int(np.argmax(counts))
                if counts[top] >= self.DCS_MIN_HITS and counts[top] >= self.DCS_DOMINANCE * len(c):
                    found = top
            self._dcs_state(self.rows[i], found)

    def _dcs_classes(self, rows: list[int], n: int, bounds: np.ndarray) -> np.ndarray:
        """DCS class of every 23-bit window of the last n samples: (rows, phases, windows), -1 = none."""
        x = self._recent(rows, n)
        lo, hi = np.percentile(x, [10, 90], axis=1)
        x = x - ((lo + hi) / 2)[:, None]                 # slice at the middle of the two FSK levels
        cs = np.concatenate((np.zeros((len(rows), 1)), np.cumsum(x, axis=1)), axis=1)
        sums = cs[:, bounds[:, 1:]] - cs[:, bounds[:, :-1]]                        # (R, phases, bits)
        bits = (sums > 0).astype(np.int64)
        windows = np.lib.stride_tricks.sliding_window_view(bits, dcs.WORD_BITS, axis=2)
        ints = windows @ self.dcs_weights                                         # (R, phases, windows)
        pos = np.minimum(np.searchsorted(self.dcs_patterns, ints), len(self.dcs_patterns) - 1)
        hit = self.dcs_patterns[pos] == ints
        return np.where(hit, self.dcs_pattern_class[pos], -1)

    def _fast_eval(self) -> None:
        """Quick yes/no for each tone-squelched channel with a carrier: is its own tone/code there?"""
        ct_groups: dict[int, list[int]] = {}
        dcs_groups: dict[int, list[int]] = {}
        dcs_due = self.ct_counter % self.DCS_FAST_EVERY == 3
        for i, r in enumerate(self.rows):
            cfg = r.cfg
            if not self.fm_mask[i] or not r.squelch.carrier or not (cfg.dcs_code or cfg.ctcss_hz):
                if r.fast_ok or r.fast_streak or r.fast_wrong or r.wrong_streak:
                    r.fast_ok, r.fast_streak, r.fast_miss = False, 0, 0
                    r.fast_wrong, r.wrong_streak = False, 0
                continue
            if cfg.dcs_code:
                if dcs_due and r.filled >= self.dcs_fast_min:
                    n = min(r.filled, self.dcs_n)
                    dcs_groups.setdefault(n - n % 64, []).append(i)
            elif r.filled >= self.ct_fast_min:
                n = min(r.filled, self.ct_fast_max)
                ct_groups.setdefault(n - n % self.ct_fast_step, []).append(i)
        for n, rows in ct_groups.items():
            win, basis, norm_amp, norm_pow = _ctcss_basis(n, self.ct_rate)
            x = self._recent(rows, n)
            x = x - x.mean(axis=1, keepdims=True)
            powers = np.abs(x @ basis) ** 2 / norm_amp
            total = np.square(x * win).sum(axis=1) / norm_pow
            best = np.argmax(powers, axis=1)
            for j, i in enumerate(rows):
                want = _tone_index(self.rows[i].cfg.ctcss_hz)
                t = total[j] if total[j] > 1e-12 else np.inf
                ratio = float(powers[j, want] / t)
                other = best[j] != want and float(powers[j, best[j]] / t) >= self.CT_OPEN_RATIO
                self._fast_state(self.rows[i], best[j] == want and ratio >= self.CT_OPEN_RATIO,
                                 best[j] != want or ratio < self.CT_CLOSE_RATIO, other)
        for n, rows in dcs_groups.items():
            cls = self._dcs_classes(rows, n, _dcs_bounds(n, self.dcs_sp, self.DCS_PHASES))
            for j, i in enumerate(rows):
                cfg = self.rows[i].cfg
                accept = np.fromiter(dcs.accept_classes(cfg.dcs_code, cfg.dcs_polarity), dtype=np.int64)
                found = cls[j] >= 0
                wanted = np.isin(cls[j], accept)
                per_phase = wanted.sum(axis=1)
                ph = int(np.argmax(per_phase))
                hits, every = int(per_phase[ph]), int(found[ph].sum())
                ok = hits >= self.DCS_FAST_MIN_HITS and hits >= self.DCS_DOMINANCE * every
                # Another code clearly there: one class dominates the windows of some clock phase.
                others = (found & ~wanted).sum(axis=1)
                po = int(np.argmax(others))
                other = False
                if others[po] >= self.DCS_FAST_MIN_HITS:
                    counts = np.bincount(cls[j, po][found[po] & ~wanted[po]])
                    other = int(counts.max()) >= self.DCS_DOMINANCE * int(found[po].sum())
                self._fast_state(self.rows[i], ok, hits < self.DCS_FAST_MIN_HITS // 2, other)

    def _fast_state(self, r: _Row, ok: bool, bad: bool, other: bool = False) -> None:
        r.wrong_streak = r.wrong_streak + 1 if other else 0
        r.fast_wrong = r.wrong_streak >= self.FAST_CONFIRM
        if ok:
            r.fast_streak += 1
            r.fast_miss = 0
            if r.fast_streak >= self.FAST_CONFIRM:
                r.fast_ok = True
            return
        r.fast_streak = 0
        if r.fast_ok and bad:
            r.fast_miss += 1
            if r.fast_miss >= self.FAST_CONFIRM:          # lost for two checks in a row
                r.fast_ok, r.fast_miss = False, 0

    @staticmethod
    def _dcs_state(r: _Row, found: Optional[int]) -> None:
        if found is None:
            r.dcs_candidate, r.dcs_streak = None, 0
            r.dcs_miss += 1
            if r.dcs_miss >= 2:
                r.dcs_class = None
            return
        r.dcs_miss = 0
        if found == r.dcs_candidate:
            r.dcs_streak += 1
        else:
            r.dcs_candidate, r.dcs_streak = found, 1
        if found == r.dcs_class or r.dcs_streak >= 2:
            r.dcs_class = found

    def _tone_state(self, r: _Row, best: float, ratio: float) -> None:
        if ratio >= self.CT_OPEN_RATIO and best == r.candidate:
            r.streak += 1
        else:
            r.candidate = best if ratio >= self.CT_OPEN_RATIO else None
            r.streak = 1 if r.candidate else 0
        if r.tone is not None and r.tone == best:
            if ratio < self.CT_CLOSE_RATIO:
                r.tone = None
        elif r.streak >= self.CT_CONFIRM:
            r.tone = best
        elif r.tone is not None and (ratio < self.CT_CLOSE_RATIO or best != r.tone):
            r.tone = None


@lru_cache(maxsize=64)
def _tone_index(hz: float) -> int:
    return int(np.argmin(np.abs(np.asarray(CTCSS_TONES) - hz)))


@dataclass
class ChannelFrame:
    audio: np.ndarray        # mono float32, squelch-gated, before volume/pan
    rssi_db: float
    noise_db: float
    open: bool
    carrier: bool
    tone: Optional[float]


class ChannelProcessor:
    """Single-channel convenience wrapper around ChannelBank (tests, self-test)."""

    def __init__(self, chz: Channelizer, cfg):
        self.cfg = cfg
        self.bank = ChannelBank(chz, [cfg])

    @property
    def valid(self) -> bool:
        return len(self.bank) == 1

    def process(self, X: np.ndarray, frame_index: int, chz: Optional[Channelizer] = None) -> ChannelFrame:
        f = self.bank.process(X, frame_index)
        return ChannelFrame(f.audio[0], float(f.rssi[0]), float(f.noise[0]), f.open[0], f.carrier[0], f.tones[0])


@lru_cache(maxsize=8)
def _spectrum_window(nfft: int) -> tuple[np.ndarray, float]:
    win = np.blackman(nfft).astype(np.float32)
    win.setflags(write=False)
    return win, float(win.sum() ** 2)


def spectrum_db(x: np.ndarray, nfft: int = 2048, max_avg: int = 16) -> np.ndarray:
    """Averaged, windowed power spectrum in dBFS, fft-shifted."""
    count = min(max_avg, len(x) // nfft)
    if count == 0:
        x = np.pad(x, (0, nfft - len(x)))
        count = 1
    step = len(x) // count
    segs = np.stack([x[i * step:i * step + nfft] for i in range(count)])
    win, norm = _spectrum_window(nfft)
    X = sfft.fft(segs * win, axis=1)
    p = np.mean(X.real ** 2 + X.imag ** 2, axis=0) / norm
    return sfft.fftshift(10 * np.log10(p + 1e-20)).astype(np.float32)


def u8_to_complex(buf: np.ndarray) -> np.ndarray:
    """Convert interleaved unsigned 8-bit IQ (RTL-SDR native) to complex64."""
    if len(buf) % 2:
        buf = buf[:-1]
    f = buf.astype(np.float32)
    f -= 127.4
    f *= 1.0 / 128.0
    return f.view(np.complex64)


def complex_to_u8(x: np.ndarray) -> np.ndarray:
    f = np.empty(len(x) * 2, dtype=np.float32)
    f[0::2] = x.real
    f[1::2] = x.imag
    return np.clip(np.round(f * 128.0 + 127.4), 0, 255).astype(np.uint8)


class IqTap:
    """IQ around one frequency for plugins that want raw samples (plugin API 3, INPUT_IQ).

    Mixes `freq` down to 0 Hz, low-pass filters and decimates by an integer factor so the
    output rate is the nearest at or above `want_rate`. State carries over between chunks,
    so the output is continuous. want_rate <= 0 (or >= the capture rate) passes the whole
    capture through untouched.

    Only the samples that are kept are computed (a polyphase decimator): mixing then
    filtering with h[k] equals filtering with h[k]·e^(-j·w·k) and mixing the output, so the
    mixer runs at the output rate and the filter only where an output sample is due.
    That is the same result as filtering every input sample and keeping one in `decim`,
    for a fraction of the work (1/50 at 2.4 MS/s -> 48 kHz).
    """

    def __init__(self, fs: float, center: float, freq: float, want_rate: float):
        self.fs, self.center = float(fs), float(center)
        self.whole = want_rate <= 0 or want_rate >= fs
        self.decim = 1 if self.whole else max(1, int(fs // want_rate))
        self.rate = self.fs / self.decim
        self.freq = self.center if self.whole else float(freq)
        self.offset = self.freq - self.center
        self.phase = 0.0
        self.skip = 0                                  # input samples before the next kept one
        if not self.whole:
            ntaps = min(511, 8 * self.decim + 1) | 1
            self.h = signal.firwin(ntaps, 0.42 * self.rate, fs=self.fs).astype(np.float32)
            self.step = -2 * np.pi * self.offset / self.fs        # mixer phase step per input sample
            k = np.arange(ntaps)
            # Reversed so that a window of the input (oldest first) dotted with it is the filter output.
            self.hc = (self.h * np.exp(-1j * self.step * k)).astype(np.complex64)[::-1].copy()
            self.hist = np.zeros(ntaps - 1, dtype=np.complex64)   # the previous chunk's last samples

    def process(self, x: np.ndarray) -> np.ndarray:
        if self.whole:
            return x
        n = len(x)
        x = np.asarray(x, dtype=np.complex64)
        buf = np.concatenate((self.hist, x))
        ntaps = len(self.hc)
        if n:
            self.hist = buf[-(ntaps - 1):] if ntaps > 1 else buf[:0]
        idx = np.arange(self.skip, n, self.decim)                 # kept samples (chunk positions)
        if len(idx):
            # Window ending at input sample i: buf[i : i + ntaps] (buf starts ntaps - 1 samples early).
            win = np.lib.stride_tricks.as_strided(buf[idx[0]:], shape=(len(idx), ntaps),
                                                  strides=(buf.strides[0] * self.decim, buf.strides[0]),
                                                  writeable=False)
            y = win.dot(self.hc)                                   # (faster than @ on a strided view)
            ph = self.phase + self.step * idx
            out = (y * np.exp(1j * ph)).astype(np.complex64)
        else:
            out = np.zeros(0, dtype=np.complex64)
        self.phase = float((self.phase + self.step * n) % (2 * np.pi))
        self.skip = (self.skip - n) % self.decim
        return out
