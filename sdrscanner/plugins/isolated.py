"""Out-of-process plugins (#49): run a plugin file in its own Python process.

A plugin that crashes the interpreter, leaks memory or hangs then takes only its
own process down. The proxy below stands in for the plugin inside the program:
blocks and calls go to the child over a pipe, and what the child's plugin does
(publish, alert, message, position, play, follow) comes back and is passed to
the real host. Panels (create_panel) are not available for isolated plugins;
their records appear in the standard table. The child does not get the
program's network, file or process rights any more than a normal plugin would -
this is about stability, not a security sandbox.
"""

from __future__ import annotations

import importlib.util
import multiprocessing as mp
import sys
import threading
import traceback
from pathlib import Path
from typing import Optional

from .api import Plugin, PluginHost

CALLS = ("publish", "alert", "message", "position", "play", "end_follow", "status")


class _ChildHost(PluginHost):
    def __init__(self, conn, settings: dict, data_dir: str):
        self._conn = conn
        self._settings = dict(settings)
        self._dir = Path(data_dir)
        self._follow_n = 0

    def setting(self, key):
        return self._settings[key]

    def _send(self, *msg):
        try:
            self._conn.send(msg)
        except (OSError, EOFError, ValueError):
            pass

    def publish(self, record):
        self._send("publish", dict(record))

    def alert(self, text):
        self._send("alert", str(text))

    def message(self, text):
        self._send("message", str(text))

    def position(self, report):
        self._send("position", dict(report))

    def play(self, channel_id, samples, rate):
        self._send("play", channel_id, samples, rate)

    def follow(self, *a, **k):
        self._follow_n += 1
        fid = f"iso{self._follow_n}"
        self._send("follow", fid, a, k)
        return fid

    def end_follow(self, follow_id):
        self._send("end_follow", follow_id)

    def status(self, key, text):
        self._send("status", str(key), str(text))

    def data_dir(self):
        self._dir.mkdir(parents=True, exist_ok=True)
        return self._dir


def _load_class(path: str, pid: str) -> type:
    p = Path(path)
    name = "sdrscanner_isolated_plugin"
    if p.is_dir():
        spec = importlib.util.spec_from_file_location(name, p / "__init__.py", submodule_search_locations=[str(p)])
    else:
        spec = importlib.util.spec_from_file_location(name, p)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    for obj in vars(module).values():
        if isinstance(obj, type) and issubclass(obj, Plugin) and getattr(obj, "id", None) == pid:
            return obj
    raise ImportError(f"plugin '{pid}' not found in {path}")


def child_main(conn, path: str, pid: str, settings: dict, data_dir: str) -> None:
    host = _ChildHost(conn, settings, data_dir)
    try:
        inst = _load_class(path, pid)(host)
        inst.start()
    except Exception:
        host._send("error", traceback.format_exc()[-1500:])
        return
    while True:
        try:
            msg = conn.recv()
        except (EOFError, OSError):
            break
        kind = msg[0]
        try:
            if kind == "block":
                inst.process(msg[1])
            elif kind == "removed":
                inst.channel_removed(msg[1])
            elif kind == "event":
                inst.on_event(msg[1], msg[2])
            elif kind == "settings":
                host._settings = dict(msg[1])
                inst.settings_changed()
            elif kind == "follow_ended":
                pass
            elif kind == "ping":
                host._send("pong", msg[1])
            elif kind == "stop":
                break
        except Exception:
            host._send("error", traceback.format_exc()[-1500:])
    try:
        inst.stop()
    except Exception:
        pass
    host._send("stopped")


class IsolatedProxy(Plugin):
    """Stands in for the plugin in the program's process. Not a Plugin subclass users write."""

    def __init__(self, host, cls: type, path: str, settings: dict, data_dir: str):
        super().__init__(host)
        self.cls = cls
        ctx = mp.get_context("spawn")
        self._conn, child = ctx.Pipe()
        self._proc = ctx.Process(target=child_main, args=(child, path, cls.id, settings, data_dir),
                                 name=f"plugin-{cls.id}", daemon=True)
        self._proc.start()
        child.close()
        self._lock = threading.Lock()
        self._pongs: dict[int, threading.Event] = {}
        self.errors: list[str] = []
        self._reader = threading.Thread(target=self._read, name=f"plugin-{cls.id}-pipe", daemon=True)
        self._reader.start()

    @property
    def alive(self) -> bool:
        return self._proc.is_alive()

    def _send(self, *msg) -> None:
        with self._lock:
            try:
                self._conn.send(msg)
            except (OSError, EOFError, ValueError, BrokenPipeError) as e:
                raise RuntimeError(f"the plugin's process has ended ({self._proc.exitcode})") from e

    def _read(self) -> None:
        h = self.host
        while True:
            try:
                msg = self._conn.recv()
            except (EOFError, OSError):
                break
            kind = msg[0]
            if kind in CALLS:
                try:
                    getattr(h, kind)(*msg[1:])
                except Exception:
                    pass
            elif kind == "follow":
                try:
                    h.follow(*msg[2], **msg[3])
                except Exception:
                    pass
            elif kind == "pong":
                ev = self._pongs.pop(msg[1], None)
                if ev:
                    ev.set()
            elif kind == "error":
                self.errors.append(msg[1])
                try:
                    h.message(f"error in the plugin's process: {msg[1].strip().splitlines()[-1]}")
                except Exception:
                    pass
            elif kind == "stopped":
                break

    def sync(self, timeout: float = 10.0) -> bool:
        """Wait until the child has handled everything sent so far."""
        ev = threading.Event()
        key = id(ev)
        self._pongs[key] = ev
        self._send("ping", key)
        return ev.wait(timeout)

    def process(self, block) -> None:
        if not self.alive:
            raise RuntimeError(f"the plugin's process has ended (exit code {self._proc.exitcode})")
        self._send("block", block)

    def channel_removed(self, channel_id: str) -> None:
        self._send("removed", channel_id)

    def on_event(self, topic, payload) -> None:
        self._send("event", topic, payload)

    def settings_changed(self) -> None:
        values = {s.key: self.host.setting(s.key) for s in self.cls.settings}
        self._send("settings", values)

    def wants_audio_for(self, channel_id: str) -> bool:
        return False

    def stop(self) -> None:
        try:
            self._send("stop")
        except RuntimeError:
            pass
        self._proc.join(timeout=3)
        if self._proc.is_alive():
            self._proc.terminate()
            self._proc.join(timeout=2)
        try:
            self._conn.close()
        except OSError:
            pass


def can_isolate(source: str) -> Optional[str]:
    """Why a plugin can't run isolated (None if it can): only plugin files / folders can."""
    if source == "built-in" or source.startswith("package "):
        return "only plugins loaded from the plugin folder can run in their own process"
    return None
