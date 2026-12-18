"""GUI tests for plugins: the Plugins menu and dialog, decoder tabs, settings forms and channel decoders."""

import csv
import textwrap

import pytest

pytest.importorskip("PySide6.QtWidgets", reason="Qt libraries not available")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from sdrscanner.config import AppConfig, ChannelConfig  # noqa: E402
from sdrscanner.plugins.manager import PluginManager, PluginStore, bundled_plugin_classes  # noqa: E402

BUILTIN_PLUGINS = bundled_plugin_classes()
BUILTIN_IDS = {c.id for c in BUILTIN_PLUGINS}
PocsagPlugin = next(c for c in BUILTIN_PLUGINS if c.id == "pocsag")


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(app):
    from sdrscanner.gui.main_window import MainWindow
    from sdrscanner.gui.view import ViewSettings
    made = []

    def make(cfg=None, view_hidden=None, **kw):
        w = MainWindow(cfg or AppConfig(), view=ViewSettings(hidden_columns=dict(view_hidden or {})),
                       persist_view=False, **kw)
        w._autosave = False
        made.append(w)
        return w
    yield make
    for w in made:
        w.engine.stop()
        w.close()


def tab_names(win):
    return [win.tabs.tabText(i) for i in range(win.tabs.count())]


def menu_texts(win, title):
    for a in win.menuBar().actions():
        if a.text().replace("&", "") == title:
            return [x.text().replace("&", "") for x in a.menu().actions() if x.text()]
    return None


def test_menu_and_a_tab_per_builtin_decoder(window):
    win = window()
    assert menu_texts(win, "Plugins") == ["Plugins…", "Open plugin folder"]
    names = tab_names(win)
    for name in [c.name for c in BUILTIN_PLUGINS if c.columns or c.id == "snr"]:
        assert name in names
    assert names.index("POCSAG") > names.index("Messages")          # after the program's own tabs
    assert {lp.id for lp in win.plugins.enabled_plugins()} == BUILTIN_IDS


def test_plugins_dialog_turns_a_plugin_off_and_on(window):
    from sdrscanner.gui.plugins import PluginsDialog
    win = window()
    dlg = PluginsDialog(win.plugins, win.open_plugin_folder, win)
    dlg.pluginsChanged.connect(win._plugins_changed)
    rows = {dlg.table.item(r, 1).text(): r for r in range(dlg.table.rowCount())}
    assert set(rows) == {c.name for c in BUILTIN_PLUGINS}
    assert dlg.table.item(rows["POCSAG"], 3).text() == "built-in"
    assert dlg.table.item(rows["POCSAG"], 4).text() == "on"
    assert not dlg.problems.isVisibleTo(dlg)

    dlg.table.item(rows["POCSAG"], 0).setCheckState(Qt.Unchecked)
    assert not win.plugins.get("pocsag").enabled
    assert "POCSAG" not in tab_names(win)
    assert dlg.table.item(rows["POCSAG"], 4).text() == "off"
    dlg.table.selectRow(rows["POCSAG"])
    assert "pager messages" in dlg.about.text() and dlg.settings_btn.isEnabled()

    dlg.table.item(rows["POCSAG"], 0).setCheckState(Qt.Checked)
    assert win.plugins.get("pocsag").enabled
    assert tab_names(win).count("POCSAG") == 1
    dlg.close()


def test_channel_dialog_and_menu_attach_decoders(window):
    from sdrscanner.gui.channels import ChannelDialog
    ch = ChannelConfig(name="Pager", frequency=152.84e6, decoders=["someone_elses"])
    win = window(AppConfig(channels=[ch]))
    cid = win.config.channels[0].id
    dlg = ChannelDialog(win.config.channels[0], win, "Edit", win.config.groups, win._decoder_choices())
    items = {dlg.decoders.item(i).data(Qt.UserRole): dlg.decoders.item(i) for i in range(dlg.decoders.count())}
    assert set(items) == BUILTIN_IDS
    assert "FM channels" in items["pocsag"].text() and "FM channels" not in items["cw"].text()
    items["pocsag"].setCheckState(Qt.Checked)
    dlg.apply()
    # A plugin that isn't installed here stays attached (the profile may come from another PC).
    assert win.config.channels[0].decoders == ["someone_elses", "pocsag"]

    win.set_decoder([cid], "cw", True)
    assert win.config.channels[0].decoders == ["someone_elses", "pocsag", "cw"]
    strip = win.channel_list.strips[cid]
    win.channel_list.refresh_all()
    assert "⌁ someone_elses, POCSAG, Morse (CW)" in strip.name.text()     # an unknown plugin shows its id
    win.set_decoder([cid], "pocsag", False)
    win.set_decoder([cid], "someone_elses", False)
    assert win.config.channels[0].decoders == ["cw"]


