"""Bits, with a reliability each, from the FM discriminator: one receiver per bit rate.

POCSAG is 2-level FSK. The discriminator output is a square-ish wave (+ = the upper
frequency = bit 0), plus noise, plus a DC offset when the channel is mistuned.

- Integrate and dump: each bit is the average of the signal over the whole bit
  (the matched filter for this kind of signal), not a single sample.
- Bit clock: a timing loop keeps the bit boundaries where the transitions are. It
  measures where the (lightly smoothed) signal crosses the threshold - counting a
  crossing only when the signal half a bit either side of it has opposite signs and
  real amplitude, which rejects most noise - against the expected boundaries. It
  locks onto the preamble quickly, then follows the transmitter's clock (including
  its error) gently. Through a fade it holds its timing: noise crosses the
  threshold all the time, and following it would make the bits slip.
- Levels: the mean levels of 0 bits and 1 bits are tracked separately from the
  decided bits, so a mistuned channel (DC offset) and messages with long runs of
  equal bits are sliced at the right threshold.
- Reliability: how far a bit's average is from the threshold, in units of the
  signal level, reduced when the signal within the bit is noisy (a fade, FM clicks).
  The decoder treats unreliable bits as erasures.

Work is done about 15 ms of bits at a time with NumPy, so the cost in Python is small.
"""

from __future__ import annotations

import numpy as np

AUDIO_RATE = 48_000
CHUNK_SECONDS = 0.015             # bits handled (and timing updated) per step
SMOOTH = 0.25                     # moving average over this much of a bit before finding crossings
CROSSING_LEVEL = 0.4              # the signal either side of a crossing must reach this x the level
ACQUIRE = (0.30, 0.0)             # timing loop gains (phase, rate) per transition while searching
TRACK = (0.05, 0.0002)            # ... and once the decoder has found sync
LEVEL_ACQUIRE = 1 / 8             # level tracking per bit while searching
LEVEL_TRACK = 1 / 48              # ... and when locked
MAX_RATE_ERROR = 0.01             # +-1 % bit rate
NOISE_WEIGHT = 4.0                # how much noise within a bit lowers its reliability
FADE_RELIABILITY = 0.12           # median reliability below which the signal has faded: timing held
CROSSING_RELIABILITY = 0.15       # both bits beside a crossing must be at least this reliable
FULL_RELIABILITY = 0.20           # reliability at which a bit counts as certain (alpha = 1)
ZERO_RELIABILITY = 0.03           # ... and as unknown (alpha = 0)


