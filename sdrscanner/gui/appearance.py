"""Appearances: whole-program looks (colours, shapes and fonts of every control), and font choices.

"Original" is the program's classic look, with the Dark / Light / High contrast themes. The others are
complete designs: colour tokens for the custom-painted parts (spectrum, waterfall, meters, timeline), a
Qt style sheet for every standard control, a waterfall colour scale and default fonts.

Fonts can be chosen for four kinds of text (FONT_ROLES); "" keeps the appearance's own choice. The fonts the
appearances use ship with the program (gui/fonts, SIL Open Font License / Bitstream Vera licence).
"""

from __future__ import annotations

import os
from pathlib import Path
from PySide6.QtGui import QFont, QFontDatabase

from . import theme

FONT_DIR = Path(__file__).resolve().parent / "fonts"

FONT_ROLES = (
    ("ui", "Interface", "Menus, buttons, labels, dialogs"),
    ("names", "Channel names", "Channel names in the channel list and the timeline"),
    ("numbers", "Numbers and readouts", "Frequencies, levels, the status bar and other readouts"),
    ("logs", "Logs and decoder text", "Messages, the activity log, decoder tables and other lists"),
)
ROLE_KEYS = tuple(k for k, _, _ in FONT_ROLES)
FONT_SCALES = (0.8, 0.9, 1.0, 1.1, 1.25, 1.5)

_loaded = False


def load_fonts() -> list[str]:
    """Register the bundled fonts with Qt (once). Returns their family names."""
    global _loaded
    from PySide6.QtGui import QGuiApplication
    if QGuiApplication.instance() is None:         # Qt can't load fonts before the application exists
        return []
    families: list[str] = []
    if FONT_DIR.is_dir():
        for f in sorted(FONT_DIR.iterdir()):
            if f.suffix.lower() in (".ttf", ".otf"):
                if _loaded:
                    continue
                i = QFontDatabase.addApplicationFont(str(f))
                if i >= 0:
                    families += QFontDatabase.applicationFontFamilies(i)
    _loaded = True
    return sorted(set(families))


def available_families() -> list[str]:
    load_fonts()
    return sorted(set(QFontDatabase.families()))


# ------------------------------------------------------------------------------------------ the appearances
def _tokens(**t) -> dict:
    base = dict(theme.THEMES["dark"])
    base.update(t)
    return base


