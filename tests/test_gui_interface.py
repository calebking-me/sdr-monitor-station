"""Interface and accessibility (#47, #48), plus the new dialogs (trunking, receivers, hub, map, stats)."""

import pytest

pytest.importorskip("PySide6.QtWidgets", reason="Qt libraries not available")

from PySide6.QtWidgets import QApplication  # noqa: E402

from sdrscanner.config import AppConfig, ChannelConfig, RadioConfig, load_profile, save_profile  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(app):
    from sdrscanner.gui.main_window import MainWindow
    from sdrscanner.gui.view import ViewSettings
    made = []

    def make(cfg=None, **view):
        w = MainWindow(cfg or AppConfig(), view=ViewSettings(**view), persist_view=False)
        w._autosave = False
        made.append(w)
        return w
    yield make
    for w in made:
        w.close()
        w.deleteLater()
    app.processEvents()


def test_s_units():
    from sdrscanner.gui.channels import s_units
    assert s_units(-50, -50) == "S9" and s_units(-38, -50) == "S9+12" and s_units(-62, -50) == "S7"
    assert s_units(-150, -50) == "S0"


def test_view_validation_of_new_fields():
    from sdrscanner.gui.view import ViewSettings
    v = ViewSettings(appearance="contrast", text_scale=9, language="../../x", smeter_s9=50).validate()
    assert v.appearance == "contrast" and v.text_scale == 2.0 and v.language == "" and v.smeter_s9 == 0.0
    assert ViewSettings(language="de_DE").validate().language == "de_DE"


def test_bookmarks_saved_and_cleaned(tmp_path):
    cfg = AppConfig()
    cfg.bookmarks = [[146.52e6, "Calling", "FM"]]
    save_profile(cfg, tmp_path / "p.json")
    assert load_profile(tmp_path / "p.json").bookmarks == [[146520000, "Calling", "FM"]]
    bad = AppConfig.from_dict({"bookmarks": [[1, "too low"], ["x", "y"], [7.1e6, "\x1b[31mred", "XYZ"], "junk"]})
    assert bad.bookmarks == [[7100000, "[31mred", ""]] or bad.bookmarks[0][0] == 7100000


def test_window_contrast_text_scale_smeter_and_bookmarks(window, app):
    from sdrscanner.gui.channels import ChannelStrip
    cfg = AppConfig(channels=[ChannelConfig(name="Fire", frequency=154.1e6)])
    cfg.bookmarks = [[146.52e6, "Calling", ""]]
    w = window(cfg)
    base = w._base_point_size
    w.set_appearance("contrast")
    w.set_text_scale(1.5)
    assert abs(app.font().pointSizeF() - base * 1.5) < 0.6
    w.set_smeter(True)
    assert ChannelStrip.smeter_s9 == w.view.smeter_s9
    strip = next(iter(w.channel_list.strips.values()))
    assert strip.accessibleName() == "Channel Fire"
    assert len(w.spectrum._bookmark_items) == 2
    w.goto_bookmark(cfg.bookmarks[0])            # not running: shows a hint, no crash
    w.set_text_scale(1.0)
    w.set_smeter(False)
    assert ChannelStrip.smeter_s9 is None


def test_pop_out_panel_and_back(window, app):
    w = window()
    n = w.tabs.count()
    w.tabs.setCurrentWidget(w.stats_panel)
    w.pop_out_tab()
    assert w.tabs.count() == n - 1
    from PySide6.QtWidgets import QDockWidget
    docks = w.findChildren(QDockWidget)
    assert docks
    docks[0].close()
    app.processEvents()
    app.processEvents()
    assert w.tabs.count() == n


