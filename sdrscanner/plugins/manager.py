"""Finds, runs and isolates plugins.

The plugins that come with the program are folders in the bundled plugin folder
(bundled_plugin_dir(): the repository's plugins/ folder, or plugins/ among a
frozen build's files), one folder per plugin, each a Python package that uses
only the public plugin API, so each can be its own project (git repository).
They are on by default. Other plugins are .py files, or folders (Python
packages) for plugins made of several modules, found in any of the plugin
folders (see plugin_search_dirs): the per-user folder
(user_config_dir()/plugins), a "plugins" folder next to the program, and any
folders listed in the SDRSCANNER_PLUGIN_PATH environment variable; they start
off. Because a plugin folder is just a Python package, a plugin can be its own
git repository cloned (or symlinked) into a plugin folder. Plugins installed as
Python packages are found through the "sdrscanner.plugins" entry point group.
Each enabled plugin gets its own worker thread with a bounded queue, so a slow
or broken plugin can't hold up reception: blocks are dropped when it falls
behind, and its exceptions are reported (and, if it keeps failing, turned off).

Plugin settings and on/off state are kept per user (plugins.json next to the
view settings), never in shared profiles: a profile can attach decoders to
channels, but it can't change what a plugin is configured to do.
"""

from __future__ import annotations

import importlib.util
import json
import os
import queue
import sys
import threading
import time
import traceback
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

import numpy as np

from ..config import user_config_dir
from ..dsp import nominal_deviation
from .api import (
    AUDIO_RATE, ID_RE, INPUT_DISCRIMINATOR, INPUT_IQ, ChannelBlock, Plugin, PluginHost, valid_plugin_class,
)

QUEUE_BLOCKS = 64              # ~3.5 s per plugin before blocks are dropped
MAX_RECORDS = 2000             # kept for the GUI between polls
MAX_ERRORS = 50                # consecutive failures before a plugin is turned off
MAX_STORE_BYTES = 512 * 1024
MAX_AUDIO_S = 2.0              # plugin audio buffered per channel
PRIME_S = 0.12                 # plugin audio buffered before it starts playing (absorbs timing jitter)
USER_PLUGIN_PREFIX = "sdrscanner_user_plugin_"
BUNDLED_PLUGIN_PREFIX = "sdrscanner_plugin_"   # module names of the plugins that come with the program
ENTRY_POINT_GROUP = "sdrscanner.plugins"   # installed packages: [project.entry-points."sdrscanner.plugins"]
MAX_USER_PLUGINS = 100
MAX_POSITIONS = 5000           # positions kept for the map (oldest dropped)
MAX_FOLLOWS = 16               # temporary "follow" channels plugins may hold at once
MAX_STATUS_LINES = 24          # status lines one plugin may show at the top of its tab
MAX_STATUS_TEXT = 400


def user_plugin_dir() -> Path:
    """The per-user plugin folder (the writable one 'Open plugin folder' opens)."""
    return user_config_dir() / "plugins"