APPEARANCES: dict[str, dict] = {
    "original": dict(label="Original", blurb="The classic look, with the Dark / Light / High contrast themes",
                     fonts=dict(ui="", names="", numbers="", logs="")),
    # Tonal surfaces, pill shapes and big soft corners (Material-3-inspired), dark teal.
    "tidepool": dict(
        label="Tidepool", blurb="Dark teal, tonal surfaces, pill-shaped controls",
        fonts=dict(ui="Inter", names="Inter", numbers="Inter", logs="JetBrains Mono"),
        waterfall=["#071012", "#0d3b40", "#1d7f7a", "#6ff0e0", "#e8fffb"],
        tokens=_tokens(
            window="#0f1b1d", base="#132326", alt="#182b2e", text="#dcecee", muted="#8fb0b4", button="#1d3236",
            highlight="#5ad1c4", highlight_text="#00201d", disabled="#5d7477",
            plot_bg="#0b1517", plot_fg="#a8c7ca", curve="#6ff0e0", peak="#ffb59e", center_line="#cfe8ea",
            meter_bg="#0e1c1f", meter_idle="#2f6f72", meter_open="#6ff0a8", meter_text="#dcecee",
            meter_noise="#7d9a9d", meter_squelch="#ffb4ab", led_off="#24393c", led_edge="#0b1517",
            tl_bg="#0d181a", tl_alt="#112023", tl_grid="#244044", tl_text="#8fb0b4", tl_disabled="#4c6366",
            border="#2c4a4e", warn="#ffb59e", bad="#ffb4ab", good="#6ff0a8"),
        style=dict(
            font_size=9.5, bg="#0f1b1d", surface="#132326", surface2="#172a2d", text="#dcecee",
            muted="#8fb0b4", accent="#5ad1c4", on_accent="#00201d", accent_container="#1f4d4a",
            on_accent_container="#b8f5ec", hover="#22393c", border="#2c4a4e", disabled="#5d7477",
            radius=18, btn_radius=20, input_radius=12, tab_radius=16, check_radius=5, tabs="pill",
            menubar_bg="#0f1b1d", menubar_fg="#cfe5e7", menubar_hover="#1f3437", menubar_border="#0f1b1d",
            menubar_pad=4, toolbar_bg="#132326", toolbar_fg="#dcecee", toolbar_border="#0f1b1d", toolbar_pad=5,
            tool_bg="#1b3033", tool_border="none", button="#1f4d4a", button_fg="#b8f5ec", button_border="none",
            input_bg="#182b2e", groove=6, track="#24393c", handle="#5ad1c4", handle_size=18, pane_border="none",
            grid="#203a3d", header_bg="#132326", header_fg="#8fb0b4", header_rule="none", scroll=10,
            scroll_handle="#2c4a4e", status_bg="#0f1b1d", status_fg="#8fb0b4", splitter="#0f1b1d",
            tooltip_bg="#cfe8ea", tooltip_fg="#0f1b1d", strip_bg="#132326", strip_border="#132326")),
    # Light, flat, header-bar toolbar, generous spacing (GNOME-HIG-inspired).
    "meadow": dict(
        label="Meadow Morning", blurb="Light and calm: flat header bar, soft corners, forest green",
        fonts=dict(ui="DejaVu Sans", names="DejaVu Sans", numbers="DejaVu Sans", logs="DejaVu Sans Mono"),
        waterfall=["#fbfbfa", "#d5e8da", "#6fae86", "#2f6b47", "#10301d"],
        tokens=_tokens(
            window="#f6f5f4", base="#ffffff", alt="#f3f2f1", text="#2e3436", muted="#6b7071", button="#ebeae8",
            highlight="#3d8b5c", highlight_text="#ffffff", disabled="#a9adad",
            plot_bg="#fbfbfa", plot_fg="#4a5052", curve="#2a7f99", peak="#c75a14", center_line="#6b7071",
            meter_bg="#e9e8e6", meter_idle="#8fb8c9", meter_open="#3d8b5c", meter_text="#2e3436",
            meter_noise="#7a8082", meter_squelch="#c0392b", led_off="#d6d4d1", led_edge="#a9adad",
            tl_bg="#fbfbfa", tl_alt="#f3f2f1", tl_grid="#dedcd9", tl_text="#555b5d", tl_disabled="#a9adad",
            border="#d9d7d3", warn="#c75a14", bad="#c0392b", good="#3d8b5c"),
        style=dict(
            font_size=9, bg="#f6f5f4", surface="#ffffff", surface2="#f8f7f6", text="#2e3436",
            muted="#6b7071", accent="#3d8b5c", on_accent="#ffffff", accent_container="#dcefe2",
            on_accent_container="#1d4d30", hover="#e8e6e3", border="#dad8d4", disabled="#a9adad",
            radius=12, btn_radius=8, input_radius=8, tab_radius=8, check_radius=4, tabs="pill",
            menubar_bg="#ebe9e6", menubar_fg="#2e3436", menubar_hover="#dcdad6", menubar_border="#d6d3cf",
            menubar_pad=2, toolbar_bg="#ebe9e6", toolbar_fg="#2e3436", toolbar_border="#d6d3cf", toolbar_pad=4,
            tool_bg="transparent", tool_border="none", button="#e3e1de", button_fg="#2e3436", button_border="none",
            input_bg="#ffffff", groove=4, track="#d6d4d1", handle="#ffffff", handle_size=18,
            handle_border="1px solid #c4c1bd", pane_border="1px solid #dad8d4",
            grid="#eeeceb", header_bg="#f6f5f4", header_fg="#6b7071", header_rule="1px solid #dad8d4", scroll=8,
            scroll_handle="#c9c6c2", status_bg="#ebe9e6", status_fg="#555b5d", splitter="#dad8d4",
            tooltip_bg="#2e3436", tooltip_fg="#ffffff", button_weight=600, strip_bg="#ffffff",
            strip_border="#e2e0dc")),
    # Crisp light panels, navy top bar, compact square-ish shapes (AtlasKit-inspired).
    "mission": dict(
        label="Mission Control", blurb="Crisp white panels under a navy bar, compact and square",
        fonts=dict(ui="Carlito", names="Carlito", numbers="Carlito", logs="JetBrains Mono"),
        waterfall=["#ffffff", "#deebff", "#7fb0ff", "#1f5fd1", "#0b2559"],
        tokens=_tokens(
            window="#f4f5f7", base="#ffffff", alt="#fafbfc", text="#172b4d", muted="#5e6c84", button="#ebecf0",
            highlight="#1f5fd1", highlight_text="#ffffff", disabled="#a5adba",
            plot_bg="#ffffff", plot_fg="#42526e", curve="#1f5fd1", peak="#e2541d", center_line="#7a869a",
            meter_bg="#ebecf0", meter_idle="#8ab0f0", meter_open="#1f8a5c", meter_text="#172b4d",
            meter_noise="#7a869a", meter_squelch="#d1331b", led_off="#dfe1e6", led_edge="#a5adba",
            tl_bg="#ffffff", tl_alt="#f4f5f7", tl_grid="#dfe1e6", tl_text="#42526e", tl_disabled="#a5adba",
            border="#dfe1e6", warn="#e2541d", bad="#d1331b", good="#1f8a5c"),
        style=dict(
            font_size=10, bg="#f4f5f7", surface="#ffffff", surface2="#fafbfc", text="#172b4d",
            muted="#5e6c84", accent="#1f5fd1", on_accent="#ffffff", accent_container="#deebff",
            on_accent_container="#0b3a8c", hover="#ebecf0", border="#dfe1e6", disabled="#a5adba",
            radius=4, btn_radius=3, input_radius=3, tab_radius=3, check_radius=2, tabs="underline",
            menubar_bg="#0b2559", menubar_fg="#ffffff", menubar_hover="#1d3d7a", menubar_border="#0b2559",
            menubar_pad=3, toolbar_bg="#ffffff", toolbar_fg="#42526e", toolbar_border="#dfe1e6", toolbar_pad=4,
            tool_bg="transparent", tool_border="none", button="#ebecf0", button_fg="#42526e", button_border="none",
            input_bg="#fafbfc", groove=4, track="#dfe1e6", handle="#ffffff", handle_size=16,
            handle_border="2px solid #1f5fd1", pane_border="1px solid #dfe1e6",
            grid="#ebecf0", header_bg="#ffffff", header_fg="#5e6c84", header_rule="2px solid #dfe1e6", scroll=8,
            scroll_handle="#c1c7d0", status_bg="#ffffff", status_fg="#5e6c84", splitter="#dfe1e6",
            tooltip_bg="#172b4d", tooltip_fg="#ffffff", button_weight=600, strip_bg="#ffffff",
            strip_border="#dfe1e6")),
    # Layered dark greys, thin borders, accent underlines on fields and tabs (Windows-11-inspired).
    "mica": dict(
        label="Midnight Mica", blurb="Layered charcoal, thin outlines, sky-blue underlines",
        fonts=dict(ui="Inter Display", names="Inter Display", numbers="Inter", logs="JetBrains Mono"),
        waterfall=["#141414", "#1b2b3a", "#2f6fa3", "#5fb2f2", "#eef7ff"],
        tokens=_tokens(
            window="#202020", base="#2b2b2b", alt="#272727", text="#f3f3f3", muted="#b5b5b5", button="#2d2d2d",
            highlight="#5fb2f2", highlight_text="#0a1a26", disabled="#6e6e6e",
            plot_bg="#1b1b1b", plot_fg="#c8c8c8", curve="#5fb2f2", peak="#f2c35f", center_line="#e6e6e6",
            meter_bg="#1f1f1f", meter_idle="#3b6f99", meter_open="#6ccb5f", meter_text="#f3f3f3",
            meter_noise="#9a9a9a", meter_squelch="#ff8f8f", led_off="#3a3a3a", led_edge="#151515",
            tl_bg="#1c1c1c", tl_alt="#222222", tl_grid="#383838", tl_text="#b5b5b5", tl_disabled="#5e5e5e",
            border="#3d3d3d", warn="#f2c35f", bad="#ff8f8f", good="#6ccb5f"),
        style=dict(
            font_size=9.5, bg="#202020", surface="#2b2b2b", surface2="#292929", text="#f3f3f3",
            muted="#b5b5b5", accent="#5fb2f2", on_accent="#0a1a26", accent_container="#383838",
            on_accent_container="#ffffff", hover="#353535", border="#3d3d3d", disabled="#6e6e6e",
            radius=8, btn_radius=4, input_radius=4, tab_radius=4, check_radius=4, tabs="underline",
            underline_inputs=True,
            menubar_bg="#202020", menubar_fg="#f3f3f3", menubar_hover="#2d2d2d", menubar_border="#202020",
            menubar_pad=3, toolbar_bg="#202020", toolbar_fg="#f3f3f3", toolbar_border="#2d2d2d", toolbar_pad=4,
            tool_bg="#2d2d2d", tool_border="1px solid #3a3a3a", button="#2d2d2d", button_fg="#f3f3f3",
            button_border="1px solid #3d3d3d", input_bg="#2d2d2d", groove=4, track="#9a9a9a", handle="#5fb2f2",
            handle_size=16, handle_border="4px solid #454545", pane_border="1px solid #333333",
            grid="#333333", header_bg="#2b2b2b", header_fg="#b5b5b5", header_rule="1px solid #3a3a3a", scroll=6,
            scroll_handle="#5a5a5a", status_bg="#1c1c1c", status_fg="#b5b5b5", splitter="#1a1a1a",
            tooltip_bg="#2b2b2b", tooltip_fg="#f3f3f3", strip_bg="#272727", strip_border="#333333")),
    # Warm plum and tangerine, chunky rounded controls, monospaced readouts (a blend of all four).
    "arcade": dict(
        label="Sunset Arcade", blurb="Plum and tangerine, chunky rounded controls, monospaced readouts",
        fonts=dict(ui="Inter", names="Inter Display", numbers="JetBrains Mono", logs="JetBrains Mono"),
        waterfall=["#120b18", "#3b1a52", "#a8327a", "#ff8a3d", "#ffe9bf"],
        tokens=_tokens(
            window="#1c1424", base="#241a2e", alt="#2a1f35", text="#f6e9ff", muted="#bfa6cf", button="#33253f",
            highlight="#ff8a3d", highlight_text="#1c1424", disabled="#6d5a7a",
            plot_bg="#160f1c", plot_fg="#d9c2e6", curve="#ffb057", peak="#ff5fa2", center_line="#f6e9ff",
            meter_bg="#1a1221", meter_idle="#7a4fa8", meter_open="#ffb057", meter_text="#f6e9ff",
            meter_noise="#a891b8", meter_squelch="#ff5fa2", led_off="#3a2b47", led_edge="#110b16",
            tl_bg="#170f1d", tl_alt="#1d1424", tl_grid="#3b2c48", tl_text="#bfa6cf", tl_disabled="#5d4a6a",
            border="#45325a", warn="#ffb057", bad="#ff5fa2", good="#8ee6a0"),
        style=dict(
            font_size=9.5, bg="#1c1424", surface="#241a2e", surface2="#281d33", text="#f6e9ff",
            muted="#bfa6cf", accent="#ff8a3d", on_accent="#1c1424", accent_container="#4a2d5e",
            on_accent_container="#ffd9b8", hover="#33253f", border="#45325a", disabled="#6d5a7a",
            radius=14, btn_radius=10, input_radius=10, tab_radius=10, check_radius=6, tabs="box",
            menubar_bg="#2a1838", menubar_fg="#ffd9b8", menubar_hover="#3d2650", menubar_border="#ff8a3d",
            menubar_pad=3, toolbar_bg="#241a2e", toolbar_fg="#f6e9ff", toolbar_border="#45325a", toolbar_pad=5,
            tool_bg="#33253f", tool_border="2px solid #45325a", button="#ff8a3d", button_fg="#1c1424",
            button_border="2px solid #ffb057", input_bg="#1c1424", groove=8, track="#3b2c48", handle="#ffd9b8",
            handle_size=20, handle_border="3px solid #ff8a3d", pane_border="2px solid #45325a",
            grid="#33253f", header_bg="#2a1f35", header_fg="#ffb057", header_rule="2px solid #ff8a3d", scroll=12,
            scroll_handle="#5a4170", status_bg="#160f1c", status_fg="#bfa6cf", splitter="#160f1c",
            tooltip_bg="#ff8a3d", tooltip_fg="#1c1424", button_weight=700, strip_bg="#241a2e",
            strip_border="#3b2c48")),
}
for _key, _a in APPEARANCES.items():
    if "tokens" in _a:
        theme.THEMES[_key] = _a["tokens"]


