"""Plugin framework: loading, settings, isolation, data flow and audio."""

from __future__ import annotations

import json
import time

import numpy as np
import pytest

from sdrscanner.channel_io import export_channels_csv, import_channels_csv
from sdrscanner.config import AppConfig, ChannelConfig, clean_decoders
from sdrscanner.plugins.api import ChannelBlock, Plugin, Setting, valid_plugin_class
from sdrscanner.plugins.manager import (
    MAX_ERRORS, PluginManager, PluginStore, bundled_plugin_classes, bundled_plugin_dir,
)

BUILTIN_PLUGINS = bundled_plugin_classes()      # the plugins that come with the program (plugins/<name>)

USER_PLUGIN = '''
import numpy as np
from sdrscanner.plugins.api import Plugin, Setting

class LevelMeter(Plugin):
    id = "level_meter"
    name = "Level meter"
    columns = (("channel", "Channel"), ("rms", "RMS"))
    settings = (Setting("factor", "Factor", "float", 1.0, minimum=0, maximum=10),)

    def process(self, block):
        rms = float(np.sqrt(np.mean(np.asarray(block.samples, dtype=np.float64) ** 2)))
        self.host.publish({"channel": block.channel_name, "rms": rms * self.host.setting("factor"),
                           "start": block.start})

    def settings_changed(self):
        self.host.message("factor is now %g" % self.host.setting("factor"))
'''