def test_record_table_updates_filters_and_exports(app, tmp_path):
    from sdrscanner.gui.plugins import RecordTable
    t = RecordTable((("time", "Time"), ("to", "To"), ("message", "Message"), ("duration", "Duration")))
    t.add_records([{"time": "12:00:00", "to": 100, "message": "first", "duration": 0.5, "_key": "call1"},
                   {"time": "12:00:01", "to": 200, "message": "=HYPERLINK(\"x\")", "alert": True}])
    t.add_records([{"time": "12:00:00", "to": 100, "message": "first", "duration": 2.25, "_key": "call1"}])
    assert [r["to"] for r in t.rows()] == [200, 100]                 # newest first; the call was updated in place
    assert t.table.rowCount() == 2 and t.table.item(1, 3).text() == "2.25"
    assert t.table.item(0, 0).font().bold() and not t.table.item(1, 0).font().bold()
    t.filter.setText("first")
    assert t.table.isRowHidden(0) and not t.table.isRowHidden(1)
    assert t.count.text() == "1 of 2"
    t.filter.setText("")
    assert t.count.text() == "2"

    path = tmp_path / "out.csv"
    assert t.export_csv(str(path)) == 2
    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.reader(f))
    assert rows[0] == ["Time", "To", "Message", "Duration"]
    assert rows[1] == ["12:00:00", "100", "first", "2.25"]           # oldest first in the file
    assert rows[2][2].startswith("'=")                               # no formulas for spreadsheets
    t.clear()
    assert t.rows() == [] and t.table.rowCount() == 0


def test_plugin_settings_form(app):
    from sdrscanner.gui.plugins import PluginSettingsDialog
    dlg = PluginSettingsDialog("POCSAG settings", PocsagPlugin.settings,
                               {"alert_capcodes": "1234567", "csv": True, "format": "numeric"})
    v = dlg.values()
    assert v["alert_capcodes"] == "1234567" and v["csv"] is True and v["format"] == "numeric"
    dlg.widgets["alert_keywords"].setText("fire, smoke")
    dlg.widgets["csv"].setChecked(False)
    v = dlg.values()
    assert v["alert_keywords"] == "fire, smoke" and v["csv"] is False
    dlg.restore_defaults()
    assert dlg.values() == {s.key: s.default for s in PocsagPlugin.settings}


def test_plugin_settings_text_is_shown_as_written(app):
    """Help text and setting names are shown exactly as the plugin wrote them: an apostrophe was shown
    as &#x27; (escaped for HTML, then displayed as plain text), and nothing in them is read as HTML."""
    from PySide6.QtWidgets import QLabel
    from sdrscanner.gui.plugins import PluginSettingsDialog
    from sdrscanner.plugins.api import Setting
    help_text = "Encrypted calls can't be heard. <b>Not bold</b> & \"quoted\""
    dlg = PluginSettingsDialog("Test", (Setting("x", "Name <i>here</i> & there's", "text", "", help_text),), {})
    labels = {lb.text(): lb for lb in dlg.findChildren(QLabel)}
    assert help_text in labels and "Name <i>here</i> & there's" in labels
    assert labels[help_text].textFormat() == Qt.PlainText
    assert labels["Name <i>here</i> & there's"].textFormat() == Qt.PlainText
    assert not any("&#x27;" in t or "&amp;" in t for t in labels)
    from sdrscanner.plugins.manager import bundled_plugin_classes
    p25 = next(c for c in bundled_plugin_classes() if c.id == "p25")
    dlg = PluginSettingsDialog("P25", p25.settings, {})
    assert any(lb.text().startswith("Encrypted calls can't be heard.") for lb in dlg.findChildren(QLabel))