def label(key: str) -> str:
    return APPEARANCES.get(key, APPEARANCES["original"])["label"]


# ------------------------------------------------------------------------------------------------- styling
def _icon_dir() -> Path:
    from ..config import user_config_dir
    try:
        d = user_config_dir() / "appearance-icons"
        d.mkdir(parents=True, exist_ok=True)
        return d
    except OSError:
        import tempfile
        return Path(tempfile.gettempdir())


def _icons(key: str, p: dict) -> dict:
    """Check mark and arrow images in the appearance's colours (Qt style sheets need files)."""
    svgs = {
        "check": f'<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16"><path d="M3.5 8.5l3 3 6-7" '
                 f'fill="none" stroke="{p["on_accent"]}" stroke-width="2.2" stroke-linecap="round" '
                 f'stroke-linejoin="round"/></svg>',
        "up": f'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><path d="M2 6.5l3-3 3 3" '
              f'fill="none" stroke="{p["muted"]}" stroke-width="1.6" stroke-linecap="round"/></svg>',
        "down": f'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><path d="M2 3.5l3 3 3-3" '
                f'fill="none" stroke="{p["muted"]}" stroke-width="1.6" stroke-linecap="round"/></svg>',
        "left": f'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><path d="M6.5 2l-3 3 3 3" '
                f'fill="none" stroke="{p["text"]}" stroke-width="1.6" stroke-linecap="round"/></svg>',
        "right": f'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><path d="M3.5 2l3 3-3 3" '
                 f'fill="none" stroke="{p["text"]}" stroke-width="1.6" stroke-linecap="round"/></svg>',
    }
    d = _icon_dir()
    out = {}
    for name, svg in svgs.items():
        path = d / f"{key}-{name}.svg"
        try:
            if not path.is_file() or path.read_text(encoding="utf-8") != svg:
                path.write_text(svg, encoding="utf-8")
        except OSError:
            pass
        out[name] = str(path).replace(os.sep, "/")
    return out