class BitReceiver:
    def __init__(self, baud: int):
        self.baud = baud
        self.spb0 = AUDIO_RATE / baud
        self.spb = self.spb0
        self.half = self.spb0 / 2
        self.chunk_bits = max(8, round(baud * CHUNK_SECONDS))
        self.width = max(1, round(self.spb0 * SMOOTH))     # samples in the smoothing window
        self.buf = np.zeros(0, dtype=np.float64)
        self.base = 0                       # absolute index of buf[0]
        self.t: float | None = None         # absolute position where the next bit starts
        self.hi = self.lo = 0.0             # mean levels of 0 bits (+) and 1 bits (-)
        self.dc = 0.0
        self.amp = 0.0                      # 0: levels not measured yet
        self.locked = False

    # ------------------------------------------------------------------ state
    def lock(self, on: bool) -> None:
        """The decoder found (or lost) sync: track gently, or search quickly."""
        self.locked = on

    def reset(self) -> None:
        """Samples were lost: start again (keeps nothing that assumed continuity)."""
        self.__init__(self.baud)

    @property
    def offset(self) -> float:
        """The DC offset (mistuning) in discriminator units: (0-level + 1-level) / 2."""
        return self.dc

    @property
    def level(self) -> float:
        return self.amp

    # ------------------------------------------------------------------ bits
    def feed(self, x: np.ndarray) -> tuple[list[int], list[float]]:
        """Bits (1 = the lower frequency) and their reliabilities (0..1) from the next samples."""
        x = np.asarray(x, dtype=np.float64)
        if not len(x):
            return [], []
        if self.amp == 0.0:
            self.dc = float(np.median(x))
            self.amp = min(5.0, max(0.15, float(np.mean(np.abs(x - self.dc)))))
            self.hi, self.lo = self.dc + self.amp, self.dc - self.amp
        self.buf = np.concatenate((self.buf, x))
        if self.t is None:
            self.t = float(self.base) + self.half + 2.0
        end = self.base + len(self.buf)
        cs = np.concatenate(([0.0], np.cumsum(self.buf)))
        cs2 = np.concatenate(([0.0], np.cumsum(self.buf * self.buf)))
        grid = np.arange(len(cs), dtype=np.float64)
        # The signal smoothed over `width` samples, centred: ys[i] ~ the signal around buf[i].
        w = self.width
        ys = np.zeros(len(self.buf))
        if len(self.buf) > w:
            ys[w // 2:w // 2 + len(self.buf) - w + 1] = (cs[w:] - cs[:-w]) / w
        bits: list[int] = []
        rels: list[float] = []
        margin = self.half + w + 3.0
        while True:
            n = self.chunk_bits
            if self.t + n * self.spb + margin > end:
                n = int((end - margin - self.t) // self.spb)
                if n <= 0:
                    break
            b, r = self._chunk(n, cs, cs2, grid, ys)
            bits.extend(b)
            rels.extend(r)
        keep = int(self.t - self.half - 4.0) - self.base       # samples still needed
        if keep > 0:
            self.buf = self.buf[keep:]
            self.base += keep
        return bits, rels

    def _chunk(self, n: int, cs: np.ndarray, cs2: np.ndarray, grid: np.ndarray, ys: np.ndarray
               ) -> tuple[list[int], list[float]]:
        spb, half, base = self.spb, self.half, self.base
        edges = self.t + spb * np.arange(n + 1) - base          # local positions of the bit boundaries
        S = np.interp(edges, grid, cs)
        level = np.diff(S) / spb                                # integrate and dump
        # Noise within each bit, from its middle 60 % (away from the transitions).
        mids = np.concatenate((edges[:-1] + 0.2 * spb, edges[1:] - 0.2 * spb))
        a1, a2 = np.interp(mids, grid, cs), np.interp(mids, grid, cs2)
        w = 0.6 * spb
        m1 = (a1[n:] - a1[:n]) / w
        m2 = (a2[n:] - a2[:n]) / w
        var = np.maximum(m2 - m1 * m1, 0.0)
        v = level - self.dc
        amp = self.amp
        s = v / amp
        q = var / (amp * amp)
        rel = np.abs(s) / (1.0 + NOISE_WEIGHT * q)
        # Timing: where the smoothed signal crosses the threshold, against the expected boundaries.
        first, last = int(np.ceil(edges[0])), int(edges[-1])
        kp, ki = TRACK if self.locked else ACQUIRE
        if not self.locked:                                  # the rate only drifts on noise: let it relax
            self.spb += 0.05 * (self.spb0 - self.spb)
        t_next = self.t + n * spb
        # Once locked, low reliability means a fade (hold the timing); while searching it can just as
        # well mean the timing is still half a bit off - which only following the crossings fixes.
        faded = self.locked and float(np.median(rel)) < FADE_RELIABILITY
        if last > first and not faded:
            y = ys[first:last + 1] - self.dc
            i = np.flatnonzero(np.sign(y[:-1]) != np.sign(y[1:]))
            if len(i):
                z = first + i + y[i] / (y[i] - y[i + 1])        # where it crosses, to a fraction of a sample
                around = np.interp(np.concatenate((z - half, z + half)), grid[:-1], ys) - self.dc
                before, after = around[:len(z)], around[len(z):]
                real = ((np.sign(before) != np.sign(after)) & (np.abs(before) > CROSSING_LEVEL * amp)
                        & (np.abs(after) > CROSSING_LEVEL * amp))
                # Only between two bits that were received clearly (not at the edge of a fade).
                j = np.clip(np.round((z - edges[0]) / spb).astype(np.int64), 1, n - 1) if n > 1 else None
                if j is not None and self.locked:
                    real &= (rel[j - 1] > CROSSING_RELIABILITY) & (rel[j] > CROSSING_RELIABILITY)
                z = z[real]
                nt = len(z)
                if nt:
                    nearest = edges[0] + np.round((z - edges[0]) / spb) * spb
                    tau = float(np.mean(nearest - z))           # > 0: the boundaries are late
                    t_next -= tau * (1.0 - (1.0 - kp) ** nt)
                    self.spb = min(self.spb0 * (1 + MAX_RATE_ERROR),
                                   max(self.spb0 * (1 - MAX_RATE_ERROR), self.spb - ki * tau * nt))
        # Levels: separate means of the 0s and 1s (only from bits that aren't drowned in noise).
        good = q < 0.5
        a = LEVEL_TRACK if self.locked else LEVEL_ACQUIRE
        ones = good & (v < 0)
        zeros = good & (v >= 0)
        if np.any(zeros):
            k = int(np.count_nonzero(zeros))
            self.hi += (1.0 - (1.0 - a) ** k) * (float(np.mean(level[zeros])) - self.hi)
        if np.any(ones):
            k = int(np.count_nonzero(ones))
            self.lo += (1.0 - (1.0 - a) ** k) * (float(np.mean(level[ones])) - self.lo)
        if self.hi - self.lo < 0.3:                          # collapsed (noise only): spread again
            mid_level = (self.hi + self.lo) / 2
            self.hi, self.lo = mid_level + 0.15, mid_level - 0.15
        self.dc = min(2.5, max(-2.5, (self.hi + self.lo) / 2))
        self.amp = min(5.0, max(0.15, (self.hi - self.lo) / 2))
        self.t = t_next
        return (v < 0).astype(np.int8).tolist(), rel.tolist()


def alpha(rel: float) -> float:
    """A bit's reliability as the decoder's 0..1 weight (0 = erased, 1 = certain)."""
    if rel >= FULL_RELIABILITY:
        return 1.0
    if rel <= ZERO_RELIABILITY:
        return 0.0
    return (rel - ZERO_RELIABILITY) / (FULL_RELIABILITY - ZERO_RELIABILITY)

