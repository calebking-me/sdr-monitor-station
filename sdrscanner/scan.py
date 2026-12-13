"""Scanning between sets of channels: when to move the receiver to the next set.

The receiver covers one scan set at a time (see planner.plan_scan). The
controller below decides, after every block of samples, whether to stay or to
move on. Times are counted in received samples ("stream seconds"), so a slow
computer or a retune does not change what was actually heard.

States
    listen  nothing heard yet on this set; move on after `listen_time` (the scan
            speed). A carrier on a CTCSS/DCS channel extends this until its tone
            has been decoded, so tone-squelched channels are not skipped.
    active  a channel of this set is open; stay.
    dwell   the last transmission ended; stay `dwell_time` for a reply, then move on.

`max_dwell` (if > 0) moves on from a set that has been busy that long, so one
busy channel cannot stop the scan for ever. `hold` stops scanning on the
current set without changing the state shown.

Per-set weighting (#16): `every[i]` > 1 visits set i only on every Nth pass of the
scan (automatic moves only; stepping by hand reaches every set), and `dwells[i]`
replaces the dwell time on that set when its channels ask for their own.
"""

from __future__ import annotations

from typing import Optional

from .config import ScanConfig

LISTEN, ACTIVE, DWELL = "listen", "active", "dwell"

# Longest a tone decode can take from the start of a carrier. The fast check of the channel's
# own tone (dsp.ChannelBank._fast_eval) usually decides in 0.3 s (CTCSS) / 0.45 s (DCS); these
# leave room for the full detectors on weak signals. A wrong tone ends the wait at once.
TONE_WAIT_CTCSS = 0.8
TONE_WAIT_DCS = 1.1


class ScanController:
    def __init__(self, cfg: ScanConfig, n_sets: int, index: int = 0):
        self.cfg = cfg                 # shared with the GUI: speed / dwell changes apply at once
        self.n = max(1, n_sets)
        self.hold = False
        self.skip: set[int] = set()    # sets the receiver could not tune to
        self.visits = 0
        self.passes = 0                # times the scan has wrapped round from the last set to the first
        self.every: list[int] = [1] * self.n
        self.dwells: list[Optional[float]] = [None] * self.n
        self.index = index % self.n
        self.enter(index)

    def set_weights(self, every: list[int], dwells: list[Optional[float]]) -> None:
        self.every = (list(every) + [1] * self.n)[:self.n]
        self.dwells = (list(dwells) + [None] * self.n)[:self.n]

    def enter(self, index: int) -> None:
        """Start listening on set `index` (called after every retune)."""
        index %= self.n
        if index < self.index and self.visits:
            self.passes += 1
        self.index = index
        self.state = LISTEN
        self.t = 0.0                   # seconds received on this set
        self.busy = 0.0                # seconds since this visit's first transmission
        self.quiet = 0.0               # seconds since a channel was last open
        self._pending_since: Optional[float] = None
        self.visits += 1

    def next_index(self, step: int = 1, weighted: bool = False) -> int:
        """The set `step` places on (negative = backwards), not counting skipped sets.

        `weighted`: an automatic move; sets checked only every Nth pass are passed over on the
        other passes (but never all of them, which would stop the scan).
        """
        if weighted and step == 1 and any(e > 1 for e in self.every):
            passes = self.passes
            i = self.index
            for _ in range(self.n):
                i = (i + 1) % self.n
                if i == 0:
                    passes += 1
                if i not in self.skip and passes % max(1, self.every[i]) == 0:
                    return i
        direction = 1 if step >= 0 else -1
        i, left = self.index, abs(step) or 1
        for _ in range(self.n * (abs(step) or 1)):
            i = (i + direction) % self.n
            if i not in self.skip:
                left -= 1
                if left == 0:
                    return i
        return (self.index + step) % self.n       # everything skipped: plain step

    def update(self, dt: float, any_open: bool, tone_wait: float = 0.0) -> bool:
        """Account for `dt` more seconds on this set. Returns True when it is time to move on.

        `any_open`: a channel of the set was open during these samples.
        `tone_wait`: > 0 while a tone-squelched channel has a carrier whose tone is not
        decoded yet; how long such a decode can take from the start of the carrier.
        """
        self.t += dt
        if any_open:
            if self.state == LISTEN:
                self.busy = 0.0
            self.state = ACTIVE
            self.quiet = 0.0
        else:
            if self.state == ACTIVE:
                self.state = DWELL
            self.quiet += dt
        if self.state != LISTEN:
            self.busy += dt
        if tone_wait > 0:
            if self._pending_since is None:
                self._pending_since = self.t - dt
        else:
            self._pending_since = None
        if self.hold or self.n <= 1:
            return False
        cfg = self.cfg
        # A carrier whose tone may still be decoded keeps the scanner here (listen and dwell).
        deciding = self._pending_since is not None and self.t < self._pending_since + tone_wait
        if self.state == LISTEN:
            return self.t >= cfg.listen_time and not deciding
        if cfg.max_dwell > 0 and self.busy >= cfg.max_dwell:
            return True
        dwell = self.dwells[self.index] if self.dwells[self.index] is not None else cfg.dwell_time
        return self.state == DWELL and self.quiet >= dwell and not deciding

    def describe(self) -> str:
        if self.hold:
            return "hold"
        return {LISTEN: "scanning", ACTIVE: "active", DWELL: "dwell"}[self.state]
