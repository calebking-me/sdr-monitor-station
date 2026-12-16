"""Appearances (whole-program looks) and the fonts of each kind of text."""

import pytest

pytest.importorskip("PySide6.QtWidgets", reason="Qt libraries not available")

from PySide6.QtWidgets import QApplication  # noqa: E402

from sdrscanner.config import AppConfig, ChannelConfig  # noqa: E402
from sdrscanner.gui import appearance, theme  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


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
    app.setStyleSheet("")                       # other tests expect the classic look
    theme.apply(app, "dark")


def test_bundled_fonts_load(app):
    fams = appearance.load_fonts() or appearance.available_families()
    for f in ("Inter", "Inter Display", "JetBrains Mono", "Carlito", "DejaVu Sans", "DejaVu Sans Mono"):
        assert f in appearance.available_families(), f
    assert fams is not None
    assert all((appearance.FONT_DIR / f"LICENSE-{p}.txt").is_file()
               for p in ("fonts-inter", "fonts-jetbrains-mono", "fonts-crosextra-carlito", "fonts-dejavu-core"))


@pytest.mark.parametrize("key", [k for k in appearance.APPEARANCES if k != "original"])
def test_each_appearance_restyles_everything(window, app, key):
    w = window()
    w.set_appearance(key)
    a = appearance.APPEARANCES[key]
    assert w.view.appearance == key and w.view.colormap == "appearance"
    assert w.appearance_actions[key].isChecked()
    sheet = app.styleSheet()
    for part in ("QMenuBar", "QToolBar", "QTabBar::tab", "QPushButton", "QComboBox", "QSlider", "QCheckBox",
                 "QScrollBar", "QHeaderView", "QStatusBar", "QFrame#strip", "QToolTip", "QGroupBox"):
        assert part in sheet, part
    assert theme.tokens() is a["tokens"] and theme.is_light() == (key in ("meadow", "mission"))
    assert app.font().family() == a["fonts"]["ui"]
    strip = next(iter(w.channel_list.strips.values()))
    assert a["fonts"]["names"] in strip.name.text()
    lut = w.spectrum.wf_img.lut
    lut = lut(None) if callable(lut) else lut
    assert lut is not None


def test_theme_returns_to_the_original_look(window, app):
    w = window()
    w.set_appearance("arcade")
    w.set_theme("light")
    assert w.view.appearance == "original" and app.styleSheet() == "" and theme.name() == "light"
    assert w.appearance_actions["original"].isChecked()


def test_fonts_for_each_kind_of_text(window, app):
    from sdrscanner.gui.fontsdialog import FontsDialog
    w = window()
    dlg = FontsDialog("tidepool", {}, w)
    assert dlg.family["logs"].itemText(0) == "Appearance's own (JetBrains Mono)"
    dlg.family["numbers"].setCurrentIndex(dlg.family["numbers"].findData("JetBrains Mono"))
    dlg.scale["names"].setCurrentIndex(dlg.scale["names"].findData(1.25))
    assert dlg.result_fonts() == {"numbers": {"family": "JetBrains Mono", "scale": 1.0},
                                  "names": {"family": "", "scale": 1.25}}
    assert dlg.sample["numbers"].font().family() == "JetBrains Mono"
    w.view.fonts = dlg.result_fonts()
    w.set_theme("dark", keep_appearance=True)               # what OK does
    sheet = app.styleSheet()
    assert 'QStatusBar QLabel, QLabel#readout' in sheet and '"JetBrains Mono"' in sheet
    strip = next(iter(w.channel_list.strips.values()))
    assert "JetBrains Mono" in strip.name.text() and "font-size:" in strip.name.text()
    dlg.reset()
    assert dlg.result_fonts() == {}


def test_view_settings_keep_only_valid_looks(tmp_path):
    import json
    from sdrscanner.gui.view import ViewSettings
    p = tmp_path / "view.json"
    p.write_text(json.dumps({"appearance": "nope", "colormap": "appearance",
                             "fonts": {"ui": {"family": "Inter", "scale": 7}, "bogus": {"family": "x"},
                                       "logs": "junk"}}))
    v = ViewSettings.load(p)
    assert v.appearance == "original" and v.colormap == "appearance"
    assert v.fonts == {"ui": {"family": "Inter", "scale": 1.5}}
    v = ViewSettings(appearance="mica", fonts={"numbers": {"family": "Carlito", "scale": 0.9}})
    v.save(p)
    assert ViewSettings.load(p).appearance == "mica"
    assert ViewSettings.load(p).fonts == {"numbers": {"family": "Carlito", "scale": 0.9}}