def test_trunking_tabs_and_receiver_dialogs(app):
    from sdrscanner.gui.trunking import ReceiversDialog
    from sdrscanner.gui.trunkpages import TrunkEdit, TrunkTabs
    from sdrscanner.trunking import Talkgroup, TrunkLibrary, TrunkSettings
    d = ReceiversDialog([RadioConfig(device_index=1)])
    d._add()
    d.host.setText("10.0.0.2")
    out = d.result_receivers()
    assert len(out) == 2 and out[1].tcp_host == "10.0.0.2"
    lib = TrunkLibrary.single("p25", [Talkgroup(9, name="Local"), Talkgroup(77, unknown=True)])
    tabs = TrunkTabs(TrunkEdit("p25", lib, TrunkSettings()), ("talkgroups", "sites", "following"))
    assert [name for name, _ in tabs.pages] == ["Systems", "Talkgroups", "Sites", "Following"]
    t = tabs.talkgroups
    t.only_unknown.setChecked(True)
    assert t.table.rowCount() == 1
    t.only_unknown.setChecked(False)
    t.table.item(0, 1).setText("Local 9")
    tabs.following.maxf.setValue(2)
    edit = tabs.commit()
    assert edit.library.find_talkgroup("p25", 9).name == "Local 9" and edit.settings.max_follows == 2


def test_map_and_stats_panels(app, tmp_path):
    from sdrscanner.datalog import DataLog
    from sdrscanner.events import EventBus
    from sdrscanner.gui.mapview import MapPanel, tile_bounds, tile_range
    from sdrscanner.gui.stats import StatsPanel
    pos = [{"id": "A1B2C3", "lat": 40.7, "lon": -74.0, "label": "TEST1", "kind": "aircraft", "time": 0,
            "track": [(40.6, -74.1, 0), (40.7, -74.0, 1)]}]
    m = MapPanel(lambda: pos, lambda: False, lambda: True, tmp_path, "test")
    m.refresh(1)
    assert len(m._labels) == 1 and len(m._tracks) == 1
    z, tiles = tile_range(-74.1, -73.9, 49.0, 49.3, 800)
    assert 1 <= z <= 17 and tiles
    lon0, lon1, top, bottom = tile_bounds(z, *tiles[0])
    assert lon0 < lon1 and bottom < top
    bus = EventBus()
    db = DataLog(tmp_path / "s.sqlite")
    db.attach(bus)
    import time
    bus.publish("activity", {"channel_id": "c", "name": "Fire", "start": time.time() - 5, "end": time.time(),
                             "duration": 5.0, "peak_db": -30})
    db.flush()
    s = StatsPanel(lambda: db)
    s.refresh()
    assert s.chan.rowCount() == 1
    db.close()


def test_hub_dialog_builds(app):
    from sdrscanner.gui.hub import HubDialog
    from sdrscanner.plugins.manager import PluginManager, PluginStore
    pm = PluginManager(PluginStore(persist=False))
    d = HubDialog(pm)
    assert d.url.text() == ""


def test_every_tab_paints(window, app, tmp_path, capfd):
    """Each panel tab is drawn with real data, as at start-up when it was the last tab open.

    (A widget attribute called `metric` once hid QWidget.metric(), which Qt calls while painting:
    an error on Linux and a crash on Windows, only when the Statistics tab was showing.)"""
    import time
    w = window(AppConfig(channels=[ChannelConfig(name="Fire", frequency=154.1e6)]))
    w.services.open_log(tmp_path)
    w.engine.bus.publish("activity", {"channel_id": "c", "name": "Fire", "start": time.time() - 5,
                                      "end": time.time(), "duration": 5.0, "peak_db": -30})
    w.services.datalog.flush()
    w.resize(1100, 800)
    w.show()
    errors = []
    import sys
    old = sys.unraisablehook
    sys.unraisablehook = lambda u: errors.append(u)
    try:
        for i in range(w.tabs.count()):
            w.tabs.setCurrentIndex(i)
            for _ in range(3):
                app.processEvents()
            assert not w.grab().isNull()
            assert not w.tabs.currentWidget().grab().isNull()
    finally:
        sys.unraisablehook = old
    assert not errors, errors
    assert "Error calling Python override" not in capfd.readouterr().err
