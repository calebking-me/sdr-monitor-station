"""Plugin platform (#49): hub index and verified install, hot reload, out-of-process plugins."""

from __future__ import annotations

import hashlib
import io
import json
import zipfile

import numpy as np
import pytest

from sdrscanner.plugins.hub import HubEntry, HubError, install, parse_index
from sdrscanner.plugins.manager import PluginManager, PluginStore

PLUGIN_V1 = '''
import numpy as np
from sdrscanner.plugins import Plugin


class Peak(Plugin):
    id = "peakx"
    name = "Peak"
    columns = (("peak", "Peak"),)

    def process(self, block):
        self.host.publish({"peak": round(float(np.max(np.abs(block.samples))), 2), "v": 1})
'''
PLUGIN_V2 = PLUGIN_V1.replace('"v": 1', '"v": 2')


def _entry(data: bytes, url="https://example.org/peakx.py", pid="peakx") -> HubEntry:
    return HubEntry(pid, "Peak", "1", url, hashlib.sha256(data).hexdigest())


def test_index_parsing_keeps_only_safe_entries():
    good = {"id": "weather", "name": "Weather", "version": "1.0", "url": "https://x.org/w.py",
            "sha256": "a" * 64, "permissions": ["network", "root"]}
    doc = {"plugins": [good,
                       dict(good, id="Bad Id"), dict(good, url="http://x.org/w.py"), dict(good, sha256="xyz"),
                       dict(good, url="https://x.org/w.exe"), "junk"]}
    entries = parse_index(json.dumps(doc).encode())
    assert [e.id for e in entries] == ["weather"] and entries[0].permissions == ["network"]
    with pytest.raises(HubError):
        parse_index(b"not json")


def test_install_checks_checksum_and_python(tmp_path):
    data = PLUGIN_V1.encode()
    path = install(_entry(data), tmp_path, data=data)
    assert path.read_text() == PLUGIN_V1
    with pytest.raises(HubError, match="checksum"):
        install(_entry(data), tmp_path, data=data + b"# changed")
    bad = b"def broken(:\n"
    with pytest.raises(HubError, match="valid Python"):
        install(_entry(bad), tmp_path, data=bad)
    with pytest.raises(HubError, match="built-in"):
        install(_entry(data, pid="pocsag"), tmp_path, data=data, builtin_ids=("pocsag",))


def _zip(files: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    return buf.getvalue()


def test_install_zip_package_and_refuse_unsafe_archives(tmp_path):
    ok = _zip({"peakx/__init__.py": "from .plugin import Peak\n", "peakx/plugin.py": PLUGIN_V1})
    path = install(_entry(ok, "https://example.org/peakx.zip"), tmp_path, data=ok)
    assert (path / "plugin.py").exists()
    for files in ({"../evil.py": "x"}, {"peakx/__init__.py": "", "other/__init__.py": ""},
                  {"peakx/__init__.py": "", "peakx/run.exe": "MZ"}, {"peakx/plugin.py": ""}):
        data = _zip(files)
        with pytest.raises(HubError):
            install(_entry(data, "https://example.org/peakx.zip"), tmp_path / "x", data=data)
    assert not (tmp_path / "evil.py").exists()


def test_fetch_refuses_plain_http():
    from sdrscanner.plugins.hub import fetch
    with pytest.raises(HubError, match="https"):
        fetch("http://example.org/index.json", 1000)


def _run(pm, pid, x):
    from sdrscanner.selftest import _runner
    return _runner(pm, pm.get(pid))(x)


def test_hot_reload_picks_up_an_edited_file(tmp_path):
    folder = tmp_path / "plugins"
    folder.mkdir()
    (folder / "peakx.py").write_text(PLUGIN_V1)
    pm = PluginManager(PluginStore(persist=False), user_dir=folder, recordings_dir=lambda: tmp_path)
    pm.discover()
    pm.set_enabled("peakx", True)
    assert _run(pm, "peakx", np.full(4800, 0.5, np.float32))[0]["v"] == 1
    (folder / "peakx.py").write_text(PLUGIN_V2)
    assert pm.reload("peakx") is None
    assert _run(pm, "peakx", np.full(4800, 0.5, np.float32))[0]["v"] == 2
    (folder / "peakx.py").write_text("raise SystemError('oops')")
    assert "oops" in pm.reload("peakx")                    # broken edit: the old version keeps running
    assert pm.get("peakx").enabled
    # The plugins that come with the program are folders too (plugins/<name>), so they can be edited and
    # reloaded like any other; they stay the program's own (on by default, not isolated).
    lp = pm.get("pocsag")
    old_cls = lp.cls
    assert lp.bundled and lp.enabled and pm.reload("pocsag") is None
    assert lp.cls is not old_cls and lp.enabled and lp.builtin
    assert pm.set_isolated("pocsag", True) is not None
    pm.shutdown()
    fixed = PluginManager(PluginStore(persist=False), builtins=[old_cls])
    fixed.discover()
    assert fixed.reload("pocsag") is not None              # a class handed in (not a folder) can't be reloaded
    fixed.shutdown()


def test_isolated_plugin_runs_in_its_own_process(tmp_path):
    folder = tmp_path / "plugins"
    folder.mkdir()
    (folder / "peakx.py").write_text(PLUGIN_V1)
    pm = PluginManager(PluginStore(persist=False), user_dir=folder, recordings_dir=lambda: tmp_path)
    pm.discover()
    assert pm.set_isolated("pocsag", True) is not None      # only plugin-folder plugins
    pm.set_enabled("peakx", True)
    assert pm.set_isolated("peakx", True) is None
    inst = pm.get("peakx").instance
    assert type(inst).__name__ == "IsolatedProxy" and inst.alive
    rows = _run(pm, "peakx", np.full(4800, 0.25, np.float32))
    assert rows and rows[0]["peak"] == 0.25
    pm.shutdown()
    assert not inst.alive