def test_plugin_settings_folder_and_button(app, monkeypatch, tmp_path):
    """API 4: a folder setting has Browse...; a setting's button runs the plugin's function, which may fill
    in the setting; if the plugin's code fails, the user is told and the dialog stays as it was."""
    from PySide6.QtWidgets import QFileDialog, QMessageBox
    from sdrscanner.gui.plugins import FolderField, PluginSettingsDialog
    from sdrscanner.plugins.api import Setting
    calls = []

    def fetch(parent, value):
        calls.append(value)
        if value == "boom":
            raise RuntimeError("no network")
        return f'  "{tmp_path / "fetched"}"  '
    settings = (Setting("model", "Model", "folder", "", "Where the model is", button=("Download…", fetch)),
                Setting("name", "Name", "text", "x"))
    dlg = PluginSettingsDialog("Test settings", settings, {"model": str(tmp_path / "gone" / "deeper")})
    field = dlg.widgets["model"]
    assert isinstance(field, FolderField) and field.text() == str(tmp_path / "gone" / "deeper")
    starts = []
    monkeypatch.setattr(QFileDialog, "getExistingDirectory",
                        lambda parent, title, start: starts.append((title, start)) or str(tmp_path / "picked"))
    field.browse_button.click()
    assert starts == [("Model", str(tmp_path))]                    # opens at the nearest folder that exists
    assert dlg.values()["model"] == str(tmp_path / "picked")
    dlg.buttons["model"].click()
    assert calls == [str(tmp_path / "picked")] and dlg.values()["model"] == str(tmp_path / "fetched")
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda parent, title, text: warned.append(text))
    field.setText("boom")
    dlg.buttons["model"].click()
    assert warned and "no network" in warned[0] and dlg.values()["model"] == "boom"
    dlg.restore_defaults()
    assert dlg.values() == {"model": "", "name": "x"}


def test_decoder_table_columns_plugin_and_user_choice(app, tmp_path):
    """API 5: the plugin limits the columns for its settings; the user hides more from the titles' menu;
    Export CSV writes the columns on screen."""
    from sdrscanner.gui.plugins import RecordTable
    t = RecordTable((("a", "A"), ("b", "B"), ("c", "C"), ("d", "D")))
    t.add_records([{"a": 1, "b": 2, "c": 3, "d": 4}])
    hidden = lambda: [k for i, (k, _) in enumerate(t.columns) if t.table.isColumnHidden(i)]    # noqa: E731
    t.set_visible_columns(["a", "b", "c", "nope"])
    assert hidden() == ["d"] and t.offered_keys() == ["a", "b", "c"]
    seen = []
    t.columnsChanged.connect(seen.append)
    menu = t.column_menu()
    acts = {a.text(): a for a in menu.actions() if a.isCheckable()}
    assert list(acts) == ["A", "B", "C"] and all(a.isChecked() for a in acts.values())
    acts["B"].trigger()                                              # untick B
    assert hidden() == ["b", "d"] and seen[-1] == ["b"]
    t._toggle_column("a", False)
    t._toggle_column("c", False)                                     # the last column on screen stays
    assert t.visible_keys() == ["c"] and seen[-1] == ["a", "b"]
    path = tmp_path / "out.csv"
    assert t.export_csv(str(path)) == 1
    assert path.read_text(encoding="utf-8-sig").splitlines() == ["C", "3"]
    t._show_all_columns()
    assert hidden() == ["d"] and seen[-1] == []
    t.set_visible_columns(None)
    assert hidden() == []


def test_p25_advanced_mode_columns_in_the_window(window):
    from sdrscanner.gui.view import ViewSettings
    win = window()
    tab = win._plugin_tabs["p25"]
    col = {k: i for i, (k, _) in enumerate(tab.columns)}
    assert tab.table.isColumnHidden(col["event"]) and tab.table.isColumnHidden(col["encryption"])
    assert not tab.table.isColumnHidden(col["talkgroup"])
    win.plugins.set_settings("p25", {"advanced": True})
    win._apply_plugin_view("p25")
    assert not tab.table.isColumnHidden(col["event"]) and not tab.table.isColumnHidden(col["encryption"])
    win.plugins.set_settings("p25", {"advanced": True, "show_details": False})
    win._apply_plugin_view("p25")
    assert not tab.table.isColumnHidden(col["event"]) and tab.table.isColumnHidden(col["encryption"])
    tab._toggle_column("site", False)                                # the user's choice is kept in view.json
    assert win.view.hidden_columns == {"p25": ["site"]}
    v = ViewSettings(hidden_columns={"p25": ["site", 5, "x" * 200], "": ["a"], "dmr": "slot"}).validate()
    assert v.hidden_columns == {"p25": ["site"]}
    win2 = window(view_hidden={"p25": ["site"]})
    tab2 = win2._plugin_tabs["p25"]
    assert tab2.table.isColumnHidden(col["site"])


