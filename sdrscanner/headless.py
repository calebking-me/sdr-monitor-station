"""Headless mode (#45): run the receiver without a window, controlled through the web UI / API.

    python -m sdrscanner --headless [profile.json] [--port 8765] [--allow-remote]

The web API is switched on for this run (on this computer only unless
--allow-remote is given). The access token is kept in the per-user preferences
and printed at start-up; open the printed address in a browser and paste it.
"""

from __future__ import annotations

import signal
import threading
import time
from pathlib import Path
from typing import Optional

from .config import AppConfig, last_profile_path, load_profile, save_profile


def run(profile: Optional[str] = None, port: Optional[int] = None, allow_remote: bool = False,
        iq: Optional[str] = None, seconds: float = 0.0, plugins=None) -> int:
    from .engine import Engine
    from .plugins.manager import PluginManager, PluginStore, plugin_search_dirs, user_plugin_dir
    from .prefs import UserPrefs
    from .services import Services, apply_to_engine
    from .streaming import StreamHub

    cfg = AppConfig()
    source = Path(profile) if profile else last_profile_path()
    if source.exists():
        cfg = load_profile(source)
    if iq:
        from .config import SOURCE_FILE
        cfg.radio.source = SOURCE_FILE
        cfg.radio.file_path = str(Path(iq).resolve())
        cfg.radio.file_center = cfg.radio.file_rate = 0.0
    prefs = UserPrefs.load()
    api = dict(prefs.api)
    api["enabled"] = True
    if port:
        api["port"] = port
    if allow_remote:
        api["allow_remote"] = True
    prefs.api = api

    engine = Engine(cfg)
    if plugins is None:
        plugins = PluginManager(PluginStore(), user_dir=user_plugin_dir(), user_dirs=plugin_search_dirs(),
                                recordings_dir=lambda: Path(cfg.effective_recordings_dir()), entry_points=True)
        plugins.discover()
    engine.plugins = plugins
    plugins.attach_bus(engine.bus)
    engine.prefs = prefs
    engine.replay.seconds = prefs.replay_seconds
    streams = StreamHub(lambda text: print(text, flush=True))
    streams.configure(prefs.streams)
    engine.streams = streams

    from .receivers import ReceiverPool
    from .trunking import FollowRouter, make_lookup
    pool = ReceiverPool(engine, cfg, plugins)
    pool.sync()
    router = FollowRouter(plugins, lambda: pool.engines, lambda: cfg, lambda t: print(t, flush=True))
    plugins.lookup_fn = make_lookup(lambda: cfg)
    lock = threading.Lock()

    def apply(action: str, args: dict) -> None:
        with lock:
            apply_to_engine(engine, cfg, action, args, pool)
            if action == "channel":
                pool.sync()
            elif action == "start":
                pool.start()
            elif action == "stop":
                pool.stop()

    services = Services(engine, lambda: cfg, plugins, report=lambda t: print(t, flush=True), apply=apply)
    services.extra_engines = lambda: list(pool.extra)
    services.open_log(Path(cfg.effective_recordings_dir()))
    if services.configure(prefs):
        stored = UserPrefs.load()             # save only the new token, not this run's port/remote overrides
        stored.api = dict(stored.api, token=prefs.api["token"])
        try:
            stored.save()
        except OSError:
            pass
    if services.api is None:
        services.close()
        return 2
    print(f"SDR Scanner (headless). Web UI: http://127.0.0.1:{services.api.port}/", flush=True)
    if services.api_settings.allow_remote:
        from .webapi import local_addresses
        for a in local_addresses():
            print(f"  also http://{a}:{services.api.port}/", flush=True)
    print(f"Access token: {services.api_settings.token}", flush=True)
    _write_info(services.api.port, services.api_settings.token)
    print("Press Ctrl+C to stop.", flush=True)

    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, lambda *_: stop.set())
        except (ValueError, OSError):        # not the main thread (tests)
            pass
    engine.start()
    pool.start()
    end = time.time() + seconds if seconds > 0 else None
    from .activity import RecordingsCleaner
    cleaner = RecordingsCleaner()               # the recordings clean-up settings (age, storage limit)
    clean_due = 0.0
    try:
        while not stop.is_set() and (end is None or time.time() < end):
            services.tick()
            router.tick()
            if time.time() >= clean_due:
                clean_due = time.time() + (300 if prefs.retention_gb > 0 else 3600)
                cleaner.start(cfg.effective_recordings_dir(), prefs.retention_days, prefs.retention_gb)
            for n, freed, _used, error in cleaner.take_results():
                if error or n:
                    print(f"Recording clean-up: {error}" if error else
                          f"Recording clean-up: deleted {n} old recording(s), {freed / 1e6:.1f} MB", flush=True)
            for snap in [engine.poll()] + pool.poll_extra():
                for line in snap.messages:
                    print(line, flush=True)
            for text in plugins.take_messages():
                print(text, flush=True)
            for src, text in plugins.take_alerts():
                print(f"ALERT {src}: {text}", flush=True)
            stop.wait(0.1)
    finally:
        engine.stop()
        pool.stop()
        streams.stop()
        plugins.shutdown()
        services.close()
        if not profile:
            try:
                save_profile(cfg, last_profile_path())
            except OSError:
                pass
    return 0


def _write_info(port: int, token: str) -> None:
    """The address and token, also in a file only this user can read (a windowed build has no console)."""
    import os
    from .config import user_config_dir
    p = user_config_dir() / "headless.txt"
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(f"Web UI: http://127.0.0.1:{port}/\nAccess token: {token}\n")
    except OSError:
        pass