def style_sheet(key: str) -> str:
    """The style sheet of an appearance ("" for Original)."""
    a = APPEARANCES.get(key)
    if a is None or "style" not in a:
        return ""
    p = a["style"]
    ic = _icons(key, p)
    r, br, ir = p["radius"], p["btn_radius"], p["input_radius"]
    tab = {
        "pill": f"""
QTabBar::tab {{ background: transparent; color: {p['muted']}; padding: 7px 16px; margin: 4px 3px;
  border-radius: {p['tab_radius']}px; border: none; }}
QTabBar::tab:selected {{ background: {p['accent_container']}; color: {p['on_accent_container']}; font-weight: 600; }}
QTabBar::tab:hover:!selected {{ background: {p['hover']}; }}""",
        "underline": f"""
QTabBar::tab {{ background: transparent; color: {p['muted']}; padding: 8px 14px; margin: 0 2px;
  border: none; border-bottom: 3px solid transparent; }}
QTabBar::tab:selected {{ color: {p['text']}; border-bottom: 3px solid {p['accent']}; font-weight: 600; }}
QTabBar::tab:hover:!selected {{ color: {p['text']}; border-bottom: 3px solid {p['border']}; }}""",
        "box": f"""
QTabBar::tab {{ background: {p['surface2']}; color: {p['muted']}; padding: 6px 14px; margin-right: 2px;
  border: 1px solid {p['border']}; border-bottom: none; border-top-left-radius: {r}px;
  border-top-right-radius: {r}px; }}
QTabBar::tab:selected {{ background: {p['surface']}; color: {p['accent']}; font-weight: 700; }}""",
    }[p["tabs"]]
    input_border = (f"border: none; border-bottom: 2px solid {p['border']};" if p.get("underline_inputs")
                    else f"border: 1px solid {p['border']};")
    input_focus = (f"border-bottom: 2px solid {p['accent']};" if p.get("underline_inputs")
                   else f"border: 2px solid {p['accent']};")
    return f"""
QMainWindow, QDialog {{ background: {p['bg']}; }}
QWidget {{ color: {p['text']}; }}
QMenuBar {{ background: {p['menubar_bg']}; color: {p['menubar_fg']}; padding: {p['menubar_pad']}px 6px;
  border-bottom: 1px solid {p['menubar_border']}; }}
QMenuBar::item {{ background: transparent; padding: 5px 11px; border-radius: {br}px; color: {p['menubar_fg']}; }}
QMenuBar::item:selected {{ background: {p['menubar_hover']}; }}
QMenu {{ background: {p['surface']}; border: 1px solid {p['border']}; border-radius: {r}px; padding: 6px; }}
QMenu::item {{ padding: 6px 26px 6px 14px; border-radius: {max(2, r - 4)}px; }}
QMenu::item:selected {{ background: {p['accent_container']}; color: {p['on_accent_container']}; }}
QMenu::item:disabled {{ color: {p['disabled']}; }}
QMenu::separator {{ height: 1px; background: {p['border']}; margin: 5px 8px; }}
QToolBar {{ background: {p['toolbar_bg']}; border: none; border-bottom: 1px solid {p['toolbar_border']};
  padding: {p['toolbar_pad']}px; spacing: 6px; }}
QToolBar QToolButton {{ background: {p['tool_bg']}; color: {p['toolbar_fg']}; border: {p['tool_border']};
  border-radius: {br}px; padding: 4px 9px; }}
QToolBar QToolButton:hover {{ background: {p['hover']}; }}
QToolBar QToolButton:checked {{ background: {p['accent_container']}; color: {p['on_accent_container']}; }}
QToolBar QToolButton:disabled {{ color: {p['disabled']}; }}
QToolBar QLabel {{ color: {p['toolbar_fg']}; }}
QFrame#strip {{ background: {p['strip_bg']}; border: 1px solid {p['strip_border']}; border-radius: {r}px; }}
QFrame#strip QToolButton {{ background: {p['tool_bg']}; color: {p['toolbar_fg']}; border: {p['tool_border']};
  border-radius: {max(3, br - 2)}px; padding: 2px 7px; }}
QFrame#strip QToolButton:hover {{ background: {p['hover']}; color: {p['text']}; }}
QFrame#strip QToolButton:checked {{ background: {p['accent']}; color: {p['on_accent']}; }}
QPushButton, QToolButton {{ background: {p['button']}; color: {p['button_fg']}; border: {p['button_border']};
  border-radius: {br}px; padding: 6px 16px; font-weight: {p.get('button_weight', 500)}; }}
QToolButton {{ padding: 3px 8px; }}
QPushButton:hover, QToolButton:hover {{ background: {p['hover']}; color: {p['text']}; }}
QPushButton:checked, QPushButton:default, QToolButton:checked {{ background: {p['accent']}; color: {p['on_accent']}; }}
QPushButton:disabled, QToolButton:disabled {{ color: {p['disabled']}; }}
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QTextEdit, QDateTimeEdit, QTimeEdit {{
  background: {p['input_bg']}; {input_border} border-radius: {ir}px; padding: 4px 8px;
  selection-background-color: {p['accent']}; selection-color: {p['on_accent']}; }}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus {{ {input_focus} }}
QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox::down-arrow {{ image: url({ic['down']}); width: 10px; height: 10px; }}
QComboBox QAbstractItemView {{ background: {p['surface']}; border: 1px solid {p['border']};
  selection-background-color: {p['accent_container']}; selection-color: {p['on_accent_container']}; }}
QAbstractSpinBox {{ padding-right: 18px; }}
QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {{ border: none; background: transparent; width: 16px; }}
QAbstractSpinBox::up-arrow {{ image: url({ic['up']}); width: 10px; height: 10px; }}
QAbstractSpinBox::down-arrow {{ image: url({ic['down']}); width: 10px; height: 10px; }}
QCheckBox::indicator, QRadioButton::indicator {{ width: 16px; height: 16px; border: 2px solid {p['muted']};
  border-radius: {p['check_radius']}px; background: {p['input_bg']}; }}
QRadioButton::indicator {{ border-radius: 10px; }}
QCheckBox::indicator:checked {{ background: {p['accent']}; border-color: {p['accent']}; image: url({ic['check']}); }}
QRadioButton::indicator:checked {{ background: {p['accent']}; border: 4px solid {p['input_bg']}; }}
QSlider::groove:horizontal {{ height: {p['groove']}px; background: {p['track']}; border-radius: {p['groove'] // 2}px; }}
QSlider::sub-page:horizontal {{ background: {p['accent']}; border-radius: {p['groove'] // 2}px; }}
QSlider::handle:horizontal {{ background: {p['handle']}; width: {p['handle_size']}px;
  margin: -{(p['handle_size'] - p['groove']) // 2}px 0; border-radius: {p['handle_size'] // 2}px;
  border: {p.get('handle_border', 'none')}; }}
QProgressBar {{ background: {p['track']}; border: none; border-radius: {ir}px; text-align: center; }}
QProgressBar::chunk {{ background: {p['accent']}; border-radius: {ir}px; }}
QTabWidget::pane {{ border: {p['pane_border']}; border-radius: {r}px; background: {p['surface']}; top: -1px; }}
QTabBar {{ qproperty-drawBase: 0; }}
QTabBar QToolButton {{ background: {p['surface']}; border: none; border-radius: 4px; padding: 0; margin: 2px 1px; }}
QTabBar QToolButton::left-arrow {{ image: url({ic['left']}); width: 10px; height: 10px; }}
QTabBar QToolButton::right-arrow {{ image: url({ic['right']}); width: 10px; height: 10px; }}
{tab}
QTableView, QTableWidget, QListView, QListWidget, QTreeView {{ background: {p['surface']};
  alternate-background-color: {p['surface2']}; gridline-color: {p['grid']}; border: none; border-radius: {r}px;
  selection-background-color: {p['accent_container']}; selection-color: {p['on_accent_container']}; }}
QHeaderView::section {{ background: {p['header_bg']}; color: {p['header_fg']}; border: none;
  border-bottom: {p['header_rule']}; padding: 6px 8px; font-weight: 600; }}
QTableCornerButton::section {{ background: {p['header_bg']}; border: none; }}
QScrollArea {{ border: none; background: {p['bg']}; }}
QScrollArea > QWidget > QWidget {{ background: {p['bg']}; }}
QScrollBar:vertical {{ background: transparent; width: {p['scroll']}px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {p['scroll_handle']}; border-radius: {p['scroll'] // 2 - 1}px; min-height: 30px; }}
QScrollBar:horizontal {{ background: transparent; height: {p['scroll']}px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {p['scroll_handle']}; border-radius: {p['scroll'] // 2 - 1}px; min-width: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QGroupBox {{ border: 1px solid {p['border']}; border-radius: {r}px; margin-top: 14px; padding-top: 8px;
  background: {p['surface']}; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 12px; padding: 0 6px; color: {p['accent']}; font-weight: 700; }}
QStatusBar {{ background: {p['status_bg']}; color: {p['status_fg']}; border-top: 1px solid {p['toolbar_border']}; }}
QStatusBar QLabel {{ color: {p['status_fg']}; padding: 0 8px; }}
QSplitter::handle {{ background: {p['splitter']}; }}
QToolTip {{ background: {p['tooltip_bg']}; color: {p['tooltip_fg']}; border: none;
  border-radius: {max(3, r // 2)}px; padding: 5px 8px; }}
"""