def test_decoder_records_and_alerts_reach_the_window(window):
    win = window()
    win.config.alert_popup = False
    win.config.alert_sound = False
    host = win.plugins.get("pocsag").host
    host.publish({"time": "12:00:00", "channel": "Pager", "capcode": 1234567, "message": "STRUCTURE FIRE",
                  "alert": True})
    host.alert("Capcode 1234567 on Pager: STRUCTURE FIRE")
    host.message("CSV file cannot be written")
    win._poll_plugins()
    table = win._plugin_tabs["pocsag"]
    assert [r["capcode"] for r in table.rows()] == [1234567]
    text = win.messages.toPlainText()
    assert "Alert: POCSAG: Capcode 1234567 on Pager: STRUCTURE FIRE" in text
    assert "POCSAG: CSV file cannot be written" in text
    assert "STRUCTURE FIRE" in win.statusBar().currentMessage()


def test_user_plugin_with_its_own_panel(window, tmp_path):
    (tmp_path / "hello.py").write_text(textwrap.dedent('''
        from PySide6.QtWidgets import QLabel
        from sdrscanner.plugins import Plugin

        class Panel(QLabel):
            def add_records(self, records):
                self.setText(" ".join(r["word"] for r in records))

        class Hello(Plugin):
            id = "hello"
            name = "Hello"
            def create_panel(self, parent=None):
                return Panel("waiting", parent)

        class Broken(Plugin):
            id = "broken"
            name = "Broken"
            columns = (("word", "Word"),)
            def create_panel(self, parent=None):
                raise RuntimeError("no panel today")
    '''))
    pm = PluginManager(PluginStore(persist=False), user_dir=tmp_path, recordings_dir=lambda: tmp_path)
    pm.discover()
    assert not pm.problems
    assert not pm.get("hello").enabled                               # a user plugin starts off
    pm.set_enabled("hello", True)
    pm.set_enabled("broken", True)
    win = window(plugins=pm)
    assert "Hello" in tab_names(win) and "Broken" in tab_names(win)
    assert "no panel today" in win.messages.toPlainText()           # ... and it got a plain table instead
    pm.get("hello").host.publish({"word": "hi"})
    pm.get("broken").host.publish({"word": "there"})
    win._poll_plugins()
    assert win._plugin_tabs["hello"].text() == "hi"
    assert win._plugin_tabs["broken"].rows() == [{"word": "there"}]
    from sdrscanner.gui.channels import ChannelStrip
    assert ChannelStrip.decoder_name("hello") == "Hello"


def test_doubtful_characters_are_marked_and_drawn(app):
    from sdrscanner.gui.plugins import DOUBTFUL_TIP, MARKS_ROLE, RecordTable, clean_marks
    t = RecordTable((("capcode", "Capcode"), ("message", "Message")))
    t.resize(500, 200)
    t.add_records([{"capcode": "???????", "message": "MEDICAL: 67 YOF", "_marks": {
        "message": [(9, 11), [10, 14], ("x", 1), (40, 50)], "capcode": [(0, 7)], "bogus": [(0, 1)]}},
        {"capcode": "1234567", "message": "clean", "_marks": "not a dict"}])
    item = t.table.item(1, 1)                                  # the first record is the bottom row
    assert item.data(MARKS_ROLE) == [(9, 14)] and item.toolTip() == DOUBTFUL_TIP
    assert t.table.item(1, 0).data(MARKS_ROLE) == [(0, 7)]
    assert t.table.item(0, 1).data(MARKS_ROLE) is None and not t.table.item(0, 1).toolTip()
    assert clean_marks([(5, 2), (-3, 2), (1, 99)], 10) == [(0, 10)]
    t.show()
    assert not t.grab().isNull()                               # the delegate paints (marks, then wrap)
    t.set_word_wrap(True)
    assert t.table.wordWrap() and not t.grab().isNull()


