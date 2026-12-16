"""Background services shared by the GUI and headless mode: data log, metrics, alerts out, web API.

The host creates one `Services`, calls `configure(prefs)` whenever the
preferences change and `tick()` from its own thread a few times a second (that
refreshes the API snapshot and applies queued remote controls via `apply`).
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

from .datalog import DataLog
from .metrics import Metrics
from .notify import Notifier
from .webapi import ApiSettings, QueuedBackend, WebApi, build_snapshot, gauges_from, new_token


class Services:
    def __init__(self, engine, config_fn: Callable, plugins=None, report: Callable[[str], None] = print,
                 apply: Optional[Callable[[str, dict], None]] = None):
        self.engine = engine
        self.config_fn = config_fn                 # () -> the current AppConfig
        self.plugins = plugins
        self.report = report
        self.apply = apply                         # (action, args) -> None, on the host thread
        self.datalog: Optional[DataLog] = None
        self.backend = QueuedBackend(positions=plugins.positions_snapshot if plugins is not None else None)
        self.extra_engines: Callable[[], list] = lambda: []    # the extra receivers (set by the owner)
        self.metrics = Metrics(gauges_from(self.backend.snapshot))
        self.metrics.attach(engine.bus)
        self.notifier = Notifier(report)
        self.notifier.attach(engine.bus)
        self.api: Optional[WebApi] = None
        self.api_settings = ApiSettings()

    def open_log(self, folder: Path) -> None:
        if self.datalog is not None:
            return
        try:
            self.datalog = DataLog(Path(folder) / "sdrscanner.sqlite")
            self.datalog.attach(self.engine.bus)
        except Exception as e:                    # read-only folder, locked database...
            self.datalog = None
            self.report(f"Activity database not available: {e}")

    def configure(self, prefs) -> bool:
        """Apply alert and API preferences. Returns True if prefs were changed (a token was made)."""
        changed = False
        for problem in self.notifier.configure(prefs.alerts):
            self.report(f"Alerts: {problem}")
        s = ApiSettings.from_dict(prefs.api)
        if s.enabled and not s.token:
            s.token = new_token()
            prefs.api = s.to_dict()
            changed = True
        if s != self.api_settings or (s.enabled and self.api is None):
            self._stop_api()
            self.api_settings = s
            if s.enabled:
                try:
                    self.api = WebApi(s, self.backend, self.engine.bus, self.datalog, self.metrics)
                    self.api.start()
                    where = "this computer only" if not s.allow_remote else "ALL network interfaces"
                    self.report(f"Web API listening on port {self.api.port} ({where})")
                except OSError as e:
                    self.api = None
                    self.report(f"Web API could not start on port {s.port}: {e}")
        return changed

    def _stop_api(self) -> None:
        if self.api is not None:
            self.api.stop()
            self.api = None

    def tick(self) -> None:
        if self.api is None:
            return
        try:
            self.backend.set_snapshot(build_snapshot(self.engine, self.config_fn(), self.extra_engines()))
        except Exception:
            pass
        for action, args in self.backend.take():
            if self.apply is not None:
                try:
                    self.apply(action, args)
                except Exception as e:
                    self.report(f"Remote control '{action}' failed: {e}")

    def close(self) -> None:
        self._stop_api()
        self.notifier.close()
        self.metrics.close()
        if self.datalog is not None:
            self.datalog.close()
            self.datalog = None


def apply_to_engine(engine, config, action: str, args: dict, pool=None) -> None:
    """Remote controls for headless mode (the GUI routes them through its own actions instead). With the
    receiver pool, listening uses whichever receiver's tuning covers the frequency."""
    from .config import ChannelConfig, DEFAULT_BANDWIDTH, guess_mode
    if action == "start":
        engine.start()
    elif action == "stop":
        engine.stop()
    elif action == "channel":
        ch = config.channel(args["id"])
        if ch is None:
            return
        for key in ("enabled", "mute", "solo", "record", "volume"):
            if key in args:
                setattr(ch, key, args[key])
        if "lockout" in args:
            ch.lockout = args["lockout"]
            config.session_lockouts.discard(ch.id)
        engine.channels_changed()
    elif action == "listen":
        mode = args.get("mode") or guess_mode(args["frequency"])
        target = (pool.engine_covering(args["frequency"]) if pool is not None else None) or engine
        for e in (pool.engines if pool is not None else [engine]):
            if e is not target:
                e.set_listen(None)
        target.set_listen(ChannelConfig(name="Listen", frequency=args["frequency"], mode=mode,
                                        bandwidth=DEFAULT_BANDWIDTH[mode], squelch_db=-150.0, hang_time=0.0,
                                        hold_time=0.0, deemphasis_us=750.0 if mode == "FM" else 0.0))
    elif action == "stop_listen":
        for e in (pool.engines if pool is not None else [engine]):
            e.set_listen(None)
    elif action == "scan_step":
        engine.scan_step(args["step"])
    elif action == "scan_hold":
        engine.scan_hold = args["on"]
    elif action == "mute_all":
        config.master_mute = args["on"]
    elif action == "replay":
        engine.replay_now(args["id"], args["seconds"])
