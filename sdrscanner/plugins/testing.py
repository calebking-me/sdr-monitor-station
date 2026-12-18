"""Helpers for a plugin's own tests, so a plugin can be developed and tested as a project of its own.

A plugin's tests (in its folder's tests/ sub-folder) start with a conftest.py like::

    from pathlib import Path
    from sdrscanner.plugins.testing import import_plugin_folder, setup_test_environment

    setup_test_environment()
    import_plugin_folder(Path(__file__).resolve().parents[1], "myplugin")

after which the tests can `import myplugin` (or `from myplugin.plugin import MyPlugin`) whatever the
folder is called, feed blocks to the plugin with FakeHost and feed(), and use the rest of the program
(sdrscanner) like any library. The program has to be importable: run the tests from a checkout of the
program with the plugin in its plugins/ folder, or install the program into the environment you test in.
"""

from __future__ import annotations

import importlib.util
import os
import sys
import tempfile
from pathlib import Path
from types import ModuleType
from typing import Optional

import numpy as np

from .api import AUDIO_RATE, ChannelBlock, PluginHost

__all__ = ["FakeHost", "feed", "import_plugin_folder", "import_bundled", "run_self_test",
           "setup_test_environment"]


def setup_test_environment() -> None:
    """Qt without a screen, and a throwaway settings folder so tests never touch the user's real one.

    Safe to call more than once (the first call's folder is kept).
    """
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ.setdefault("PYQTGRAPH_QT_LIB", "PySide6")
    if not os.environ.get("SDRSCANNER_TEST_CONFIG"):
        d = tempfile.mkdtemp(prefix="sdrscanner-test-")
        os.environ["SDRSCANNER_TEST_CONFIG"] = d
        os.environ["XDG_CONFIG_HOME"] = d
        os.environ["APPDATA"] = d


def import_plugin_folder(folder, name: str) -> ModuleType:
    """Import a plugin folder (a Python package) as the top-level package `name`, once.

    Later calls with the same folder return the same module, so every test file of a plugin shares it.
    """
    folder = Path(folder).resolve()
    init = folder / "__init__.py"
    have = sys.modules.get(name)
    if have is not None and Path(getattr(have, "__file__", "") or "").resolve() == init:
        return have
    if not init.is_file():
        raise ImportError(f"{folder} is not a plugin folder (it has no __init__.py)")
    spec = importlib.util.spec_from_file_location(name, init, submodule_search_locations=[str(folder)])
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {folder}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    return module


def import_bundled(name: str) -> ModuleType:
    """Import one of the plugins that come with the program (its folder in the bundled plugin folder) as
    the top-level package `name`, for the program's own tests. Skips the test if it isn't there."""
    from .manager import bundled_plugin_dir
    folder = bundled_plugin_dir()
    if folder is None or not (folder / name / "__init__.py").is_file():
        import pytest
        pytest.skip(f"the {name} plugin is not in the plugins folder")
    return import_plugin_folder(folder / name, name)


class FakeHost(PluginHost):
    """A stand-in for the program around a plugin: it keeps what the plugin publishes, alerts and plays."""

    def __init__(self, plugin_cls, data_dir: Optional[Path] = None, **values):
        self.defaults = {s.key: s.default for s in plugin_cls.settings}
        self.values = values
        self.records: list[dict] = []
        self.alerts: list[str] = []
        self.messages: list[str] = []
        self.status_lines: dict[str, str] = {}         # what the plugin's tab shows at its top now (host.status)
        self.statuses: list[tuple[str, str]] = []      # every status call, in order
        self.audio: list[tuple[str, np.ndarray, int]] = []
        self._dir = data_dir

    def setting(self, key):
        return self.values[key] if key in self.values else self.defaults[key]

    def publish(self, record):
        self.records.append(dict(record))

    def alert(self, text):
        self.alerts.append(text)

    def message(self, text):
        self.messages.append(text)

    def status(self, key, text):
        self.statuses.append((str(key), str(text)))
        if text:
            self.status_lines[str(key)] = str(text)
        else:
            self.status_lines.pop(str(key), None)

    def play(self, channel_id, samples, rate):
        self.audio.append((channel_id, np.asarray(samples), rate))

    def data_dir(self):
        if self._dir is None:
            self._dir = Path(tempfile.mkdtemp(prefix="sdrscanner-plugin-"))
        self._dir.mkdir(parents=True, exist_ok=True)
        return self._dir

    def final(self) -> list[dict]:
        """Records with their latest version only (rows that were updated by _key)."""
        rows: dict = {}
        for i, r in enumerate(self.records):
            rows[r.get("_key", i)] = r
        return list(rows.values())


def feed(plugin, x, cid="ch1", name="Test", mode="FM", freq=150e6, squelch=None, t0=1_700_000_000.0,
         block=2640, start=0) -> int:
    """Send x to the plugin in blocks like the program does; squelch(i) gives the squelch state of the
    block at sample i (open if None). Returns the stream position after the last block."""
    pos = start
    for i in range(0, len(x), block):
        b = np.asarray(x[i:i + block], dtype=np.float32)
        is_open = True if squelch is None else bool(squelch(i))
        plugin.process(ChannelBlock(cid, name, freq, mode, AUDIO_RATE, b, t0 + i / AUDIO_RATE, -40.0, is_open,
                                    pos, is_open))
        pos += len(b)
    return pos


def run_self_test(plugin_cls, data_dir: Optional[Path] = None) -> str:
    """Load a plugin into a plugin manager as the program does, turn it on and run its self_test(): its test
    signal goes through the same path as received audio. Returns the self-test's summary; raises if the
    plugin can't start or its self-test fails."""
    from ..selftest import _runner
    from .manager import PluginManager, PluginStore
    folder = Path(data_dir) if data_dir is not None else Path(tempfile.mkdtemp(prefix="sdrscanner-selftest-"))
    pm = PluginManager(PluginStore(persist=False), builtins=[plugin_cls], recordings_dir=lambda: folder)
    pm.discover()
    try:
        lp = pm.get(getattr(plugin_cls, "id", ""))
        if lp is None:
            raise RuntimeError("; ".join(f"{p.source}: {p.error}" for p in pm.problems) or "not loaded")
        if not lp.enabled:
            pm.set_enabled(lp.id, True)
        if not lp.enabled:
            raise RuntimeError(lp.error or "did not start")
        return plugin_cls.self_test(_runner(pm, lp))
    finally:
        pm.shutdown()
