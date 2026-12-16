"""Several receivers at once (#11): extra dongles / servers, channels shared out by frequency.

Each extra receiver runs its own Engine (reader + DSP threads) on the same
channel list, the same event bus and the same plugins. `assign` gives each
extra receiver the band holding the most channels it can cover; whatever is
left stays on the main receiver, which scans it if scanning is on.
"""

from __future__ import annotations

import dataclasses
from typing import Optional

from .config import AppConfig, RadioConfig, ScanConfig
from .planner import USABLE_FRACTION


def assign(channels: list, spans_hz: list[float]) -> list[set]:
    """Channel ids for each extra receiver (span = its usable bandwidth); the rest is the main one's."""
    left = sorted(channels, key=lambda c: c.frequency)
    out = []
    for span in spans_hz:
        best, best_n = (0, 0), 0
        j = 0
        for i in range(len(left)):
            if j < i:
                j = i
            while j + 1 < len(left) and left[j + 1].frequency + left[j + 1].bandwidth / 2 - \
                    (left[i].frequency - left[i].bandwidth / 2) <= span:
                j += 1
            if j - i + 1 > best_n:
                best, best_n = (i, j), j - i + 1
        if best_n == 0 or span <= 0:
            out.append(set())
            continue
        i, j = best
        out.append({c.id for c in left[i:j + 1]})
        left = left[:i] + left[j + 1:]
    return out


class ReceiverPool:
    """The main engine plus the extra receivers' engines (GUI / headless thread)."""

    def __init__(self, main, config: AppConfig, plugins=None, prefs=None):
        self.main = main
        self.config = config
        self.plugins = plugins
        self.prefs = prefs
        self.extra: list = []                 # Engine per config.receivers entry
        self._sigs: list[tuple] = []

    @property
    def engines(self) -> list:
        """The main engine and one per configured extra receiver (those turned off never run)."""
        return [self.main] + self.extra

    def engine_for(self, number: int):
        """Receiver `number` (1 = main) if it exists and is turned on, else None."""
        if number <= 1:
            return self.main
        i = number - 2
        if i < len(self.extra) and i < len(self.config.receivers) and self.config.receivers[i].enabled:
            return self.extra[i]
        return None

    def engine_covering(self, freq: float, prefer=None):
        """The running receiver whose tuning covers `freq` (`prefer` first), else None. A receiver that
        retunes for trunked calls is never chosen (its tuning changes with every call)."""
        for e in [prefer, self.main] + list(self.extra):
            if e is None or not e.running or getattr(e, "follow_tune", False):
                continue
            if e.sample_rate > 0 and abs(freq - e.center) <= e.sample_rate * USABLE_FRACTION / 2:
                return e
        return None

    def _sub_config(self, radio: RadioConfig) -> AppConfig:
        return dataclasses.replace(self.config, radio=radio, scan=ScanConfig(enabled=False), receiver_filter=set())

    @staticmethod
    def _signature(r: RadioConfig) -> tuple:
        """What needs a new engine when it changes (turning a receiver on or off doesn't)."""
        d = dataclasses.asdict(r)
        d.pop("enabled", None)
        return tuple(sorted(d.items()))

    def sync(self, config: Optional[AppConfig] = None) -> None:
        """Match the engines to config.receivers and share the channels out (after any change)."""
        from .engine import Engine
        if config is not None:
            self.config = config
        cfg = self.config
        sigs = [self._signature(r) for r in cfg.receivers]
        running = self.main.running
        if sigs != self._sigs:
            for e in self.extra:
                e.stop()
            self.extra = []
            for n, r in enumerate(cfg.receivers):
                e = Engine(self._sub_config(r), bus=self.main.bus, name=f"Receiver {n + 2}")
                e.plugins = self.plugins
                e.prefs = self.main.prefs
                # Volume, mute and the like are read live from the main config, temporary mutes and
                # instant replay are shared: they used to be copies taken when reception started.
                e.shared = cfg
                e.mute_until = self.main.mute_until
                e.replay = self.main.replay
                e.shared_audio = self.main.shared_audio
                e.streams = self.main.streams
                e.stream_source = e.name
                e.source_factory = self.main.source_factory
                e.follow_tune = r.role == "voice"
                self.extra.append(e)
            self._sigs = sigs
        for e, r in zip(self.extra, cfg.receivers):
            e.shared = cfg
            e.mute_until = self.main.mute_until
            e.replay = self.main.replay
            e.shared_audio = self.main.shared_audio
            e.streams = self.main.streams         # their audio joins the main receiver's in the streams
            e.stream_source = e.name
            e.spectrum_fft = self.main.spectrum_fft
            e.config.radio.enabled = r.enabled
            if not r.enabled and e.running:
                e.stop()                           # turned off: only this receiver stops
            elif r.enabled and running and not e.running:
                e.start()
        if not self.extra:
            cfg.receiver_filter = None
            self.main.channels_changed()
            return
        monitored = dataclasses.replace(cfg, receiver_filter=None).monitored_channels()
        # Receivers that follow trunked voice calls take no channels: they retune for each call.
        # Receivers that are turned off take none either.
        spans = [0.0 if (r.role == "voice" or not r.enabled) else r.sample_rate * USABLE_FRACTION
                 for r in cfg.receivers]
        groups = assign(monitored, spans)
        taken = set().union(*groups) if groups else set()
        for e, ids in zip(self.extra, groups):
            sub = e.config
            # Follow the main config's lists (they may have been replaced) but keep this receiver's radio.
            for f in ("channels", "groups", "active_group", "master_volume", "master_mute", "spurs",
                      "noise_blanker", "priority_duck_db", "tone_prebuffer", "recordings_dir", "session_lockouts"):
                setattr(sub, f, getattr(cfg, f))
            sub.receiver_filter = ids
            e.channels_changed()
        cfg.receiver_filter = {c.id for c in monitored} - taken
        self.main.channels_changed()

    def assignment(self) -> dict[str, int]:
        """channel id -> receiver number (1 = main) for the channels the extra receivers took."""
        out = {}
        for n, e in enumerate(self.extra):
            for cid in e.config.receiver_filter or ():
                out[cid] = n + 2
        return out

    def start(self) -> None:
        for e, r in zip(self.extra, self.config.receivers):
            if r.enabled:
                e.start()

    def stop(self) -> None:
        for e in self.extra:
            e.stop()

    def poll_extra(self) -> list:
        return [e.poll() for e in self.extra]