def test_word_wrap_follows_each_plugins_setting(window):
    win = window()
    pocsag, dmr = win._plugin_tabs["pocsag"], win._plugin_tabs["dmr"]
    assert pocsag.table.wordWrap() and win._plugin_tabs["cw"].table.wordWrap() and not dmr.table.wordWrap()
    values = win.plugins.settings_of("pocsag")
    win.plugins.set_settings("pocsag", {**values, "word_wrap": False})
    win._apply_plugin_view("pocsag")
    assert not pocsag.table.wordWrap()
    long = "A LONG PAGER MESSAGE " * 12
    pocsag.add_records([{"time": "12:00:00", "message": long, "_marks": {"message": [(0, 6)]}}])
    one_line = pocsag.table.rowHeight(0)
    win.plugins.set_settings("pocsag", {**values, "word_wrap": True})
    win._apply_plugin_view("pocsag")
    assert pocsag.table.wordWrap() and pocsag.table.rowHeight(0) > one_line


def test_settings_dialog_scrolls_and_signals(window):
    from PySide6.QtWidgets import QScrollArea

    from sdrscanner.gui.plugins import PluginsDialog, PluginSettingsDialog
    dlg = PluginSettingsDialog("POCSAG settings", PocsagPlugin.settings,
                               {s.key: s.default for s in PocsagPlugin.settings})
    assert dlg.findChild(QScrollArea) is not None
    assert set(dlg.values()) == {s.key for s in PocsagPlugin.settings}
    win = window()
    plugins_dlg = PluginsDialog(win.plugins, win.open_plugin_folder, win)
    seen = []
    plugins_dlg.settingsChanged.connect(seen.append)
    plugins_dlg.settingsChanged.emit("pocsag")
    assert seen == ["pocsag"]


# ---------------------------------------------------------------------------- trunking tabs (system configurations)
RR_TALKGROUPS = ("DEC\tHEX\tMode\tAlpha Tag\tDescription\tTag\n"
                 "Statewide Law Enforcement\n"
                 "17500\t445c\tD\tTHP D7 Disp\tHighway Patrol\tLaw Dispatch\n"
                 "17402\t43fa\tDE\tTBI Ops\tTBI\tLaw Tac\n"
                 "52261\tcc25\tTE\tEMA 7\tDistrict 7 EMA\tEmergency Ops\n")
RR_SITES = ("RFSS\tSite\tName\tCounty\tFreqs\n"
            "1 (1)\t010 (A)\tKnoxville Simulcast\tKnox\t851.0125c\t851.2625\n"
            "1 (1)\t028 (1C)\tMorristown\tHamblen\t769.40625c\t770.15625\n")


def _settings_dialog(win, pid):
    from sdrscanner.gui.plugins import PluginsDialog
    d = PluginsDialog(win.plugins, lambda: None, win, trunk=(win._trunk_edit, win._apply_trunk_edit))
    lp = win.plugins.get(pid)
    return d, lp, d.settings_dialog(lp)


def test_talkgroups_and_trunking_left_the_radio_menu(window):
    assert not any("Talkgroups" in t for t in menu_texts(window(), "Radio"))


def test_trunking_plugins_have_talkgroup_site_and_system_tabs(window):
    win = window()
    tabs = {}
    for pid in ("p25", "nxdn", "dmr", "pocsag"):
        _d, _lp, dlg = _settings_dialog(win, pid)
        tabs[pid] = [dlg.tabs.tabText(i) for i in range(dlg.tabs.count())] if dlg.tabs is not None else None
    assert tabs["p25"] == ["Settings", "Systems", "Talkgroups", "Sites", "Following"]
    assert tabs["nxdn"] == ["Settings", "Systems", "Talkgroups", "Channel plans", "Following"]
    assert tabs["dmr"] == ["Settings", "Systems", "Talkgroups", "Following"]
    assert tabs["pocsag"] is None                                     # no trunking: just its settings form