def wait_until(cond, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return cond()


def block_feed(pm, cfg, n=2640, value=0.5, open_=True, continuous=True):
    x = np.full(n, value, dtype=np.float32)
    pm.feed(cfg, x, x, time.time(), -40.0, open_, continuous)


@pytest.fixture
def manager(tmp_path):
    made = []

    def make(files=None, builtins=None, store=None):
        d = tmp_path / "plugins"
        d.mkdir(exist_ok=True)
        for name, text in (files or {}).items():
            (d / name).write_text(text, encoding="utf-8")
        pm = PluginManager(store or PluginStore(tmp_path / "plugins.json"), user_dir=d,
                           recordings_dir=lambda: tmp_path / "rec", builtins=builtins)
        pm.discover()
        made.append(pm)
        return pm
    yield make
    for pm in made:
        pm.shutdown()


def test_builtin_plugins_are_valid_and_on_by_default(manager):
    for cls in BUILTIN_PLUGINS:
        assert valid_plugin_class(cls) is None, cls
    pm = manager()
    assert {lp.id for lp in pm.plugins()} == {c.id for c in BUILTIN_PLUGINS} >= {"pocsag", "cw", "dmr", "acars"}
    assert all(lp.enabled and lp.builtin for lp in pm.plugins())


def test_plugins_load_from_several_folders(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    (a / "one.py").write_text(USER_PLUGIN, encoding="utf-8")
    (b / "two.py").write_text(USER_PLUGIN.replace("level_meter", "level2").replace("LevelMeter", "Level2"),
                              encoding="utf-8")
    pm = PluginManager(PluginStore(persist=False), user_dirs=[a, b], builtins=[],
                       recordings_dir=lambda: tmp_path / "rec")
    pm.discover()
    assert {lp.id for lp in pm.plugins()} == {"level_meter", "level2"}
    assert pm.user_dir == a                       # the first folder is the writable one
    pm.shutdown()


def test_plugin_search_dirs_includes_the_env_path(tmp_path, monkeypatch):
    from sdrscanner.plugins.manager import plugin_search_dirs
    monkeypatch.setenv("SDRSCANNER_PLUGIN_PATH", f"{tmp_path / 'x'}{__import__('os').pathsep}{tmp_path / 'y'}")
    dirs = plugin_search_dirs()
    assert (tmp_path / "x") in dirs and (tmp_path / "y") in dirs
    assert len(dirs) == len(set(dirs))            # de-duplicated


def test_user_plugin_is_loaded_fed_and_configured(manager, tmp_path):
    pm = manager({"level.py": USER_PLUGIN}, builtins=[])
    lp = pm.get("level_meter")
    assert lp is not None and lp.enabled is False          # user plugins start off
    assert lp.source.endswith("level.py") and not lp.builtin
    pm.set_enabled("level_meter", True)
    cfg = ChannelConfig(name="Ch", decoders=["level_meter"])
    block_feed(pm, cfg, value=0.5)
    block_feed(pm, cfg, value=0.5)
    recs = []
    assert wait_until(lambda: recs.extend(pm.take_records("level_meter")) or len(recs) >= 2)
    assert recs[0]["channel"] == "Ch" and recs[0]["rms"] == pytest.approx(0.5)
    assert [r["start"] for r in recs] == [0, 2640]          # stream positions follow each other
    pm.set_settings("level_meter", {"factor": 3})
    assert wait_until(lambda: any("factor is now 3" in m for m in pm.take_messages()))
    block_feed(pm, cfg, value=0.5, continuous=False)
    recs = []
    assert wait_until(lambda: recs.extend(pm.take_records("level_meter")) or recs)
    assert recs[0]["rms"] == pytest.approx(1.5)
    assert recs[0]["start"] > 2 * 2640                       # a gap is visible to the plugin
    # Saved per user, with the setting cleaned to its type.
    saved = json.loads((tmp_path / "plugins.json").read_text())
    assert saved["plugins"]["level_meter"] == {"enabled": True, "settings": {"factor": 3.0}}


def test_plugin_files_that_fail_are_reported_not_fatal(manager):
    files = {
        "broken.py": "def oops(:\n",
        "raises.py": "raise RuntimeError('no thanks')\n",
        "empty.py": "x = 1\n",
        "bad_id.py": "from sdrscanner.plugins.api import Plugin\nclass P(Plugin):\n    id = 'Bad Id'\n    name = 'x'\n",
        "dup.py": "from sdrscanner.plugins.api import Plugin\nclass P(Plugin):\n    id = 'pocsag'\n    name = 'Mine'\n",
        "good.py": USER_PLUGIN,
    }
    pm = manager(files)
    problems = {p.source.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]: p.error for p in pm.problems}
    assert "SyntaxError" in problems["broken.py"]
    assert "no thanks" in problems["raises.py"]
    assert "no Plugin subclass" in problems["empty.py"]
    assert "invalid id" in problems["bad_id.py"]
    assert "already used" in problems["dup.py"]
    assert pm.get("pocsag").builtin and pm.get("level_meter") is not None


class Exploding(Plugin):
    id = "exploding"
    name = "Exploding"

    def process(self, block):
        raise ValueError("boom")


class Counting(Plugin):
    id = "counting"
    name = "Counting"

    def __init__(self, host):
        super().__init__(host)
        self.n = 0
        self.removed = []

    def process(self, block):
        self.n += 1

    def channel_removed(self, channel_id):
        self.removed.append(channel_id)


def test_a_failing_plugin_is_isolated_and_turned_off(manager):
    pm = manager(builtins=[Exploding, Counting])
    cfg = ChannelConfig(decoders=["exploding", "counting"])
    for _ in range(MAX_ERRORS + 5):
        block_feed(pm, cfg)
        time.sleep(0.002)
    assert wait_until(lambda: not pm.get("exploding").enabled)
    assert "turned off after" in pm.get("exploding").error
    msgs = pm.take_messages()
    assert sum("Exploding error: ValueError: boom" in m for m in msgs) == 1    # reported once
    assert wait_until(lambda: pm.get("counting").instance.n == MAX_ERRORS + 5)  # the other one ran on


def test_plugins_only_get_channels_they_are_attached_to_and_hear_about_removals(manager):
    pm = manager(builtins=[Counting])
    attached = ChannelConfig(name="A", decoders=["counting"])
    other = ChannelConfig(name="B")
    am = ChannelConfig(name="C", mode="AM", decoders=["counting", "unknown_plugin"])
    for cfg in (attached, other, am):
        block_feed(pm, cfg)
    inst = pm.get("counting").instance
    assert wait_until(lambda: inst.n == 2)
    assert pm.needs(other) == (False, False) and pm.needs(attached) == (False, True)
    pm.channels_now({am.id})
    assert wait_until(lambda: inst.removed == [attached.id])
    pm.set_enabled("counting", False)
    assert pm.attached(attached) == []


def test_slow_plugins_drop_old_blocks_instead_of_blocking(manager):
    class Slow(Plugin):
        id = "slow"
        name = "Slow"

        def process(self, block):
            time.sleep(0.05)

    pm = manager(builtins=[Slow])
    cfg = ChannelConfig(decoders=["slow"])
    t0 = time.perf_counter()
    for _ in range(200):
        block_feed(pm, cfg)
    assert time.perf_counter() - t0 < 1.0                     # feeding never waits for the plugin
    assert pm.get("slow").dropped > 100


def test_plugin_audio_replaces_the_channel_with_a_buffer(manager):
    class Voice(Plugin):
        id = "voice"
        name = "Voice"
        replaces_audio = True
        on = True

        def wants_audio_for(self, channel_id):
            return self.on

    pm = manager(builtins=[Voice])
    cfg = ChannelConfig(decoders=["voice"])
    assert pm.replaces_audio(cfg)
    assert pm.take_audio(cfg.id, 768) is None                 # nothing yet
    pm.get("voice").host.play(cfg.id, np.ones(400, dtype=np.float32), 8000)     # 50 ms at 8 kHz
    assert pm.take_audio(cfg.id, 768) is None                 # buffering until 0.12 s is there
    pm.get("voice").host.play(cfg.id, np.ones(800, dtype=np.float32), 8000)
    a = pm.take_audio(cfg.id, 768)
    assert a is not None and len(a) == 768 and np.allclose(a, 1.0)          # resampled to 48 kHz
    pm.get("voice").instance.on = False
    assert not pm.replaces_audio(cfg)
    assert pm.take_audio(cfg.id, 768) is None                 # late audio is dropped, not played later


def test_settings_are_cleaned_and_stored_per_user_only(tmp_path):
    s = Setting("n", "N", "int", 5, minimum=0, maximum=10)
    assert s.clean("7") == 7 and s.clean(99) == 10
    with pytest.raises(ValueError):
        s.clean(float("nan"))
    with pytest.raises(ValueError):
        Setting("c", "C", "choice", "a", choices=(("a", "A"),)).clean("b")
    assert Setting("t", "T").clean("ab\x00c\n" + "x" * 600) == ("abc" + "x" * 600)[:500]
    assert Setting("b", "B", "bool", False).clean("yes") is True
    path = tmp_path / "plugins.json"
    path.write_text(json.dumps({"plugins": {"dmr": {"enabled": "yes", "settings": {"decoder": ["rm", "-rf"],
                                                                                    "mute": False}},
                                            "Bad Id": {"enabled": True}}}))
    store = PluginStore(path)
    assert store.settings("dmr") == {"mute": False} and store.enabled("dmr", True) is True
    assert "Bad Id" not in store.data


def test_profiles_can_attach_decoders_but_not_configure_them(tmp_path):
    """A shared profile names plugins for channels; it can't set a plugin's command or files."""
    profile = {"channels": [{"name": "DMR", "frequency": 446.1e6, "decoders": ["dmr", "dmr", "Bad Id", 7],
                             "decoder": "rm -rf /", "plugins": {"dmr": {"decoder": "evil"}}}],
               "plugins": {"dmr": {"settings": {"decoder": "evil"}}}}
    cfg = AppConfig.from_dict(profile)
    ch = cfg.channels[0]
    assert ch.decoders == ["dmr"]
    assert "evil" not in json.dumps(cfg.to_dict()) and "rm -rf" not in json.dumps(cfg.to_dict())
    pm = PluginManager(PluginStore(persist=False))
    pm.discover()
    try:
        assert pm.settings_of("dmr")["decoder"] == ""
    finally:
        pm.shutdown()


def test_clean_decoders_and_csv_round_trip(tmp_path):
    assert clean_decoders("pocsag| dmr;cw ,POCSAG") == ["pocsag", "dmr", "cw"]
    assert clean_decoders(["x" * 40, "ok_1", None]) == ["ok_1"]
    assert len(clean_decoders([f"p{i}" for i in range(20)])) == 8
    chans = [ChannelConfig(name="Pager", frequency=152.0075e6, decoders=["pocsag"]),
             ChannelConfig(name="Rpt", frequency=446.1e6, decoders=["dmr", "cw"])]
    path = tmp_path / "ch.csv"
    export_channels_csv(chans, path)
    res = import_channels_csv(path)
    assert [c.decoders for c in res.channels] == [["pocsag"], ["dmr", "cw"]]
    copy = chans[1].copy()
    copy.decoders.append("x1")
    assert chans[1].decoders == ["dmr", "cw"]                 # copies don't share the list


def test_channel_block_start_and_manager_positions(manager):
    pm = manager(builtins=[Counting])
    cfg = ChannelConfig(decoders=["counting"])
    seen = []
    pm.get("counting").instance.process = lambda b: seen.append((b.start, len(b.samples), b.rate,
                                                                b.squelch_open, b.mode))
    block_feed(pm, cfg, n=100)
    block_feed(pm, cfg, n=50, open_=False)
    block_feed(pm, cfg, n=10, continuous=False)
    assert wait_until(lambda: len(seen) == 3)
    assert seen[0] == (0, 100, 48000, True, "FM") and seen[1][:2] == (100, 50) and seen[1][3] is False
    assert seen[2][0] > 150 and isinstance(seen[0][0], int)
    assert ChannelBlock.__dataclass_fields__["start"].default == 0


def test_the_readme_example_plugin_works(manager):
    """The example in README.md, run as a user's plugin file exactly as printed there."""
    from pathlib import Path
    readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
    blocks = [b.split("```", 1)[0] for b in readme.split("```python\n")[1:]]
    example = [b for b in blocks if "class LevelLog(Plugin)" in b]
    assert len(example) == 1
    pm = manager({"level_log.py": example[0]}, builtins=[])
    assert not pm.problems and not pm.get("level_log").enabled
    pm.set_enabled("level_log", True)
    pm.set_settings("level_log", {"alert_db": -30.0})
    cfg = ChannelConfig(name="Tower", frequency=118.3e6, mode="AM", decoders=["level_log"])
    t0 = 1_700_000_000.0
    x = np.zeros(2640, np.float32)
    for i, (rssi, open_) in enumerate([(-80, False), (-45, True), (-25, True), (-40, True), (-80, False),
                                       (-50, True), (-50, False)]):
        pm.feed(cfg, None, x, t0 + i * 0.055, rssi, open_)
    assert wait_until(lambda: len(pm._records.get("level_log", ())) >= 2)
    rows = pm.take_records("level_log")
    assert [(r["channel"], r["seconds"], r["peak"], r["alert"]) for r in rows] == [
        ("Tower", 0.2, -25.0, True), ("Tower", 0.1, -50.0, False)]
    assert pm.take_alerts() == [("Level log", "Tower: -25 dBFS")]


# ---------------------------------------------------------------------------- packaging plugins separately

BUILTIN_DIR = bundled_plugin_dir()
PACKAGES = sorted(p.name for p in BUILTIN_DIR.iterdir() if (p / "__init__.py").is_file())


def test_plugins_come_as_folders_in_the_plugins_folder():
    """Every plugin that comes with the program is its own folder in plugins/ (its own project: code, README,
    tests), and the program has no plugin code of its own left."""
    import sdrscanner.plugins as pkg
    from pathlib import Path
    assert BUILTIN_DIR == Path(__file__).resolve().parents[1] / "plugins"
    assert len(PACKAGES) >= 19 and {"p25", "pocsag", "dmr", "adsb"} <= set(PACKAGES)
    assert not (Path(pkg.__file__).parent / "builtin").exists()
    for name in PACKAGES:
        folder = BUILTIN_DIR / name
        assert (folder / "README.md").is_file(), name
        assert (folder / "tests" / "conftest.py").is_file(), name
        assert list((folder / "tests").glob("test_*.py")), name
    assert sorted(c.__module__.split(".")[0] for c in BUILTIN_PLUGINS) == \
        sorted("sdrscanner_plugin_" + n for n in PACKAGES)


def test_builtin_plugins_use_only_the_public_plugin_api():
    """Each plugin that comes with the program is a package that imports nothing of the program but
    sdrscanner.plugins(.api / .toolkit), so it can be moved out and distributed on its own (its tests may
    use the rest of the program)."""
    import ast
    import sys as _sys
    # numpy, scipy and PySide6 ship with the program; the speech recognisers are optional imports the
    # transcription plugin loads lazily and copes without.
    allowed_third_party = {"numpy", "scipy", "PySide6", "faster_whisper", "vosk"}
    for name in PACKAGES:
        for path in (BUILTIN_DIR / name).glob("*.py"):           # the plugin itself, not its tests/
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.level:
                    assert node.level == 1, f"{path.name}: relative import leaves the package"
                    continue
                names = ([a.name for a in node.names] if isinstance(node, ast.Import)
                         else [node.module] if isinstance(node, ast.ImportFrom) else [])
                for full in names:
                    top = full.split(".")[0]
                    if top == "sdrscanner":
                        assert full in ("sdrscanner.plugins", "sdrscanner.plugins.api", "sdrscanner.plugins.toolkit"), \
                            f"{path.name}: {full}"
                    else:
                        assert top in _sys.stdlib_module_names or top in allowed_third_party, f"{path.name}: {full}"


@pytest.mark.parametrize("name", PACKAGES)
def test_each_builtin_works_as_a_plugin_folder(manager, tmp_path, name):
    """Copied into the user plugin folder (as a separately distributed plugin would be), it loads, starts
    and passes its own self-test - with the built-in copy not loaded at all."""
    import shutil
    from sdrscanner.selftest import _runner
    shutil.copytree(BUILTIN_DIR / name, tmp_path / "plugins" / name,
                    ignore=shutil.ignore_patterns("__pycache__", "tests"))
    pm = manager(builtins=[])
    assert not pm.problems
    lp = pm.get(name)
    assert lp is not None and not lp.builtin and not lp.enabled
    assert lp.cls.__module__.startswith("sdrscanner_user_plugin_")
    pm.set_enabled(name, True)
    assert lp.cls.self_test(_runner(pm, lp))


def test_installed_packages_are_found_through_entry_points(manager, monkeypatch):
    import importlib.metadata as md

    class Dist:
        name, version = "sdrscanner-hello", "1.2"

    class EntryPoint:
        def __init__(self, value, obj):
            self.value, self._obj, self.dist = value, obj, Dist()

        def load(self):
            if isinstance(self._obj, Exception):
                raise self._obj
            return self._obj

    class Hello(Plugin):
        id = "hello_pkg"
        name = "Hello"

    eps = [EntryPoint("hello:Hello", Hello), EntryPoint("broken:Plugin", ImportError("no module named broken"))]
    monkeypatch.setattr(md, "entry_points", lambda group=None: eps if group == "sdrscanner.plugins" else [])
    pm = manager(builtins=[])
    assert pm.get("hello_pkg") is None                           # only when asked to (the real app does)
    pm = PluginManager(PluginStore(persist=False), builtins=[], entry_points=True)
    pm.discover()
    lp = pm.get("hello_pkg")
    assert lp is not None and lp.source == "package sdrscanner-hello 1.2" and not lp.enabled
    assert [p.source for p in pm.problems] == ["package sdrscanner-hello 1.2"]
    assert "no module named broken" in pm.problems[0].error


def test_plugins_needing_a_newer_api_are_refused(manager):
    from sdrscanner.plugins.api import API_VERSION
    pm = manager({"future.py": USER_PLUGIN.replace('name = "Level meter"',
                                                   f'name = "Level meter"\n    api_version = {API_VERSION + 1}')},
                 builtins=[])
    assert pm.get("level_meter") is None
    assert "needs plugin API version" in pm.problems[0].error


def test_blocks_carry_the_discriminator_scale_of_the_channel(manager):
    pm = manager({"level.py": USER_PLUGIN.replace('"start": block.start}', '"start": block.start, '
                                                  '"dev": block.deviation_hz}')}, builtins=[])
    pm.set_enabled("level_meter", True)
    for bw in (12_500.0, 25_000.0):
        cfg = ChannelConfig(name=f"bw{bw}", frequency=150e6, bandwidth=bw, decoders=["level_meter"])
        block_feed(pm, cfg)
    assert pm.wait_idle("level_meter")
    assert sorted(r["dev"] for r in pm.take_records("level_meter")) == [2500.0, 5000.0]


def test_what_was_queued_before_a_stop_is_still_handled(manager):
    """Stopping the plugins (closing the program, a receiver stopping) dropped whatever was still queued,
    such as a channel's end, so a plugin could miss finishing its last transmission (e.g. logging a call)."""
    class Slow(Plugin):
        id = "slowend"
        name = "Slow end"
        api_version = 3
        seen: list = []

        def process(self, block):
            time.sleep(0.01)
            Slow.seen.append("block")

        def channel_removed(self, cid):
            Slow.seen.append(("removed", cid))

    pm = manager(builtins=[Slow])
    assert pm.get("slowend").enabled
    cfg = ChannelConfig(name="A", frequency=150e6, decoders=["slowend"])
    for _ in range(20):
        pm.feed(cfg, None, np.zeros(2640, np.float32), 0.0, -40.0, True)
    pm.channels_now(set())
    pm.shutdown()                                     # straight away, with blocks still queued
    assert Slow.seen.count("block") == 20 and Slow.seen[-1] == ("removed", cfg.id)