def _program_dir() -> Optional[Path]:
    """The folder the program runs from: the executable's folder (frozen build) or the root of the source
    checkout (the folder with run_scanner.bat and pyproject.toml). None for an installed package."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    root = Path(__file__).resolve().parents[2]
    if (root / "pyproject.toml").is_file() and (root / "sdrscanner" / "__init__.py").is_file():
        return root
    return None


def bundled_plugin_dir() -> Optional[Path]:
    """The folder of the plugins that come with the program (one sub-folder per plugin), if there is one.

    A source checkout: the repository's plugins/ folder. A frozen build: plugins/ among the program's own
    files (PyInstaller's data folder), so the plugins ship inside the download.
    """
    if getattr(sys, "frozen", False):
        base = getattr(sys, "_MEIPASS", None)
        d = Path(base) / "plugins" if base else None
    else:
        root = _program_dir()
        d = root / "plugins" if root is not None else None
    return d if d is not None and d.is_dir() else None


def app_plugin_dir() -> Optional[Path]:
    """A "plugins" folder next to the program, if it exists.

    For a source checkout this is the repository's own plugins/ folder (which is also the bundled one);
    for a frozen build it sits next to the executable. It lets a user keep plugins (each its own repo)
    beside the app instead of in the hidden config folder.
    """
    root = _program_dir()
    d = root / "plugins" if root is not None else None
    return d if d is not None and d.is_dir() else None


def _key(d: Path) -> Path:
    try:
        return d.resolve()
    except OSError:
        return d


def plugin_search_dirs() -> list[Path]:
    """Every folder plugins are loaded from (besides the bundled one), most specific last, de-duplicated.

    The per-user folder, a "plugins" folder next to the program, and each folder in SDRSCANNER_PLUGIN_PATH
    (os.pathsep-separated). The per-user folder is always included so 'Open plugin folder' has somewhere
    to put files. The bundled folder is left out: the manager loads it itself, as the program's own.
    """
    dirs: list[Path] = [user_plugin_dir()]
    app = app_plugin_dir()
    if app is not None:
        dirs.append(app)
    for part in os.environ.get("SDRSCANNER_PLUGIN_PATH", "").split(os.pathsep):
        part = part.strip()
        if part:
            dirs.append(Path(part).expanduser())
    bundled = bundled_plugin_dir()
    seen: set[Path] = {_key(bundled)} if bundled is not None else set()
    out: list[Path] = []
    for d in dirs:
        key = _key(d)
        if key not in seen:
            seen.add(key)
            out.append(d)
    return out


def plugin_entries(folder: Path) -> list[Path]:
    """The plugins in a plugin folder: .py files and sub-folders that are Python packages, by name.

    Folders whose name starts with "." or "_" are skipped. Raises OSError if the folder can't be read.
    """
    return [e for e in sorted(folder.iterdir())
            if (e.suffix == ".py" and e.is_file())
            or (e.is_dir() and not e.name.startswith((".", "_")) and (e / "__init__.py").is_file())]


def module_name(path: Path, prefix: str = USER_PLUGIN_PREFIX) -> str:
    """The module name a plugin file or folder is loaded under."""
    stem = path.name if path.is_dir() else path.stem
    return prefix + "".join(ch if ch.isalnum() else "_" for ch in stem)


def load_plugin_path(path: Path, prefix: str = USER_PLUGIN_PREFIX,
                     fresh: bool = True) -> tuple[list[type], Optional[str]]:
    """The Plugin classes defined in a .py file or a plugin folder (a Python package).

    Returns (classes, problem). With fresh=False a module already loaded from the same place is used again
    (the bundled plugins are loaded once per process, like the built-in modules they used to be).
    """
    path = Path(path)
    package = path.is_dir()
    name = module_name(path, prefix)
    init = path / "__init__.py" if package else path
    module = sys.modules.get(name)
    if fresh or module is None or _key(Path(getattr(module, "__file__", "") or "")) != _key(init):
        try:
            if package:              # relative imports between the package's modules work
                spec = importlib.util.spec_from_file_location(name, init, submodule_search_locations=[str(path)])
            else:
                spec = importlib.util.spec_from_file_location(name, init)
            if spec is None or spec.loader is None:
                raise ImportError("cannot load this file")
            for mod in [m for m in sys.modules if m.startswith(name + ".")]:
                sys.modules.pop(mod, None)         # a reload loads the package's modules again too
            module = importlib.util.module_from_spec(spec)
            sys.modules[name] = module
            spec.loader.exec_module(module)
        except Exception as e:             # a plugin's file can raise anything
            for mod in [m for m in sys.modules if m == name or m.startswith(name + ".")]:
                sys.modules.pop(mod, None)
            return [], f"failed to load: {type(e).__name__}: {e}"
    found: list[type] = []
    for obj in vars(module).values():
        if (isinstance(obj, type) and issubclass(obj, Plugin) and obj is not Plugin and obj not in found
                and (obj.__module__ == name or obj.__module__.startswith(name + "."))):
            found.append(obj)
    return found, (None if found else "no Plugin subclass found")


def bundled_plugin_classes(folder: Optional[Path] = None) -> list[type]:
    """The Plugin classes of the plugins that come with the program (loaded once; tests and tools)."""
    folder = folder if folder is not None else bundled_plugin_dir()
    if folder is None:
        return []
    out: list[type] = []
    for path in plugin_entries(folder):
        classes, _ = load_plugin_path(path, BUNDLED_PLUGIN_PREFIX, fresh=False)
        out += classes
    return out


def _id_or_none(v):
    """A talkgroup / radio id (0..2**32) or None."""
    if isinstance(v, bool):
        return None
    try:
        v = int(v)
    except (TypeError, ValueError):
        return None
    return v if 0 <= v < 2 ** 32 else None


class PluginStore:
    """Per-user on/off state and settings of every plugin (plugins.json)."""

    def __init__(self, path: Optional[Path] = None, persist: bool = True):
        self.path = path or (user_config_dir() / "plugins.json")
        self.persist = persist
        self.data: dict[str, dict] = {}
        if persist:
            self._load()

    def _load(self) -> None:
        try:
            if self.path.stat().st_size > MAX_STORE_BYTES:
                return
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        plugins = raw.get("plugins") if isinstance(raw, dict) else None
        if not isinstance(plugins, dict):
            return
        for pid, entry in list(plugins.items())[:200]:
            if isinstance(pid, str) and ID_RE.match(pid) and isinstance(entry, dict):
                settings = entry.get("settings")
                self.data[pid] = {
                    "enabled": entry.get("enabled") if isinstance(entry.get("enabled"), bool) else None,
                    "settings": {k: v for k, v in (settings.items() if isinstance(settings, dict) else [])
                                 if isinstance(k, str) and isinstance(v, (str, int, float, bool))},
                    "isolated": entry.get("isolated") is True,
                }

    def save(self) -> None:
        if not self.persist:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"plugins": self.data}, indent=2), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            pass

    def enabled(self, pid: str, default: bool) -> bool:
        v = self.data.get(pid, {}).get("enabled")
        return default if v is None else bool(v)

    def set_enabled(self, pid: str, on: bool) -> None:
        self.data.setdefault(pid, {"enabled": None, "settings": {}})["enabled"] = bool(on)
        self.save()

    def settings(self, pid: str) -> dict:
        return dict(self.data.get(pid, {}).get("settings", {}))

    def set_settings(self, pid: str, values: dict) -> None:
        self.data.setdefault(pid, {"enabled": None, "settings": {}})["settings"] = dict(values)
        self.save()

    def isolated(self, pid: str) -> bool:
        return self.data.get(pid, {}).get("isolated") is True

    def set_isolated(self, pid: str, on: bool) -> None:
        self.data.setdefault(pid, {"enabled": None, "settings": {}})["isolated"] = bool(on)
        self.save()


@dataclass
class LoadedPlugin:
    cls: type
    source: str                          # "built-in", the file or folder it came from, or "package ..."
    enabled: bool = False
    bundled: bool = False                # comes with the program (its folder is in the bundled plugin folder)
    instance: Optional[Plugin] = None
    host: Optional["_Host"] = None
    thread: Optional[threading.Thread] = None
    queue: Optional[queue.Queue] = None
    error: str = ""                      # why it was turned off / didn't load
    dropped: int = 0

    @property
    def id(self) -> str:
        return self.cls.id

    @property
    def name(self) -> str:
        return self.cls.name

    @property
    def builtin(self) -> bool:
        """Comes with the program: on by default, and can't be isolated or removed."""
        return self.bundled or self.source == "built-in"

    @property
    def from_folder(self) -> bool:
        """Loaded from a plugin file or folder (so it can be reloaded after an edit)."""
        return self.source != "built-in" and not self.source.startswith("package ")


@dataclass
class LoadProblem:
    source: str
    error: str


class _Host(PluginHost):
    def __init__(self, manager: "PluginManager", lp: LoadedPlugin):
        self._m = manager
        self._lp = lp
        self._values = manager._clean_settings(lp.cls, manager.store.settings(lp.cls.id))

    def setting(self, key: str) -> Any:
        if key in self._values:
            return self._values[key]
        for s in self._lp.cls.settings:
            if s.key == key:
                return s.default
        raise KeyError(key)

    def publish(self, record: dict) -> None:
        if isinstance(record, dict):
            rec = dict(record)
            self._m._records.setdefault(self._lp.id, deque(maxlen=MAX_RECORDS)).append(rec)
            self._m._bus_publish("decode", {"plugin": self._lp.id, "plugin_name": self._lp.name,
                                            "record": _plain(rec)})

    def alert(self, text: str) -> None:
        text = str(text)[:500]
        self._m._alerts.append((self._lp.name, text))
        self._m._bus_publish("alert", {"source": self._lp.name, "text": text})

    def position(self, report: dict) -> None:
        self._m._position(self._lp, report)

    def follow(self, frequency: float, mode: str = "FM", bandwidth: float = 12_500.0, label: str = "",
               record: bool = False, audio_device: str = "", hold: float = 2.0, decoders=(),
               talkgroup=None, source=None, system=None) -> str:
        return self._m._follow(self._lp, frequency, mode, bandwidth, label, record, audio_device, hold,
                               decoders, talkgroup, source, system)

    def end_follow(self, follow_id: str) -> None:
        self._m._end_follow(str(follow_id))

    def status(self, key: str, text: str) -> None:
        self._m._set_status(self._lp.id, key, text)

    def lookup(self, kind: str, key: Any) -> Optional[dict]:
        fn = self._m.lookup_fn
        if fn is None:
            return None
        try:
            r = fn(str(kind), key, self._lp.id)
        except Exception:
            return None
        return dict(r) if isinstance(r, dict) else None

    def message(self, text: str) -> None:
        self._m._message(f"{self._lp.name}: {str(text)[:2000]}")

    def play(self, channel_id: str, samples: np.ndarray, rate: int) -> None:
        self._m._play(channel_id, samples, rate)

    def data_dir(self) -> Path:
        d = self._m.recordings_dir() / self._lp.id
        d.mkdir(parents=True, exist_ok=True)
        return d


class PluginManager:
    def __init__(self, store: Optional[PluginStore] = None, user_dir: Optional[Path] = None,
                 recordings_dir: Callable[[], Path] = lambda: Path.home() / "SDRScanner" / "recordings",
                 builtins: Optional[list[type]] = None, entry_points: bool = False,
                 user_dirs: Optional[list[Path]] = None, bundled_dir: Optional[Path] = None):
        self.store = store or PluginStore(persist=False)
        # user_dir: the primary (writable) folder, opened by "Open plugin folder". user_dirs: every
        # folder searched for plugins. Either may be given; user_dir defaults to the first search dir.
        self.user_dirs = [Path(d) for d in (user_dirs if user_dirs is not None
                                            else [user_dir] if user_dir is not None else [])]
        self.user_dir = user_dir or (self.user_dirs[0] if self.user_dirs else None)
        self.entry_points = entry_points            # also load installed plugin packages
        self.recordings_dir = recordings_dir
        # builtins: plugin classes to treat as the program's own (tests); None = load the bundled plugin
        # folders (bundled_dir, or bundled_plugin_dir()).
        self._builtins = builtins
        self.bundled_dir = bundled_dir if bundled_dir is not None else (
            bundled_plugin_dir() if builtins is None else None)
        self.loaded: dict[str, LoadedPlugin] = {}
        self.problems: list[LoadProblem] = []
        self._records: dict[str, deque] = {}
        self._alerts: deque[tuple[str, str]] = deque(maxlen=200)
        self._messages: deque[str] = deque(maxlen=500)
        # Status lines at the top of each plugin's tab (host.status): plugin id -> {key: text}, and a counter
        # that changes with them, so the window redraws only what changed.
        self._status: dict[str, dict[str, str]] = {}
        self._status_seq: dict[str, int] = {}
        self._status_lock = threading.Lock()
        self._audio: dict[str, deque] = {}
        self._audio_owner: dict[str, str] = {}      # channel id -> plugin id playing for it
        self._attached: dict[str, set[str]] = {}    # plugin id -> channel ids it has been fed
        self._pos: dict[str, int] = {}              # channel id -> stream position after its last block
        self._primed: set[str] = set()              # channels whose plugin audio is playing (not buffering)
        # Plugin audio arrives on plugin (or decoder) threads and is taken on the DSP thread.
        self._audio_lock = threading.Lock()
        self._resample: dict[str, tuple[int, float, float]] = {}   # channel -> (rate, last sample, position)
        self._errors: dict[str, int] = {}
        self.bus = None                             # events.EventBus, set by attach_bus
        self._bus_sub = None
        self._forwarder: Optional[threading.Thread] = None
        self.positions: dict[str, dict] = {}        # "plugin:id" -> latest position report (map)
        self._positions_lock = threading.Lock()
        self.position_seq = 0                       # bumps whenever a position arrives
        self._follow_req: deque = deque(maxlen=64)  # ("start", dict) / ("end", id), taken by the engine
        self._follow_n = 0
        self._follows: dict[str, str] = {}          # follow id -> plugin id
        # Trunking data (talkgroups, sites, system configurations): fn(kind, key, plugin id)
        self.lookup_fn: Optional[Callable[[str, Any, str], Optional[dict]]] = None
        # The receiver (engine) that last fed each channel: only it reports the channel gone.
        self._owner: dict[str, object] = {}

    # ------------------------------------------------------------------ events
    def attach_bus(self, bus) -> None:
        """Publish decodes/alerts/positions on `bus`, and deliver its events to plugins with `events`."""
        self.bus = bus
        if bus is None or self._forwarder is not None:
            return
        self._bus_sub = bus.subscribe(None, maxlen=4000)
        self._forwarder = threading.Thread(target=self._forward_loop, name="plugin-events", daemon=True)
        self._forwarder.start()

    def _bus_publish(self, topic: str, payload: dict) -> None:
        bus = self.bus
        if bus is not None:
            bus.publish(topic, payload)

    def _forward_loop(self) -> None:
        sub = self._bus_sub
        while sub is not None and not sub.closed:
            ev = sub.get(timeout=0.5)
            if ev is None:
                continue
            topic, payload = ev
            for lp in self.enabled_plugins():
                wants = getattr(lp.cls, "events", ()) or ()
                if topic in wants and not (topic == "decode" and payload.get("plugin") == lp.id):
                    self._put(lp, ("event", topic, payload))

    def _position(self, lp: LoadedPlugin, report) -> None:
        if not isinstance(report, dict):
            return
        try:
            lat, lon = float(report["lat"]), float(report["lon"])
        except (KeyError, TypeError, ValueError):
            return
        if not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat == 0 and lon == 0):
            return
        rid = str(report.get("id", ""))[:64]
        if not rid:
            return
        rec = {k: v for k, v in report.items() if isinstance(k, str) and isinstance(v, (str, int, float, bool))}
        rec.update(lat=lat, lon=lon, id=rid, plugin=lp.id, source=lp.name, time=time.time())
        for k in ("label", "kind", "info"):
            if k in rec:
                rec[k] = str(rec[k])[:200]
        key = f"{lp.id}:{rid}"
        with self._positions_lock:
            prev = self.positions.get(key)
            track = list(prev.get("track", [])) if prev else []
            track.append((lat, lon, rec["time"]))
            rec["track"] = track[-200:]
            self.positions[key] = rec
            if len(self.positions) > MAX_POSITIONS:
                oldest = min(self.positions, key=lambda k: self.positions[k]["time"])
                self.positions.pop(oldest, None)
            self.position_seq += 1
        self._bus_publish("position", {k: v for k, v in rec.items() if k != "track"})

    def positions_snapshot(self) -> list[dict]:
        with self._positions_lock:
            return [dict(v) for v in self.positions.values()]

    # ------------------------------------------------------------------ follow (trunking)
    def _follow(self, lp, frequency, mode, bandwidth, label, record, audio_device, hold, decoders,
                talkgroup=None, source=None, system=None) -> str:
        try:
            freq = float(frequency)
            bw = float(bandwidth)
        except (TypeError, ValueError):
            return ""
        if not (100e3 <= freq <= 6e9) or mode not in ("FM", "AM", "USB", "LSB") or not 1_500 <= bw <= 30_000:
            return ""
        if len(self._follows) >= MAX_FOLLOWS:
            return ""
        self._follow_n += 1
        fid = f"{lp.id}-{self._follow_n}"
        self._follows[fid] = lp.id
        self._follow_req.append(("start", {
            "id": fid, "plugin": lp.id, "frequency": freq, "mode": mode, "bandwidth": bw,
            "label": str(label)[:64] or f"{lp.name} {freq / 1e6:.4f}", "record": bool(record),
            "audio_device": str(audio_device)[:256], "hold": min(max(float(hold), 0.0), 60.0),
            "decoders": [d for d in (decoders or ()) if isinstance(d, str)][:4],
            "talkgroup": _id_or_none(talkgroup), "source": _id_or_none(source),
            "system": str(system)[:32] if isinstance(system, str) and system else None}))
        return fid

    def _end_follow(self, fid: str) -> None:
        if self._follows.pop(fid, None) is not None:
            self._follow_req.append(("end", fid))

    def follow_ended(self, fid: str) -> None:
        """The engine ended a follow channel by itself (its hold time ran out)."""
        self._follows.pop(fid, None)

    def take_follow_requests(self) -> list:
        out = []
        while self._follow_req:
            out.append(self._follow_req.popleft())
        return out

    # ------------------------------------------------------------------ discovery
    def discover(self) -> None:
        """Load the program's own plugins and the user's plugin files (once, at start-up)."""
        classes: list[tuple[type, str, bool]] = []
        seen_dirs: set[Path] = set()
        if self._builtins is not None:
            classes += [(c, "built-in", True) for c in self._builtins]
        elif self.bundled_dir is not None and self.bundled_dir.is_dir():
            seen_dirs.add(_key(self.bundled_dir))
            try:
                entries = plugin_entries(self.bundled_dir)
            except OSError as e:
                self.problems.append(LoadProblem(str(self.bundled_dir), f"cannot read the plugin folder: {e}"))
                entries = []
            for path in entries:
                classes += [(c, src, True) for c, src in self._load_source(path, bundled=True)]
        found: list[Path] = []
        for folder in self.user_dirs:
            key = _key(folder)
            if key in seen_dirs or not folder.is_dir():
                continue
            seen_dirs.add(key)
            try:
                found += plugin_entries(folder)
            except OSError as e:
                self.problems.append(LoadProblem(str(folder), f"cannot read the plugin folder: {e}"))
        for path in found[:MAX_USER_PLUGINS]:
            classes += [(c, src, False) for c, src in self._load_source(path)]
        if self.entry_points:
            classes += [(c, src, False) for c, src in self._load_entry_points()]
        for cls, source, own in classes:
            problem = valid_plugin_class(cls)
            if problem:
                self.problems.append(LoadProblem(source, f"{getattr(cls, '__name__', cls)}: {problem}"))
                continue
            if cls.id in self.loaded:
                self.problems.append(LoadProblem(source, f"plugin id '{cls.id}' is already used; not loaded"))
                continue
            lp = LoadedPlugin(cls, source, bundled=own and source != "built-in")
            self.loaded[cls.id] = lp
            if self.store.enabled(cls.id, default=lp.builtin):
                self._start(lp)

    def _load_source(self, path: Path, bundled: bool = False, fresh: bool = False) -> list[tuple[type, str]]:
        """Plugin classes from a .py file, or from a folder that is a Python package.

        The program's own plugins are loaded once per process (fresh=False reuses them); other plugin files
        are read again by every manager, and a reload always reads them again.
        """
        classes, problem = load_plugin_path(path, BUNDLED_PLUGIN_PREFIX if bundled else USER_PLUGIN_PREFIX,
                                            fresh=fresh or not bundled)
        if problem:
            self.problems.append(LoadProblem(str(path), problem))
        return [(cls, str(path)) for cls in classes]

    def _load_entry_points(self) -> list[tuple[type, str]]:
        """Plugin classes of installed packages ("sdrscanner.plugins" entry points)."""
        try:
            from importlib.metadata import entry_points
            eps = list(entry_points(group=ENTRY_POINT_GROUP))
        except Exception as e:
            self.problems.append(LoadProblem("installed packages", f"cannot list plugins: {e}"))
            return []
        out: list[tuple[type, str]] = []
        for ep in eps[:MAX_USER_PLUGINS]:
            dist = getattr(ep, "dist", None)
            source = f"package {dist.name} {dist.version}" if dist is not None else f"package {ep.value}"
            try:
                obj = ep.load()
            except Exception as e:         # an installed package can raise anything
                self.problems.append(LoadProblem(source, f"failed to load: {type(e).__name__}: {e}"))
                continue
            for cls in (obj if isinstance(obj, (list, tuple)) else [obj]):
                out.append((cls, source))
        return out

    def plugins(self) -> list[LoadedPlugin]:
        return list(self.loaded.values())

    def get(self, pid: str) -> Optional[LoadedPlugin]:
        return self.loaded.get(pid)

    def enabled_plugins(self) -> list[LoadedPlugin]:
        return [lp for lp in self.loaded.values() if lp.enabled]

    def name_of(self, pid: str) -> str:
        lp = self.loaded.get(pid)
        return lp.name if lp else pid

    # ------------------------------------------------------------------ on / off
    def set_enabled(self, pid: str, on: bool) -> None:
        lp = self.loaded.get(pid)
        if lp is None:
            return
        self.store.set_enabled(pid, on)
        if on and not lp.enabled:
            lp.error = ""
            self._errors.pop(pid, None)
            self._start(lp)
        elif not on and lp.enabled:
            self._stop(lp)

    def _start(self, lp: LoadedPlugin) -> None:
        try:
            host = _Host(self, lp)
            if self.store.isolated(lp.id) and not lp.builtin and not lp.source.startswith("package "):
                from .isolated import IsolatedProxy
                values = {s.key: host.setting(s.key) for s in lp.cls.settings}
                folder = self.recordings_dir() / "plugin-data" / lp.id
                inst = IsolatedProxy(host, lp.cls, lp.source, values, str(folder))
            else:
                inst = lp.cls(host)
        except Exception as e:
            lp.error = f"failed to start: {type(e).__name__}: {e}"
            self._message(f"Plugin {lp.name} {lp.error}")
            return
        lp.host, lp.instance = host, inst
        lp.queue = queue.Queue(maxsize=QUEUE_BLOCKS)
        lp.enabled = True
        lp.thread = threading.Thread(target=self._worker, args=(lp,), name=f"plugin-{lp.id}", daemon=True)
        lp.thread.start()

    def _stop(self, lp: LoadedPlugin, wait: float = 3.0) -> None:
        lp.enabled = False
        q, t = lp.queue, lp.thread
        if q is not None:
            try:
                q.put_nowait(None)
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait(None)
                except (queue.Empty, queue.Full):
                    pass
        if t is not None and t is not threading.current_thread():
            t.join(timeout=wait)
        lp.thread = lp.queue = None
        for cid, owner in list(self._audio_owner.items()):
            if owner == lp.id:
                self._audio_owner.pop(cid, None)
                with self._audio_lock:
                    self._audio.pop(cid, None)
                    self._resample.pop(cid, None)
        self._attached.pop(lp.id, None)
        with self._status_lock:
            if self._status.pop(lp.id, None):
                self._status_seq[lp.id] = self._status_seq.get(lp.id, 0) + 1

    def set_isolated(self, pid: str, on: bool) -> Optional[str]:
        """Run a plugin-folder plugin in its own process (or not). Returns a problem text or None."""
        lp = self.loaded.get(pid)
        if lp is None:
            return "no such plugin"
        from .isolated import can_isolate
        why = (("plugins that come with the program run inside it" if lp.builtin else can_isolate(lp.source))
               if on else None)
        if why:
            return why
        self.store.set_isolated(pid, on)
        if lp.enabled:
            self._stop(lp)
            self._start(lp)
        return None

    def reload(self, pid: str) -> Optional[str]:
        """Load a plugin-folder plugin's file again (after editing it). Returns a problem text or None."""
        lp = self.loaded.get(pid)
        if lp is None or not lp.from_folder:
            return "only plugins loaded from a plugin folder can be reloaded"
        was = lp.enabled
        if was:
            self._stop(lp)
        path = Path(lp.source)
        # Cached bytecode can look current after a quick edit of the same size: drop it.
        cache = (path if path.is_dir() else path.parent) / "__pycache__"
        stem = None if path.is_dir() else path.stem
        if cache.is_dir():
            for pyc in cache.glob("*.pyc"):
                if stem is None or pyc.name.startswith(stem + "."):
                    try:
                        pyc.unlink()
                    except OSError:
                        pass
        before = len(self.problems)
        classes = [c for c, _ in self._load_source(path, bundled=lp.bundled, fresh=True)
                   if getattr(c, "id", None) == pid]
        if len(self.problems) > before or not classes:
            problem = self.problems[-1].error if len(self.problems) > before else f"'{pid}' is no longer in the file"
            if was:
                self._start(lp)                       # keep the old version running
            return problem
        problem = valid_plugin_class(classes[0])
        if problem:
            if was:
                self._start(lp)
            return problem
        lp.cls, lp.error = classes[0], ""
        self._errors.pop(pid, None)
        if was:
            self._start(lp)
        return None

    def wait_idle(self, pid: str, timeout: float = 10.0) -> bool:
        """Wait until a plugin has processed everything queued for it so far (tests, self-test)."""
        lp = self.loaded.get(pid)
        q = lp.queue if lp is not None else None
        if q is None or not lp.enabled:
            return False
        done = threading.Event()
        try:
            q.put(done, timeout=timeout)
        except queue.Full:
            return False
        ok = done.wait(timeout)
        sync = getattr(lp.instance, "sync", None)
        return ok and (sync(timeout) if callable(sync) else True)

    def shutdown(self) -> None:
        if self._bus_sub is not None:
            self._bus_sub.close()
            self._bus_sub = None
        if self._forwarder is not None:
            self._forwarder.join(timeout=2)
            self._forwarder = None
        for lp in self.loaded.values():
            if lp.enabled:
                self._stop(lp)
                lp.enabled = True          # still "on" for the next start (the store says so too)

    def restart(self) -> None:
        """Start the workers of plugins that are on (after shutdown())."""
        for lp in self.loaded.values():
            if lp.enabled and lp.thread is None:
                lp.enabled = False
                self._start(lp)

    # ------------------------------------------------------------------ settings
    @staticmethod
    def _clean_settings(cls: type, values: dict) -> dict:
        out = {}
        for s in cls.settings:
            if s.key in values:
                try:
                    out[s.key] = s.clean(values[s.key])
                    continue
                except (TypeError, ValueError):
                    pass
            out[s.key] = s.default
        return out

    def settings_of(self, pid: str) -> dict:
        lp = self.loaded[pid]
        return self._clean_settings(lp.cls, self.store.settings(pid))

    def set_settings(self, pid: str, values: dict) -> None:
        lp = self.loaded[pid]
        clean = self._clean_settings(lp.cls, values)
        self.store.set_settings(pid, clean)
        if lp.host is not None:
            lp.host._values = clean
        if lp.enabled and lp.queue is not None:
            self._put(lp, "settings")              # settings_changed() runs on the plugin's thread

    # ------------------------------------------------------------------ data in
    def attached(self, cfg) -> list[LoadedPlugin]:
        """Enabled plugins attached to a channel that can work on its mode."""
        out = []
        for pid in getattr(cfg, "decoders", ()) or ():
            lp = self.loaded.get(pid)
            if lp is not None and lp.enabled and cfg.mode in lp.cls.modes:
                out.append(lp)
        return out

    def needs(self, cfg) -> tuple[bool, bool]:
        """(discriminator, audio): what the channel's attached plugins want."""
        disc = audio = False
        for lp in self.attached(cfg):
            if lp.cls.input == INPUT_DISCRIMINATOR:
                disc = True
            elif lp.cls.input != INPUT_IQ:
                audio = True
        return disc, audio

    def iq_rates(self, cfg) -> list[float]:
        """IQ sample rates the channel's attached IQ plugins want (0 = the whole capture)."""
        return sorted({float(lp.cls.iq_rate) for lp in self.attached(cfg) if lp.cls.input == INPUT_IQ})

    def feed_iq(self, cfg, iq: dict, t0: float, rssi_db: float, squelch_open: bool,
                continuous: bool = True, carrier: Optional[bool] = None, source: object = None) -> None:
        """Hand IQ to the channel's IQ plugins. `iq`: wanted rate -> (samples, actual rate, centre Hz).
        Each plugin's ChannelBlock.start counts samples at its own rate."""
        for lp in self.attached(cfg):
            if lp.cls.input != INPUT_IQ:
                continue
            got = iq.get(float(lp.cls.iq_rate))
            if got is None:
                continue
            samples, rate, center = got
            key = f"{cfg.id}|iq|{lp.id}"
            pos = self._pos.get(key)
            start = 0 if pos is None else pos + (0 if continuous else int(rate))
            self._pos[key] = start + len(samples)
            block = ChannelBlock(cfg.id, cfg.name, float(cfg.frequency), cfg.mode, int(round(rate)), samples,
                                 t0, float(rssi_db), bool(squelch_open), start,
                                 bool(squelch_open if carrier is None else carrier),
                                 nominal_deviation(float(getattr(cfg, "bandwidth", 12_500.0))), float(center))
            self._owner[cfg.id] = source
            self._attached.setdefault(lp.id, set()).add(cfg.id)
            self._put(lp, block)

    def feed(self, cfg, disc: Optional[np.ndarray], audio: Optional[np.ndarray], t0: float,
             rssi_db: float, squelch_open: bool, continuous: bool = True,
             carrier: Optional[bool] = None, source: object = None) -> None:
        """Hand one block of a channel to its plugins (DSP thread; never blocks).

        `continuous`: the block follows the channel's previous one without a gap.
        """
        n = len(disc) if disc is not None else len(audio) if audio is not None else 0
        pos = self._pos.get(cfg.id)
        start = 0 if pos is None else pos + (0 if continuous else AUDIO_RATE)
        self._pos[cfg.id] = start + n
        for lp in self.attached(cfg):
            samples = disc if lp.cls.input == INPUT_DISCRIMINATOR else audio
            if samples is None:
                continue
            block = ChannelBlock(cfg.id, cfg.name, float(cfg.frequency), cfg.mode, AUDIO_RATE, samples,
                                 t0, float(rssi_db), bool(squelch_open), start,
                                 bool(squelch_open if carrier is None else carrier),
                                 nominal_deviation(float(getattr(cfg, "bandwidth", 12_500.0))))
            self._owner[cfg.id] = source
            self._attached.setdefault(lp.id, set()).add(cfg.id)
            self._put(lp, block)

    def channels_now(self, channel_ids: set[str], source: object = None) -> None:
        """The channels `source` (a receiver) is receiving now: plugins forget the channels this
        receiver fed them before and doesn't any more (channel_removed).

        Each receiver reports only its own channels. With several receivers (extra dongles),
        taking one receiver's report as the whole list made every plugin drop the other
        receivers' channels at every block, so a P25 control channel on one dongle lost its
        band plan whenever the other dongle reported in.
        """
        owner = self._owner
        removed: set[str] = set()
        for lp in self.enabled_plugins():
            attached = self._attached.get(lp.id)
            if not attached:
                continue
            for cid in [c for c in list(attached) if c not in channel_ids and owner.get(c) is source]:
                attached.discard(cid)
                removed.add(cid)
                self._put(lp, ("removed", cid))
        for cid in removed:                        # (follow channels come and go: don't keep their ids)
            if owner.get(cid) is source and not any(cid in a for a in list(self._attached.values())):
                owner.pop(cid, None)

    def _put(self, lp: LoadedPlugin, item) -> None:
        q = lp.queue
        if q is None:
            return
        try:
            q.put_nowait(item)
        except queue.Full:
            lp.dropped += 1
            try:
                q.get_nowait()                     # drop the oldest block, keep the newest
                q.put_nowait(item)
            except (queue.Empty, queue.Full):
                pass

    def _worker(self, lp: LoadedPlugin) -> None:
        inst, q = lp.instance, lp.queue
        if not self._call(lp, inst.start):
            return
        # Everything queued before the stop is handled first (a channel's end lets the plugin finish what it
        # was decoding, e.g. log the last call); the None that _stop() queues ends the loop. A worker whose
        # queue was dropped (or that was turned off with nothing left) ends too.
        while True:
            try:
                item = q.get(timeout=0.5)
            except queue.Empty:
                if not lp.enabled or lp.queue is not q:
                    break
                continue
            if item is None:
                break
            if isinstance(item, threading.Event):           # wait_idle(): everything before it is done
                item.set()
                continue
            if item == "settings":
                self._call(lp, inst.settings_changed)
            elif isinstance(item, tuple) and item[0] == "removed":
                self._call(lp, inst.channel_removed, item[1])
            elif isinstance(item, tuple) and item[0] == "event":
                self._call(lp, inst.on_event, item[1], item[2])
            elif not self._call(lp, inst.process, item):
                break
        self._call(lp, inst.stop, quiet=True)

    def _call(self, lp: LoadedPlugin, fn, *args, quiet: bool = False) -> bool:
        """Run plugin code; report failures. False when the plugin has been turned off."""
        try:
            fn(*args)
            self._errors[lp.id] = 0
            return True
        except Exception as e:
            if quiet:
                return False
            n = self._errors.get(lp.id, 0) + 1
            self._errors[lp.id] = n
            if n == 1:
                tb = traceback.format_exc().rstrip().splitlines()[-4:]
                self._message(f"Plugin {lp.name} error: {type(e).__name__}: {e}\n  " + "\n  ".join(tb))
            if n >= MAX_ERRORS:
                lp.error = f"turned off after {n} errors in a row: {type(e).__name__}: {e}"
                self._message(f"Plugin {lp.name} {lp.error}")
                lp.enabled = False
                return False
            return True

    # ------------------------------------------------------------------ data out
    def _message(self, text: str) -> None:
        self._messages.append(f"[{datetime.now():%H:%M:%S}] {text}")
        self._bus_publish("message", {"text": text})

    def _set_status(self, pid: str, key, text) -> None:
        key = str(key)[:64]
        text = " ".join("".join(c if c.isprintable() else " " for c in str(text or "")).split())[:MAX_STATUS_TEXT]
        with self._status_lock:
            lines = self._status.setdefault(pid, {})
            if (lines.get(key) or "") == text:
                return
            if not text:
                lines.pop(key, None)
            elif key in lines or len(lines) < MAX_STATUS_LINES:
                lines[key] = text
            else:
                return
            self._status_seq[pid] = self._status_seq.get(pid, 0) + 1

    def status_of(self, pid: str) -> tuple[int, list[str]]:
        """(a number that changes when they do, the plugin's status lines in the order they were first set)."""
        with self._status_lock:
            return self._status_seq.get(pid, 0), list(self._status.get(pid, {}).values())

    def take_records(self, pid: str) -> list[dict]:
        d = self._records.get(pid)
        out = []
        while d:
            out.append(d.popleft())
        return out

    def take_alerts(self) -> list[tuple[str, str]]:
        out = []
        while self._alerts:
            out.append(self._alerts.popleft())
        return out

    def take_messages(self) -> list[str]:
        out = []
        while self._messages:
            out.append(self._messages.popleft())
        return out

    # ------------------------------------------------------------------ audio from plugins
    def _play(self, channel_id: str, samples: np.ndarray, rate: int) -> None:
        x = np.asarray(samples, dtype=np.float32).reshape(-1)
        rate = int(rate)
        with self._audio_lock:
            if rate != AUDIO_RATE and len(x):
                x = self._to_audio_rate(channel_id, x, rate)
            else:
                self._resample.pop(channel_id, None)
            buf = self._audio.setdefault(channel_id, deque())
            buf.append(x)
            total = sum(len(a) for a in buf)
            while total > MAX_AUDIO_S * AUDIO_RATE and len(buf) > 1:
                total -= len(buf.popleft())

    def _to_audio_rate(self, channel_id: str, x: np.ndarray, rate: int) -> np.ndarray:
        """Linear-interpolation resampling to 48 kHz that runs on across blocks (a decoder sends small
        packets: resampling each on its own held the last sample at every packet boundary)."""
        prev_rate, last, pos = self._resample.get(channel_id, (rate, float(x[0]), 0.0))
        if prev_rate != rate:
            last, pos = float(x[0]), 0.0
        step = rate / AUDIO_RATE
        # Output times u in input samples of this block (u = -1 is the previous block's last sample).
        count = int(np.floor((len(x) - 1 - pos) / step)) + 1 if pos <= len(x) - 1 else 0
        u = pos + np.arange(count) * step
        src = np.concatenate(([last], x))
        y = np.interp(u + 1.0, np.arange(len(src)), src).astype(np.float32)
        nxt = (u[-1] + step - len(x)) if count else pos - len(x)
        self._resample[channel_id] = (rate, float(x[-1]), float(nxt))
        return y

    def replaces_audio(self, cfg) -> bool:
        """True when a plugin supplies this channel's audio right now (DSP thread)."""
        for lp in self.attached(cfg):
            if lp.cls.replaces_audio and lp.instance is not None:
                try:
                    if lp.instance.wants_audio_for(cfg.id):
                        self._audio_owner[cfg.id] = lp.id
                        return True
                except Exception:
                    break
        if cfg.id in self._audio or cfg.id in self._primed:
            with self._audio_lock:
                self._audio.pop(cfg.id, None)          # audio that arrived too late to be played
                self._primed.discard(cfg.id)
        return False

    def take_audio(self, channel_id: str, n: int) -> Optional[np.ndarray]:
        """n samples of plugin audio for a channel (zero-padded), or None while there is none.

        Playback starts once PRIME_S is buffered and pauses (buffering again) when the buffer runs dry,
        so audio that arrives in bursts still plays smoothly.
        """
        with self._audio_lock:
            buf = self._audio.get(channel_id)
            if not buf:
                self._primed.discard(channel_id)
                return None
            if channel_id not in self._primed:
                if sum(len(a) for a in buf) < PRIME_S * AUDIO_RATE:
                    return None
                self._primed.add(channel_id)
            out = np.zeros(n, dtype=np.float32)
            got = 0
            while got < n and buf:
                a = buf[0]
                k = min(n - got, len(a))
                out[got:got + k] = a[:k]
                got += k
                if k == len(a):
                    buf.popleft()
                else:
                    buf[0] = a[k:]
            if got < n:
                self._primed.discard(channel_id)
            return out


def _plain(value, depth: int = 0):
    """A JSON-friendly copy of a record (for the event bus, logs and the web API)."""
    if depth > 4:
        return str(value)
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, dict):
        return {str(k): _plain(v, depth + 1) for k, v in list(value.items())[:100]}
    if isinstance(value, (list, tuple)):
        return [_plain(v, depth + 1) for v in list(value)[:200]]
    return str(value)
