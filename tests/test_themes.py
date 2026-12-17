"""Themes (whole-program designs, each with a light and a dark version), the Appearance (light / dark /
high contrast) and the fonts of each kind of text."""

import pytest

pytest.importorskip("PySide6.QtWidgets", reason="Qt libraries not available")

from PySide6.QtCore import QEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from sdrscanner.config import AppConfig, ChannelConfig  # noqa: E402
from sdrscanner.gui import palette, themes  # noqa: E402

DESIGNS = [k for k in themes.THEMES if k != "original"]


# conftest.py runs this file before the others: changing the theme restyles every widget that exists, and
# the other test files leave their windows behind (closed, not deleted), which made each theme change here
# take minutes at the end of the run.


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _reset_look(app):
    """Back to what the other test files expect: no style sheet, the dark palette and the system font."""
    from sdrscanner.gui.main_window import MainWindow
    app.setStyleSheet("")
    palette.apply(app, "dark")
    system = getattr(MainWindow, "_system_font", None)
    if system is not None:
        app.setFont(system)
        themes.set_current(themes.effective_fonts("original", {}), system.pointSizeF())


@pytest.fixture
def window(app):
    from sdrscanner.gui.main_window import MainWindow
    from sdrscanner.gui.view import ViewSettings
    made = []

    def make(cfg=None, **view):
        w = MainWindow(cfg or AppConfig(channels=[ChannelConfig(name="Fire", frequency=154.1e6)]),
                       view=ViewSettings(**view), persist_view=False)
        w._autosave = False
        made.append(w)
        return w
    yield make
    for w in made:
        w.engine.stop()
        w.close()
        w.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    _reset_look(app)


def test_bundled_fonts_load_with_their_licences(app):
    themes.load_fonts()
    have = themes.available_families()
    for fam in themes.bundled_families():
        assert fam in have, fam
        assert (themes.FONT_DIR / f"OFL-{fam.replace(' ', '')}.txt").is_file(), fam
    # None of the usual defaults of generated-looking UIs.
    assert not {"Inter", "Roboto", "JetBrains Mono", "Orbitron", "Space Grotesk"} & set(themes.bundled_families())


def test_menus_name_themes_and_appearances(window):
    w = window()
    menus = {a.text(): a.menu() for a in w.menuBar().actions() if a.menu()}
    view = {a.text(): a.menu() for a in menus["&View"].actions() if a.menu()}
    assert [a.text() for a in view["Theme"].actions()] == [t["label"] for t in themes.THEMES.values()]
    assert [a.text() for a in view["Appearance"].actions()] == ["Light", "Dark", "High contrast"]
    assert w.theme_actions["original"].isChecked() and w.appearance_actions["dark"].isChecked()


@pytest.mark.parametrize("key", DESIGNS)
def test_each_theme_has_a_light_and_a_dark_version(window, app, key):
    w = window()
    w.set_theme(key)
    looks = {}
    for mode in ("light", "dark"):
        w.set_appearance(mode)
        assert w.view.theme == key and w.view.appearance == mode and w.view.colormap == "theme"
        assert w.theme_actions[key].isChecked() and w.appearance_actions[mode].isChecked()
        assert palette.name() == f"{key}-{mode}" and palette.is_light() == (mode == "light")
        sheet = app.styleSheet()
        for part in ("QMenuBar", "QToolBar", "QTabBar::tab", "QPushButton", "QComboBox", "QSlider", "QCheckBox",
                     "QScrollBar", "QHeaderView", "QStatusBar", "QFrame#strip", "QToolTip", "QGroupBox"):
            assert part in sheet, part
        assert app.font().family() == themes.THEMES[key]["fonts"]["ui"]
        strip = next(iter(w.channel_list.strips.values()))
        assert themes.THEMES[key]["fonts"]["names"] in strip.name.text()
        assert themes.waterfall(key, mode) == themes.THEMES[key][mode]["waterfall"]
        looks[mode] = (sheet, dict(palette.tokens()))
    assert looks["light"][0] != looks["dark"][0] and looks["light"][1] != looks["dark"][1]


def test_changing_the_appearance_keeps_the_theme(window, app):
    """Picking Dark or Light used to switch back to the Original look, so a theme's colours and the
    light / dark setting fought each other."""
    w = window()
    w.set_theme("bakelite")
    w.set_appearance("light")
    light_sheet = app.styleSheet()
    w.set_appearance("dark")
    assert w.view.theme == "bakelite" and palette.name() == "bakelite-dark" and app.styleSheet() != light_sheet
    w.set_appearance("contrast")                 # high contrast: the classic colours; the theme's fonts stay
    assert w.view.theme == "bakelite" and palette.name() == "contrast"
    assert "QMenuBar" not in app.styleSheet() and '"Jost"' in app.styleSheet()
    assert themes.waterfall("bakelite", "contrast") is None
    w.set_appearance("light")
    assert palette.name() == "bakelite-light" and app.styleSheet() == light_sheet
    w.set_theme("original")
    assert palette.name() == "light" and app.styleSheet() == ""


def test_original_theme_keeps_the_classic_palettes(window, app):
    w = window()
    for mode in ("light", "dark", "contrast"):
        w.set_appearance(mode)
        assert palette.name() == mode and app.styleSheet() == ""