# ----------------------------------------------------------------------------------------------------- fonts
def clean_fonts(value) -> dict:
    """{role: {"family": str, "scale": float}} with unknown roles and bad values dropped."""
    out = {}
    if not isinstance(value, dict):
        return out
    for role in ROLE_KEYS:
        v = value.get(role)
        if not isinstance(v, dict):
            continue
        fam = str(v.get("family", "") or "")[:80]
        try:
            scale = float(v.get("scale", 1.0))
        except (TypeError, ValueError):
            scale = 1.0
        scale = min(FONT_SCALES, key=lambda s: abs(s - scale))
        if fam or scale != 1.0:
            out[role] = {"family": fam, "scale": scale}
    return out


def effective_fonts(appearance_key: str, chosen: dict) -> dict:
    """{role: (family, scale)}: the user's choice, else the appearance's, else the interface font ("")."""
    base = APPEARANCES.get(appearance_key, APPEARANCES["original"])["fonts"]
    out = {}
    for role in ROLE_KEYS:
        c = chosen.get(role, {}) if isinstance(chosen, dict) else {}
        fam = c.get("family") or base.get(role, "")
        out[role] = (fam, float(c.get("scale", 1.0) or 1.0))
    ui_fam = out["ui"][0]
    for role in ROLE_KEYS:
        if not out[role][0]:
            out[role] = (ui_fam, out[role][1])
    return out