def test_p25_systems_talkgroups_bulk_edit_export_and_sites(window, monkeypatch, tmp_path):
    from sdrscanner.gui import trunkpages
    from sdrscanner.trunking import TalkgroupDB
    reports = []
    monkeypatch.setattr(trunkpages, "_report", lambda parent, title, text, problems: reports.append(text))
    win = window()
    d, lp, dlg = _settings_dialog(win, "p25")
    tabs = dlg.trunk_tabs
    tacn = tabs.systems.new("TACN")                                    # its own talkgroup list and site list
    city = tabs.systems.new("City")
    assert [s.name for s in tabs.edit.library.systems_of("p25")] == ["TACN", "City"]
    assert tabs.systems.table.rowCount() == 2
    page = tabs.talkgroups
    page.bar.select(tacn.talkgroups)
    page.paste(RR_TALKGROUPS)
    assert reports[-1].startswith("Imported 3 talkgroup(s) into 'TACN'") and page.table.rowCount() == 3
    # Several talkgroups edited at once: only what is ticked changes.
    page.select([17402, 52261])
    bulk = page.edit_selected(run=False)
    assert bulk.windowTitle() == "Edit 2 talkgroups" and bulk.flags["lockout"].currentText() == "No"
    bulk.priority.setValue(2)                                          # changing a value ticks it
    bulk.fields.tick("record")
    bulk.flags["record"].setCurrentIndex(bulk.flags["record"].findData(True))
    bulk._ok()
    page.apply_edit(bulk)
    db = page.groups()
    assert [db.get(t).priority for t in (17500, 17402, 52261)] == [5, 2, 2]
    assert [db.get(t).record for t in (17500, 17402, 52261)] == [False, True, True]
    assert db.get(17402).name == "TBI Ops" and db.get(17402).encrypted         # the rest as it was
    assert page.selected() == [17402, 52261]
    # One talkgroup: its number and name too.
    page.select([17500])
    one = page.edit_selected(run=False)
    one.number.setText("17501")
    one.name.setText("THP District 7")
    one._ok()
    page.apply_edit(one)
    assert db.get(17500) is None and db.get(17501).name == "THP District 7"
    page._menu(page.table.visualRect(page.table.model().index(0, 0)).center())     # right-click: lock out
    acts = {a.text(): a for a in page._last_menu.actions()}
    acts["Lock out"].trigger()
    assert db.get(17501).lockout and page.selected() == [17501]
    page._last_menu.close()
    # Export the list, import it into another: the same talkgroups.
    path = page.export_csv(str(tmp_path / "tacn.csv"))
    back = TalkgroupDB()
    assert back.import_csv((tmp_path / "tacn.csv").read_text(encoding="utf-8-sig"))[0] == 3 and path
    assert back.get(17501).lockout and back.get(52261).record and back.get(17402).priority == 2
    # Sites: paste, edit two at once, export, and add their control channels.
    sites = tabs.sites
    sites.bar.select(tacn.sites)
    sites.paste(RR_SITES, system="TACN", sysid=0x2A5)
    assert sites.table.rowCount() == 2 and sites.table.item(0, 1).text() == "2A5"
    sites.select_rows([0, 1])
    se = sites.edit_selected(run=False)
    assert se.windowTitle() == "Edit 2 sites"
    se.county.setText("East TN")
    se.fields.tick("county")
    se._ok()
    sites.apply_edit(se, [0, 1])
    assert [x.county for x in sites.sites().sites] == ["East TN", "East TN"]
    assert [x.name for x in sites.sites().sites] == ["Knoxville Simulcast", "Morristown"]
    sites.export_csv(str(tmp_path / "sites.csv"))
    assert "Knoxville Simulcast" in (tmp_path / "sites.csv").read_text(encoding="utf-8-sig")
    assert sites.add_control(quiet=True) == 2
    # The City system shares TACN's talkgroups; OK applies everything.
    tabs.systems.table.cellWidget(1, 2).setCurrentIndex(tabs.systems.table.cellWidget(1, 2).findData(tacn.talkgroups))
    assert city.talkgroups == tacn.talkgroups
    d.apply_settings(lp, dlg)
    lib = win.config.trunk_systems
    assert [s.name for s in lib.systems_of("p25")] == ["TACN", "City"]
    assert win.plugins.lookup_fn("talkgroup", 17501, "p25")["name"] == "THP District 7"
    assert win.plugins.lookup_fn("system", {"frequency": 769.40625e6}, "p25")["name"] == "TACN"
    added = [c for c in win.config.channels if c.decoders == ["p25"]]
    assert sorted(round(c.frequency) for c in added) == [769_406_250, 851_012_500]