def test_fonts_for_each_kind_of_text(window, app):
    from sdrscanner.gui.fontsdialog import FontsDialog
    w = window()
    dlg = FontsDialog("logbook", {}, w)
    fam = dlg.family["logs"]
    assert fam.itemText(0) == "Theme's own (Courier Prime)"
    texts = [fam.itemText(i) for i in range(fam.count())]
    assert "Recommended:" in texts and "All fonts on this computer:" in texts
    rec = texts.index("Recommended:")
    assert not fam.model().item(rec).isEnabled()
    assert texts[rec + 1].strip() == "Alegreya Sans"          # the theme's own fonts come first
    dlg.family["numbers"].setCurrentIndex(dlg.family["numbers"].findData("Red Hat Mono"))
    dlg.scale["names"].setCurrentIndex(dlg.scale["names"].findData(1.25))
    assert dlg.result_fonts() == {"numbers": {"family": "Red Hat Mono", "scale": 1.0},
                                  "names": {"family": "", "scale": 1.25}}
    assert dlg.sample["numbers"].font().family() == "Red Hat Mono"
    w.set_theme("logbook")
    w.view.fonts = dlg.result_fonts()
    w._refresh_look()                                          # what OK does
    sheet = app.styleSheet()
    assert 'QStatusBar QLabel, QLabel#readout' in sheet and '"Red Hat Mono"' in sheet
    strip = next(iter(w.channel_list.strips.values()))
    assert "Red Hat Mono" in strip.name.text() and "font-size:" in strip.name.text()
    dlg.reset()
    assert dlg.result_fonts() == {}


def test_readouts_fit_their_font(window, app):
    from PySide6.QtGui import QFont
    from sdrscanner.gui.channels import Readout
    r = Readout("-150 dB")
    narrow = r.width()
    r.setFont(QFont("Courier Prime", 18))
    assert r.width() > narrow and r.width() >= r.fontMetrics().horizontalAdvance("-150 dB")


def test_status_message_hides_the_status_readouts(window):
    """The receiver readouts in the status bar could stay visible under a message and both were drawn."""
    w = window()
    w.show()
    w.statusBar().showMessage("Simulator started", 5000)
    assert not w.status_src.isVisible() and not w.status_plan.isVisible()
    w.status_src.show()                                         # whatever shows them meanwhile
    w.statusBar().showMessage("Another message", 5000)
    assert not w.status_src.isVisible()
    w.statusBar().clearMessage()
    assert w.status_src.isVisible() and w.status_plan.isVisible()


def test_settings_from_earlier_versions_are_moved_over(tmp_path):
    import json
    from sdrscanner.gui.view import ViewSettings
    p = tmp_path / "view.json"
    # 0.9.4: "theme" held light / dark / contrast and "appearance" the design (since renamed).
    p.write_text(json.dumps({"theme": "light", "appearance": "tidepool", "colormap": "appearance"}))
    v = ViewSettings.load(p)
    assert (v.appearance, v.theme, v.colormap) == ("light", "chartroom", "theme")
    p.write_text(json.dumps({"theme": "contrast"}))                     # before 0.9.4
    v = ViewSettings.load(p)
    assert (v.appearance, v.theme) == ("contrast", "original")
    p.write_text(json.dumps({"theme": "nope", "appearance": "sepia",
                             "fonts": {"ui": {"family": "Jost", "scale": 7}, "bogus": {"family": "x"}}}))
    v = ViewSettings.load(p)
    assert (v.appearance, v.theme) == ("dark", "original")
    assert v.fonts == {"ui": {"family": "Jost", "scale": 1.5}}
    ViewSettings(theme="signalbox", appearance="light", fonts={"numbers": {"family": "PT Mono", "scale": 0.9}}).save(p)
    v = ViewSettings.load(p)
    assert (v.theme, v.appearance) == ("signalbox", "light")
    assert v.fonts == {"numbers": {"family": "PT Mono", "scale": 0.9}}


def test_context_menus_are_deleted_after_use(window, app):
    """Each right-click left its menu behind for good, so every later theme change had more to restyle."""
    from PySide6.QtCore import QPoint, QPointF, Qt, QTimer
    from PySide6.QtWidgets import QMenu
    w = window()
    w.show()
    menus = lambda: len(w.findChildren(QMenu))                     # noqa: E731
    before = menus()
    closer = QTimer()                                              # dismisses each menu as it opens
    closer.timeout.connect(lambda: [m.close() for m in QApplication.topLevelWidgets()
                                    if isinstance(m, QMenu) and m.isVisible()])
    closer.start(20)
    w._strip_menu(next(iter(w.channel_list.strips)), QPoint(5, 5))
    w._log_menu(QPoint(5, 5))
    closer.stop()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert menus() == before

    class RightClick:
        def __init__(self, at):
            self.at = at

        def scenePos(self):
            return self.at

        def screenPos(self):
            return QPointF(20, 20)

        def button(self):
            return Qt.RightButton

        def double(self):
            return False

        def accept(self):
            pass

    vb = w.spectrum.spec_plot.getViewBox()
    w.spectrum._on_click(RightClick(vb.sceneBoundingRect().center()))
    opened = [m for m in w.spectrum.findChildren(QMenu) if m.isVisible()]
    assert len(opened) == 1 and menus() == before + 1
    opened[0].close()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert menus() == before