_current_fonts: dict = {r: ("", 1.0) for r in ROLE_KEYS}
_base_pt = 9.0


def set_current(fonts: dict, base_point_size: float) -> None:
    global _current_fonts, _base_pt
    _current_fonts = dict(fonts)
    _base_pt = float(base_point_size)


def font_css(role: str) -> str:
    """Inline CSS for rich text in the given role's font (e.g. channel names), "" if it is the default."""
    fam, scale = _current_fonts.get(role, ("", 1.0))
    css = f"font-family:'{fam}';" if fam else ""
    if scale != 1.0:
        css += f"font-size:{_base_pt * scale:.1f}pt;"
    return css


def font_for(role: str, base: QFont) -> QFont:
    fam, scale = _current_fonts.get(role, ("", 1.0))
    f = QFont(base)
    if fam:
        f.setFamily(fam)
    if scale != 1.0:
        f.setPointSizeF(max(5.0, base.pointSizeF() * scale))
    return f


def font_style_sheet(fonts: dict, point_size: float) -> str:
    """Style-sheet rules that give each kind of text its font."""
    def rule(role):
        fam, scale = fonts[role]
        parts = []
        if fam:
            parts.append(f'font-family: "{fam}";')
        if scale != 1.0:
            parts.append(f"font-size: {point_size * scale:.1f}pt;")
        return " ".join(parts)
    css = []
    ui = rule("ui")
    if ui:
        css.append(f"QWidget {{ {ui} }}")
    nums = rule("numbers")
    if nums:
        css.append(f"QStatusBar QLabel, QLabel#readout, SignalMeter, QAbstractSpinBox, QDoubleSpinBox, "
                   f"QSpinBox {{ {nums} }}")
    logs = rule("logs")
    if logs:
        css.append(f"QPlainTextEdit, QTextEdit, QTableView, QTableWidget, QListView, QListWidget, "
                   f"QTreeView, QHeaderView::section {{ {logs} }}")
    return "\n".join(css)