def test_nxdn_channel_plan_pasted_from_radioreference(window, monkeypatch):
    from sdrscanner.gui import trunkpages
    monkeypatch.setattr(trunkpages, "_report", lambda *a: None)
    win = window()
    d, lp, dlg = _settings_dialog(win, "nxdn")
    plans = dlg.trunk_tabs.sites
    # No list or system yet: pasting makes the list, and a system configuration that uses it.
    plans.paste("453.400c\t452.4375\t453.125\t453.475\t461.7875\t462.1375\t463.2625\t463.2875\t464.150",
                system="TN HSD 7", name="Clarksville West", site=14)
    assert plans.table.rowCount() == 1
    assert plans.table.item(0, 4).text() == "453.40000"
    assert plans.table.item(0, 5).text().startswith("1=453.40000c, 2=452.43750, 3=453.12500")
    plans.select_rows([0])
    one = plans.edit_selected(run=False)
    one.freqs.setPlainText(one.freqs.toPlainText().replace("9=464.15000", "12=464.15000"))
    one._ok()
    plans.apply_edit(one, [0])
    assert plans.sites().sites[0].channels()[12] == 464_150_000.0
    assert plans.add_control(quiet=True) == 1
    (conf,) = dlg.trunk_tabs.edit.library.systems_of("nxdn")
    assert conf.name == "TN HSD 7" and conf.sites == plans.bar.current().id and conf.enabled
    assert dlg.trunk_tabs.systems.table.rowCount() == 1
    # Talkgroups pasted next go into a new list, which the system without one uses.
    dlg.trunk_tabs.talkgroups.paste(RR_TALKGROUPS)
    tl = dlg.trunk_tabs.talkgroups.bar.current()
    assert conf.talkgroups == tl.id
    assert dlg.trunk_tabs.systems.table.cellWidget(0, 2).currentData() == tl.id
    # Another system: its own new lists, or one of the existing ones chosen in the table.
    other = dlg.trunk_tabs.systems.new("District 7 (second)")
    assert other.talkgroups not in ("", tl.id) and other.sites not in ("", conf.sites)
    combo = dlg.trunk_tabs.systems.table.cellWidget(1, 2)
    combo.setCurrentIndex(combo.findData(tl.id))
    assert other.talkgroups == tl.id
    d.apply_settings(lp, dlg)
    assert win.plugins.lookup_fn("talkgroup", {"tg": 17500, "system": conf.id}, "nxdn")["name"] == "THP D7 Disp"
    site = win.plugins.lookup_fn("site", {"frequency": 453.4e6}, "nxdn")
    assert site["name"] == "Clarksville West" and site["channels"][2] == 452_437_500.0
    cc = [c for c in win.config.channels if c.decoders == ["nxdn"]]
    assert len(cc) == 1 and round(cc[0].frequency) == 453_400_000 and cc[0].name == "TN HSD 7 Clarksville West CC"


def test_plugin_status_lines_show_at_the_top_of_its_tab(window):
    win = window()
    pm = win.plugins
    panel = win._plugin_tabs["nxdn"]
    assert panel.status.isHidden()                                   # nothing to say: no space taken
    pm.get("nxdn").host.status("cc", "CC (453.4000 MHz): NXDN48 control channel, system 123 site 45")
    pm.get("nxdn").host.status("voice", "Voice: calls are followed but not heard. <b>Set</b> DSD-FME")
    win._poll_plugins()
    assert not panel.status.isHidden()
    assert panel.status.text() == ("CC (453.4000 MHz): NXDN48 control channel, system 123 site 45\n"
                                   "Voice: calls are followed but not heard. <b>Set</b> DSD-FME")   # as written
    pm.get("nxdn").host.status("voice", "")
    pm.get("nxdn").host.status("cc", "CC (453.4000 MHz): NXDN48 control channel, RAN 9")      # replaced
    win._poll_plugins()
    assert panel.status.text() == "CC (453.4000 MHz): NXDN48 control channel, RAN 9"
    for i in range(40):                                              # a plugin can't flood the tab
        pm.get("nxdn").host.status(f"k{i}", "x\x00y" * 300)
    seq, lines = pm.status_of("nxdn")
    assert len(lines) == 24 and all(len(t) <= 400 and "\x00" not in t for t in lines)
    pm.set_enabled("nxdn", False)                                    # turned off: its lines go
    assert pm.status_of("nxdn")[1] == []
