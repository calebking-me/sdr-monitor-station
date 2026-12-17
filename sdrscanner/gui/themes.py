"""Themes: whole-program designs (the colours, shapes and fonts of every control), and font choices.

A theme comes in a light and a dark version; the Appearance setting (Light / Dark / High contrast) picks
which. "Original" is the program's classic look. The other themes take their identity from radio's
paper-and-hardware past rather than from neon-on-black screens: a ruled logbook, test-bench instruments,
a nautical chart, a railway signal box and a Bakelite wireless set. Their structure borrows from Material
Design 3 (tonal containers, round knobs), the GNOME guidelines (flat header bars, calm spacing), Atlassian's
design system (compact, ruled tables) and Windows 11 (thin outlines, underline accents).

Fonts can be chosen for four kinds of text (FONT_ROLES); "" keeps the theme's own choice. The fonts the
themes use ship with the program (gui/fonts, SIL Open Font License).
"""

from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtGui import QFont, QFontDatabase

from . import palette

FONT_DIR = Path(__file__).resolve().parent / "fonts"

APPEARANCES = (("light", "Light"), ("dark", "Dark"), ("contrast", "High contrast"))
APPEARANCE_KEYS = tuple(k for k, _ in APPEARANCES)

FONT_ROLES = (
    ("ui", "Interface", "Menus, buttons, labels, dialogs"),
    ("names", "Channel names", "Channel names in the channel list and the timeline"),
    ("numbers", "Numbers and readouts", "Frequencies, levels, the status bar and other readouts"),
    ("logs", "Logs and decoder text", "Messages, the activity log, decoder tables and other lists"),
)
ROLE_KEYS = tuple(k for k, _, _ in FONT_ROLES)
FONT_SCALES = (0.8, 0.9, 1.0, 1.1, 1.25, 1.5)

# Theme keys of version 0.9.4 (renamed since): settings saved then map to the theme closest in spirit.
LEGACY_THEMES = {"tidepool": "chartroom", "meadow": "logbook", "mission": "signalbox", "mica": "workbench",
                 "arcade": "bakelite"}

_loaded = False


def load_fonts() -> list[str]:
    """Register the bundled fonts with Qt (once; needs the application). Returns their family names."""
    global _loaded
    from PySide6.QtGui import QGuiApplication
    if QGuiApplication.instance() is None:         # Qt can't load fonts before the application exists
        return []
    families: list[str] = []
    if FONT_DIR.is_dir() and not _loaded:
        for f in sorted(FONT_DIR.iterdir()):
            if f.suffix.lower() in (".ttf", ".otf"):
                i = QFontDatabase.addApplicationFont(str(f))
                if i >= 0:
                    families += QFontDatabase.applicationFontFamilies(i)
    _loaded = True
    return sorted(set(families))


def bundled_families() -> list[str]:
    """The families of the fonts that come with the program."""
    out = set()
    for t in THEMES.values():
        out.update(f for f in t["fonts"].values() if f)
    return sorted(out)


def available_families() -> list[str]:
    load_fonts()
    return sorted(set(QFontDatabase.families()))


def recommended_families(theme_key: str) -> list[str]:
    """Fonts to offer first: the theme's own, then the other bundled ones."""
    own = [f for f in THEMES.get(theme_key, THEMES["original"])["fonts"].values() if f]
    seen, out = set(), []
    for f in own + bundled_families():
        if f not in seen:
            seen.add(f)
            out.append(f)
    return out


# ------------------------------------------------------------------------------------------------ the themes
# Each design theme: `shape` (the same in light and dark) and a colour set per appearance. Colour keys:
#   bg window · surface panels, cards, lists · surface2 alternate rows · raised button face · input field
#   text · muted secondary text · faint disabled · border hairlines · rule strong separators
#   accent / on_accent selection and "on" states · tint / on_tint quiet accent containers
#   bar_* menu bar · tool_* toolbar band · plot_* spectrum · curve / peak spectrum traces
#   ok / warn / bad status · meter_idle / meter_open signal meters · waterfall colour scale, weakest first
THEMES: dict[str, dict] = {
    "original": dict(label="Original", blurb="The classic look of the program",
                     fonts=dict(ui="", names="", numbers="", logs="")),

    # Paper logbook: ruled lines, ink and a postal-red stamp; at night a cyanotype (blueprint) page.
    "logbook": dict(
        label="Logbook", blurb="A ruled paper logbook with typewritten readouts; a blueprint page at night",
        fonts=dict(ui="Alegreya Sans", names="Alegreya", numbers="Courier Prime", logs="Courier Prime"),
        shape=dict(font_size=10.0, radius=2, btn_radius=2, input_radius=0, tab_radius=0, check_radius=1,
                   tabs="underline", tab_rule=2, inputs="underline", buttons="outline", strips="ruled",
                   checks="outline",
                   handle="marker", groove=2, scroll=8, menubar_pad=3, toolbar_pad=4, toolbar="flat",
                   header_rule="3px double {rule}", menubar_rule="3px double {rule}", button_weight=500),
        light=dict(
            bg="#efe8da", surface="#f7f2e7", surface2="#f1eadc", raised="#f7f2e7", input="#f7f2e7",
            text="#2a2520", muted="#6b5f50", faint="#aa9d89", border="#ddd2bd", rule="#b3a283",
            accent="#a8322a", on_accent="#fff8ee", tint="#efd8cc", on_tint="#7a2119",
            bar_bg="#efe8da", bar_fg="#2a2520", bar_hover="#e3d8c3",
            tool_bg="#efe8da", tool_fg="#2a2520",
            plot_bg="#f7f2e7", plot_fg="#6b5f50", curve="#2d4f7c", peak="#a8322a",
            ok="#3c6b3a", warn="#a86512", bad="#a8322a", meter_idle="#c9bba1", meter_open="#2d4f7c",
            waterfall=["#f7f2e7", "#e6d8bc", "#bfa07a", "#7d5534", "#3b2218"]),
        dark=dict(
            bg="#132539", surface="#182d45", surface2="#1c334e", raised="#182d45", input="#182d45",
            text="#eef3f8", muted="#a9bdd3", faint="#5d7593", border="#2b4767", rule="#5a7ba1",
            accent="#ff8f78", on_accent="#132539", tint="#4a3440", on_tint="#ffd9d0",
            bar_bg="#102030", bar_fg="#eef3f8", bar_hover="#1f3a58",
            tool_bg="#132539", tool_fg="#eef3f8",
            plot_bg="#11223a", plot_fg="#a9bdd3", curve="#eef3f8", peak="#ff8f78",
            ok="#9fd3a8", warn="#ffd27a", bad="#ff8f78", meter_idle="#355476", meter_open="#eef3f8",
            waterfall=["#122337", "#1f3a5a", "#46688f", "#a9bfd6", "#ffffff"])),

    # Test-bench instruments: putty panels, key-cap buttons, fader caps and instrument orange.
    "workbench": dict(
        label="Workbench", blurb="Test-bench instruments: putty panels, key-cap buttons, instrument orange",
        fonts=dict(ui="Barlow", names="Barlow Semi Condensed", numbers="Chivo Mono", logs="Chivo Mono"),
        shape=dict(font_size=9.5, radius=3, btn_radius=3, input_radius=2, tab_radius=3, check_radius=2,
                   tabs="keys", inputs="inset", buttons="keycap", strips="panel", handle="cap", groove=4,
                   scroll=11, menubar_pad=2, toolbar_pad=4, toolbar="band", header_rule="2px solid {rule}",
                   menubar_rule="1px solid {bar_bg}", button_weight=600),
        light=dict(
            bg="#e2ddd0", surface="#eeeae1", surface2="#e7e2d7", raised="#f6f3ec", input="#f8f6f1",
            key_edge="#b3ab99", text="#2c2a26", muted="#615c54", faint="#a39d91", border="#cbc4b4",
            rule="#9f9784", accent="#cf5f19", on_accent="#ffffff", tint="#f2d7c3", on_tint="#7a3410",
            bar_bg="#35373a", bar_fg="#ebe6da", bar_hover="#4a4d51",
            tool_bg="#d5cfc1", tool_fg="#2c2a26",
            plot_bg="#f4f2ec", plot_fg="#615c54", curve="#2f5c86", peak="#cf5f19",
            ok="#3f7a3a", warn="#b96f0f", bad="#b83a2c", meter_idle="#a9b6c2", meter_open="#cf5f19",
            waterfall=["#f4f2ec", "#cfd6db", "#8aa2b6", "#3f6184", "#1f2f45"]),
        dark=dict(
            bg="#232427", surface="#2b2c30", surface2="#2f3035", raised="#393a40", input="#1d1e21",
            key_edge="#141517", text="#ece6d8", muted="#aaa394", faint="#6e6a62", border="#40414a",
            rule="#5a5b64", accent="#f07a2a", on_accent="#1b1b1d", tint="#4a3222", on_tint="#ffd2b0",
            bar_bg="#18191b", bar_fg="#ece6d8", bar_hover="#2c2d31",
            tool_bg="#2b2c30", tool_fg="#ece6d8",
            plot_bg="#1b1c1f", plot_fg="#aaa394", curve="#8fb4d6", peak="#f07a2a",
            ok="#8cc084", warn="#f0b03a", bad="#ef6a5a", meter_idle="#4c5b69", meter_open="#f07a2a",
            waterfall=["#1b1c1f", "#2b3640", "#4f7896", "#e8833a", "#fde3c8"])),

    # Nautical chart: chart paper, water tints and chart magenta; a dimmed night chart in the dark.
    "chartroom": dict(
        label="Chart Room", blurb="A nautical chart: water tints and chart magenta; a dimmed night chart",
        fonts=dict(ui="Atkinson Hyperlegible Next", names="Atkinson Hyperlegible Next",
                   numbers="Atkinson Hyperlegible Mono", logs="Atkinson Hyperlegible Mono"),
        shape=dict(font_size=9.5, radius=10, btn_radius=8, input_radius=8, tab_radius=8, check_radius=5,
                   tabs="pill", inputs="box", buttons="fill", strips="card", handle="round", groove=6,
                   scroll=9, menubar_pad=3, toolbar_pad=5, toolbar="flat", header_rule="1px solid {border}",
                   menubar_rule="1px solid {border}", button_weight=600),
        light=dict(
            bg="#eceee4", surface="#f8f8f2", surface2="#f0f4f1", raised="#e1e9e7", input="#ffffff",
            text="#1c2b3a", muted="#526273", faint="#9aa6b0", border="#d2dbd8", rule="#a9b8b9",
            accent="#a3306a", on_accent="#ffffff", tint="#f1dbe6", on_tint="#6b1d44",
            bar_bg="#f8f8f2", bar_fg="#1c2b3a", bar_hover="#e6ece8",
            tool_bg="#f8f8f2", tool_fg="#1c2b3a",
            plot_bg="#f4f7f3", plot_fg="#526273", curve="#2b6a92", peak="#a3306a",
            ok="#2e7d5b", warn="#a8670f", bad="#b3261e", meter_idle="#a7c6d3", meter_open="#2b6a92",
            waterfall=["#f4f7f3", "#d6e9ee", "#8ec1d6", "#3a7fa6", "#15354f"]),
        dark=dict(
            bg="#101419", surface="#151a21", surface2="#192029", raised="#202a35", input="#0c1014",
            text="#c9d1d9", muted="#8a96a3", faint="#4d5866", border="#262f3a", rule="#3a4757",
            accent="#d27aa5", on_accent="#101419", tint="#3b2534", on_tint="#f6cfe1",
            bar_bg="#0c1014", bar_fg="#c9d1d9", bar_hover="#1b232c",
            tool_bg="#0c1014", tool_fg="#c9d1d9",
            plot_bg="#0c1014", plot_fg="#8a96a3", curve="#e3b66f", peak="#d27aa5",
            ok="#7fbf95", warn="#e3b66f", bad="#e47a6c", meter_idle="#2b3846", meter_open="#e3b66f",
            waterfall=["#0c1014", "#1b2633", "#3d4f63", "#b39056", "#f6deaa"])),

    # Railway signal box: strict black-and-white graphics, hard edges, signal red, green and yellow.
    "signalbox": dict(
        label="Signal Box", blurb="Railway signalling graphics: hard edges, bold rules, signal colours",
        fonts=dict(ui="Archivo", names="Archivo Narrow", numbers="Red Hat Mono", logs="Red Hat Mono"),
        shape=dict(font_size=9.5, radius=0, btn_radius=0, input_radius=0, tab_radius=0, check_radius=0,
                   tabs="underline", tab_rule=4, inputs="box", input_width=2, buttons="block",
                   strips="block", handle="square", groove=4, scroll=10, menubar_pad=3, toolbar_pad=4,
                   toolbar="flat", header_rule="2px solid {rule}", menubar_rule="3px solid {accent}",
                   button_weight=700),
        light=dict(
            bg="#f1f1ed", surface="#ffffff", surface2="#f3f3ef", raised="#ffffff", input="#ffffff",
            text="#111111", muted="#55554f", faint="#a3a39e", border="#d4d4ce", rule="#111111",
            accent="#d4231b", on_accent="#ffffff", tint="#f9dcd9", on_tint="#8a140e",
            bar_bg="#111111", bar_fg="#f4f4f0", bar_hover="#333333",
            tool_bg="#ffffff", tool_fg="#111111",
            plot_bg="#ffffff", plot_fg="#3c3c3a", curve="#111111", peak="#d4231b",
            ok="#1f7a3a", warn="#b07d00", bad="#d4231b", meter_idle="#c8c8c2", meter_open="#1f7a3a",
            waterfall=["#ffffff", "#d3d3cd", "#8d8d88", "#3d3d3a", "#0d0d0d"]),
        dark=dict(
            bg="#151514", surface="#1c1c1b", surface2="#222221", raised="#1c1c1b", input="#111110",
            text="#f2f2ee", muted="#a6a6a0", faint="#5f5f5b", border="#34342f", rule="#8a8a85",
            accent="#ff4a3d", on_accent="#151514", tint="#4a1c18", on_tint="#ffd0cb",
            bar_bg="#0a0a0a", bar_fg="#f2f2ee", bar_hover="#262626",
            tool_bg="#151514", tool_fg="#f2f2ee",
            plot_bg="#121211", plot_fg="#a6a6a0", curve="#f2f2ee", peak="#ffcc33",
            ok="#3ccf6b", warn="#ffcc33", bad="#ff4a3d", meter_idle="#3c3c38", meter_open="#3ccf6b",
            waterfall=["#121211", "#3d3b36", "#8b8576", "#e9c46a", "#fff7df"])),

    # Bakelite wireless set: cream dial, walnut bands, brass and a glowing amber dial lamp; round knobs.
    "bakelite": dict(
        label="Bakelite", blurb="A vintage wireless set: cream dial, walnut, brass and round knobs",
        fonts=dict(ui="Jost", names="Jost", numbers="PT Mono", logs="PT Mono"),
        shape=dict(font_size=10.0, radius=12, btn_radius=14, input_radius=10, tab_radius=14, check_radius=7,
                   tabs="pill", inputs="box", buttons="fill", strips="card", handle="knob", groove=6,
                   scroll=12, menubar_pad=3, toolbar_pad=5, toolbar="band", header_rule="2px solid {rule}",
                   menubar_rule="2px solid {rule}", button_weight=500),
        light=dict(
            bg="#ece2cc", surface="#f6efdf", surface2="#efe6d2", raised="#e4d6b8", input="#fbf7ee",
            text="#2e2219", muted="#6d5845", faint="#ad9c84", border="#d6c6a6", rule="#b49c72",
            accent="#9a5b1f", on_accent="#fff8ea", tint="#ecd3ad", on_tint="#5a3412",
            bar_bg="#4a2f20", bar_fg="#f3e6cc", bar_hover="#5e3c29",
            tool_bg="#5a3a28", tool_fg="#f6ead0", tool_raised="#6d4733", tool_faint="#b09378",
            plot_bg="#f6efdf", plot_fg="#6d5845", curve="#7a3f1d", peak="#c8861f",
            ok="#4f7a3a", warn="#b06a14", bad="#a8382a", meter_idle="#cdb995", meter_open="#9a5b1f",
            waterfall=["#f6efdf", "#e3cba0", "#c08a4a", "#7a4423", "#3b1e12"]),
        dark=dict(
            bg="#1c140f", surface="#241a13", surface2="#2a1f17", raised="#33261c", input="#170f0a",
            text="#f0e2c8", muted="#b69f80", faint="#6d5a47", border="#3d2e22", rule="#5c4632",
            accent="#e7a13a", on_accent="#1c140f", tint="#4a331a", on_tint="#ffe0b0",
            bar_bg="#120c08", bar_fg="#f0e2c8", bar_hover="#2a1f17",
            tool_bg="#2a1f17", tool_fg="#f0e2c8", tool_raised="#3a2b20", tool_faint="#7f6a55",
            plot_bg="#170f0a", plot_fg="#b69f80", curve="#f0c27a", peak="#d9603a",
            ok="#9bc47a", warn="#e7a13a", bad="#e5705a", meter_idle="#4d3a2a", meter_open="#e7a13a",
            waterfall=["#170f0a", "#3b2414", "#7d4a1f", "#e09a3a", "#ffe6b0"])),
}


def label(key: str) -> str:
    return THEMES.get(key, THEMES["original"])["label"]


def _tokens(c: dict) -> dict:
    """The custom-painted widgets' colour tokens (palette.py) from a theme's colour set."""
    return dict(
        window=c["bg"], base=c["surface"], alt=c["surface2"], text=c["text"], muted=c["muted"],
        button=c["raised"], highlight=c["accent"], highlight_text=c["on_accent"], disabled=c["faint"],
        plot_bg=c["plot_bg"], plot_fg=c["plot_fg"], curve=c["curve"], peak=c["peak"], center_line=c["muted"],
        meter_bg=c["surface2"], meter_idle=c["meter_idle"], meter_open=c["meter_open"], meter_text=c["text"],
        meter_noise=c["muted"], meter_squelch=c["bad"], led_off=c["border"], led_edge=c["rule"],
        tl_bg=c["surface"], tl_alt=c["surface2"], tl_grid=c["border"], tl_text=c["muted"],
        tl_disabled=c["faint"], border=c["border"], warn=c["warn"], bad=c["bad"], good=c["ok"])


for _key, _t in THEMES.items():
    for _mode in ("light", "dark"):
        if _mode in _t:
            palette.PALETTES[f"{_key}-{_mode}"] = _tokens(_t[_mode])


def _mode(appearance: str) -> str:
    return "light" if appearance == "light" else "dark"


def palette_id(theme_key: str, appearance: str) -> str:
    """The palette.py colour set for a theme in an appearance (High contrast is always the classic one)."""
    if appearance == "contrast" or theme_key not in THEMES or "light" not in THEMES[theme_key]:
        return appearance if appearance in APPEARANCE_KEYS else "dark"
    return f"{theme_key}-{_mode(appearance)}"


def waterfall(theme_key: str, appearance: str):
    """The theme's own waterfall colours (weakest first), or None for the classic scale."""
    t = THEMES.get(theme_key)
    if t is None or appearance == "contrast" or _mode(appearance) not in t:
        return None
    return list(t[_mode(appearance)]["waterfall"])


# ------------------------------------------------------------------------------------------------- styling
def _icon_dir() -> Path:
    from ..config import user_config_dir
    try:
        d = user_config_dir() / "theme-icons"
        d.mkdir(parents=True, exist_ok=True)
        return d
    except OSError:
        import tempfile
        return Path(tempfile.gettempdir())


def _icons(name: str, c: dict) -> dict:
    """Check mark and arrow images in the theme's colours (Qt style sheets need image files)."""
    arrow = 'fill="none" stroke="{col}" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"'
    svgs = {
        "check": f'<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16"><path d="M3.5 8.5l3 3 6-7" '
                 f'fill="none" stroke="{c["on_accent"]}" stroke-width="2.2" stroke-linecap="round" '
                 f'stroke-linejoin="round"/></svg>',
        "tick": f'<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16"><path d="M3 8.8l3.2 3.2 6.8-8.5" '
                f'fill="none" stroke="{c["accent"]}" stroke-width="2.4" stroke-linecap="round" '
                f'stroke-linejoin="round"/></svg>',
        "up": f'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><path d="M2 6.5l3-3 3 3" '
              f'{arrow.format(col=c["muted"])}/></svg>',
        "down": f'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><path d="M2 3.5l3 3 3-3" '
                f'{arrow.format(col=c["muted"])}/></svg>',
        "left": f'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><path d="M6.5 2l-3 3 3 3" '
                f'{arrow.format(col=c["text"])}/></svg>',
        "right": f'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><path d="M3.5 2l3 3-3 3" '
                 f'{arrow.format(col=c["text"])}/></svg>',
    }
    d = _icon_dir()
    out = {}
    for icon, svg in svgs.items():
        path = d / f"{name}-{icon}.svg"
        try:
            if not path.is_file() or path.read_text(encoding="utf-8") != svg:
                path.write_text(svg, encoding="utf-8")
        except OSError:
            pass
        out[icon] = str(path).replace(os.sep, "/")
    return out


def _tabs(s: dict, c: dict) -> str:
    kind = s["tabs"]
    if kind == "pill":
        return f"""
QTabBar::tab {{ background: transparent; color: {c['muted']}; padding: 6px 15px; margin: 4px 3px;
  border-radius: {s['tab_radius']}px; border: none; }}
QTabBar::tab:selected {{ background: {c['tint']}; color: {c['on_tint']}; font-weight: 600; }}
QTabBar::tab:hover:!selected {{ background: {c['surface2']}; color: {c['text']}; }}"""
    if kind == "keys":                     # instrument mode keys
        return f"""
QTabBar::tab {{ background: {c['raised']}; color: {c['muted']}; padding: 5px 13px; margin: 4px 2px;
  border: 1px solid {c['border']}; border-bottom: 2px solid {c['key_edge']}; border-radius: {s['tab_radius']}px; }}
QTabBar::tab:selected {{ background: {c['tint']}; color: {c['on_tint']}; border-bottom: 2px solid {c['accent']};
  font-weight: 600; }}
QTabBar::tab:hover:!selected {{ color: {c['text']}; }}"""
    rule = s.get("tab_rule", 3)            # underline
    return f"""
QTabBar::tab {{ background: transparent; color: {c['muted']}; padding: 7px 14px; margin: 0 2px;
  border: none; border-bottom: {rule}px solid transparent; }}
QTabBar::tab:selected {{ color: {c['text']}; border-bottom: {rule}px solid {c['accent']}; font-weight: 700; }}
QTabBar::tab:hover:!selected {{ color: {c['text']}; border-bottom: {rule}px solid {c['border']}; }}"""


def _buttons(s: dict, c: dict) -> str:
    kind, br, w = s["buttons"], s["btn_radius"], s.get("button_weight", 500)
    base = f"border-radius: {br}px; padding: 5px 14px; font-weight: {w};"
    if kind == "outline":                  # stamp-like: ink outline on paper
        face = f"background: transparent; color: {c['text']}; border: 1px solid {c['rule']}; {base}"
        hover = f"background: {c['tint']}; color: {c['on_tint']}; border-color: {c['accent']};"
    elif kind == "keycap":                 # instrument keys: light face, darker lower edge
        face = (f"background: {c['raised']}; color: {c['text']}; border: 1px solid {c['border']}; "
                f"border-bottom: 2px solid {c['key_edge']}; {base}")
        hover = f"background: {c['surface']}; color: {c['text']};"
    elif kind == "block":                  # hard-edged signal blocks; hover inverts
        face = f"background: {c['surface']}; color: {c['text']}; border: 2px solid {c['rule']}; {base}"
        hover = f"background: {c['text']}; color: {c['surface']};"
    else:                                  # fill: tonal buttons
        face = f"background: {c['raised']}; color: {c['text']}; border: none; {base}"
        hover = f"background: {c['tint']}; color: {c['on_tint']};"
    return f"""
QPushButton, QToolButton {{ {face} }}
QToolButton {{ padding: 3px 8px; }}
QPushButton:hover, QToolButton:hover {{ {hover} }}
QPushButton:pressed, QToolButton:pressed {{ background: {c['tint']}; color: {c['on_tint']}; }}
QPushButton:checked, QToolButton:checked, QPushButton:default {{ background: {c['accent']}; color: {c['on_accent']};
  border-color: {c['accent']}; }}
QPushButton:disabled, QToolButton:disabled {{ color: {c['faint']}; border-color: {c['border']}; }}"""


def _inputs(s: dict, c: dict) -> str:
    kind, r = s["inputs"], s["input_radius"]
    if kind == "underline":                # fill-in-the-blank on a form
        border = f"border: none; border-bottom: 1px solid {c['rule']}; background: transparent;"
        focus = f"border-bottom: 2px solid {c['accent']};"
    elif kind == "inset":                  # recessed instrument windows
        border = (f"border: 1px solid {c['border']}; border-top: 2px solid {c['key_edge']}; "
                  f"background: {c['input']};")
        focus = f"border: 1px solid {c['accent']}; border-top: 2px solid {c['accent']};"
    else:
        width = s.get("input_width", 1)
        border = f"border: {width}px solid {c['border'] if width == 1 else c['rule']}; background: {c['input']};"
        focus = f"border: 2px solid {c['accent']};"
    return f"""
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QTextEdit, QDateTimeEdit, QTimeEdit {{
  {border} border-radius: {r}px; padding: 4px 7px; color: {c['text']};
  selection-background-color: {c['accent']}; selection-color: {c['on_accent']}; }}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus {{ {focus} }}
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled {{ color: {c['faint']}; }}"""


def _sliders(s: dict, c: dict) -> str:
    g, kind = s["groove"], s["handle"]
    if kind == "cap":                      # a fader cap
        m = 8
        handle = (f"background: {c['raised']}; width: 10px; margin: -{m}px 0; border-radius: 2px; "
                  f"border: 1px solid {c['key_edge']}; border-bottom: 3px solid {c['accent']};")
    elif kind == "marker":                 # a small ink marker on a ruled line
        m = 6
        handle = f"background: {c['accent']}; width: 8px; margin: -{m}px 0; border-radius: 1px; border: none;"
    elif kind == "square":
        m = 5
        handle = f"background: {c['text']}; width: 12px; margin: -{m}px 0; border-radius: 0; border: none;"
    elif kind == "knob":                   # a round radio knob with a brass ring
        m = (22 - g) // 2                  # (the border is drawn outside `width`: 16 + 2 x 3 = 22 across)
        handle = (f"background: {c['raised']}; width: 16px; margin: -{m}px 0; border-radius: 11px; "
                  f"border: 3px solid {c['accent']};")
    else:                                  # round
        m = (16 - g) // 2
        handle = (f"background: {c['accent']}; width: 10px; margin: -{m}px 0; border-radius: 8px; "
                  f"border: 3px solid {c['surface']};")
    return f"""
QSlider:horizontal {{ min-height: {g + 2 * m + 2}px; }}
QSlider::groove:horizontal {{ height: {g}px; background: {c['border']}; border-radius: {g // 2}px; }}
QSlider::sub-page:horizontal {{ background: {c['accent']}; border-radius: {g // 2}px; }}
QSlider::handle:horizontal {{ {handle} }}
QSlider::groove:vertical {{ width: {g}px; background: {c['border']}; border-radius: {g // 2}px; }}
QSlider::add-page:vertical {{ background: {c['accent']}; border-radius: {g // 2}px; }}"""


def _strips(s: dict, c: dict) -> str:
    kind, r = s["strips"], s["radius"]
    if kind == "ruled":                    # ledger lines between channels
        frame = f"background: transparent; border: none; border-bottom: 1px solid {c['rule']}; border-radius: 0;"
    elif kind == "panel":                  # instrument modules
        frame = (f"background: {c['surface']}; border: 1px solid {c['border']}; "
                 f"border-bottom: 2px solid {c['key_edge']}; border-radius: {r}px;")
    elif kind == "block":                  # hard blocks with a heavy left rule
        frame = (f"background: {c['surface']}; border: 1px solid {c['border']}; "
                 f"border-left: 4px solid {c['rule']}; border-radius: 0;")
    else:                                  # card
        frame = f"background: {c['surface']}; border: 1px solid {c['border']}; border-radius: {r}px;"
    return f"""
QFrame#strip {{ {frame} }}
QFrame#strip QToolButton {{ padding: 2px 7px; }}"""


def style_sheet(theme_key: str, appearance: str) -> str:
    """The style sheet of a theme in an appearance ("" for Original, and in High contrast)."""
    t = THEMES.get(theme_key)
    if t is None or "shape" not in t or appearance == "contrast":
        return ""
    s, c = t["shape"], dict(t[_mode(appearance)])
    c.setdefault("key_edge", c["rule"])
    c.setdefault("tool_raised", c["raised"])
    ic = _icons(f"{theme_key}-{_mode(appearance)}", c)
    r = s["radius"]
    if s.get("checks") == "outline":       # an inked tick in an outlined box
        checked_box = f"background: {c['input']}; border-color: {c['text']}; image: url({ic['tick']});"
    else:
        checked_box = f"background: {c['accent']}; border-color: {c['accent']}; image: url({ic['check']});"
    fmt = dict(c)
    header_rule = s["header_rule"].format(**fmt)
    menubar_rule = s["menubar_rule"].format(**fmt)
    band = s["toolbar"] == "band"
    tool_face = (f"background: {c['tool_raised']}; color: {c['tool_fg']}; border: none;" if band
                 else f"background: transparent; color: {c['tool_fg']}; border: none;")
    return f"""
QMainWindow, QDialog {{ background: {c['bg']}; }}
QWidget {{ color: {c['text']}; }}
QMenuBar {{ background: {c['bar_bg']}; color: {c['bar_fg']}; padding: {s['menubar_pad']}px 6px;
  border-bottom: {menubar_rule}; }}
QMenuBar::item {{ background: transparent; padding: 5px 11px; border-radius: {s['btn_radius']}px; color: {c['bar_fg']}; }}
QMenuBar::item:selected {{ background: {c['bar_hover']}; }}
QMenu {{ background: {c['surface']}; border: 1px solid {c['rule']}; border-radius: {r}px; padding: 5px; }}
QMenu::item {{ padding: 5px 26px 5px 14px; border-radius: {max(0, r - 4)}px; color: {c['text']}; }}
QMenu::item:selected {{ background: {c['tint']}; color: {c['on_tint']}; }}
QMenu::item:disabled {{ color: {c['faint']}; }}
QMenu::separator {{ height: 1px; background: {c['border']}; margin: 4px 8px; }}
QToolBar {{ background: {c['tool_bg']}; border: none; border-bottom: 1px solid {c['border']};
  padding: {s['toolbar_pad']}px; spacing: 6px; }}
QToolBar QLabel {{ color: {c['tool_fg']}; }}
{_buttons(s, c)}
QToolBar QToolButton {{ {tool_face} border-radius: {s['btn_radius']}px; padding: 4px 9px; }}
QToolBar QToolButton:hover {{ background: {c['tint']}; color: {c['on_tint']}; }}
QToolBar QToolButton:checked {{ background: {c['accent']}; color: {c['on_accent']}; }}
QToolBar QToolButton:disabled {{ color: {c.get('tool_faint', c['faint'])}; }}
{_strips(s, c)}
{_inputs(s, c)}
QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox::down-arrow {{ image: url({ic['down']}); width: 10px; height: 10px; }}
QComboBox QAbstractItemView {{ background: {c['surface']}; border: 1px solid {c['rule']};
  selection-background-color: {c['tint']}; selection-color: {c['on_tint']}; }}
QAbstractSpinBox {{ padding-right: 18px; }}
QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {{ border: none; background: transparent; width: 16px; }}
QAbstractSpinBox::up-arrow {{ image: url({ic['up']}); width: 10px; height: 10px; }}
QAbstractSpinBox::down-arrow {{ image: url({ic['down']}); width: 10px; height: 10px; }}
QCheckBox::indicator, QRadioButton::indicator {{ width: 15px; height: 15px; border: 2px solid {c['muted']};
  border-radius: {s['check_radius']}px; background: {c['input']}; }}
QRadioButton::indicator {{ border-radius: 9px; }}
QCheckBox::indicator:checked {{ {checked_box} }}
QRadioButton::indicator:checked {{ background: {c['accent']}; border: 4px solid {c['input']}; }}
{_sliders(s, c)}
QProgressBar {{ background: {c['border']}; border: none; border-radius: {s['input_radius']}px; text-align: center; }}
QProgressBar::chunk {{ background: {c['accent']}; border-radius: {s['input_radius']}px; }}
QTabWidget::pane {{ border: none; border-top: 1px solid {c['border']}; background: {c['bg']}; top: -1px; }}
QTabBar {{ qproperty-drawBase: 0; }}
QTabBar QToolButton {{ background: {c['surface']}; border: 1px solid {c['border']}; border-radius: 3px; padding: 0;
  margin: 3px 1px; }}
QTabBar QToolButton::left-arrow {{ image: url({ic['left']}); width: 10px; height: 10px; }}
QTabBar QToolButton::right-arrow {{ image: url({ic['right']}); width: 10px; height: 10px; }}
{_tabs(s, c)}
QTableView, QTableWidget, QListView, QListWidget, QTreeView {{ background: {c['surface']};
  alternate-background-color: {c['surface2']}; gridline-color: {c['border']}; border: none; border-radius: {min(r, 6)}px;
  selection-background-color: {c['tint']}; selection-color: {c['on_tint']}; }}
QHeaderView::section {{ background: {c['surface']}; color: {c['muted']}; border: none;
  border-bottom: {header_rule}; padding: 5px 8px; font-weight: 700; }}
QTableCornerButton::section {{ background: {c['surface']}; border: none; }}
QScrollArea {{ border: none; background: {c['bg']}; }}
QScrollArea > QWidget > QWidget {{ background: {c['bg']}; }}
QScrollBar:vertical {{ background: transparent; width: {s['scroll']}px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {c['rule']}; border-radius: {max(0, min(r, s['scroll'] // 2 - 1))}px; min-height: 30px; }}
QScrollBar:horizontal {{ background: transparent; height: {s['scroll']}px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {c['rule']}; border-radius: {max(0, min(r, s['scroll'] // 2 - 1))}px; min-width: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QGroupBox {{ border: 1px solid {c['border']}; border-radius: {r}px; margin-top: 14px; padding-top: 8px;
  background: {c['surface']}; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 12px; padding: 0 6px; color: {c['accent']}; font-weight: 700; }}
QStatusBar {{ background: {c['bar_bg'] if s['toolbar'] == 'band' else c['surface']};
  color: {c['bar_fg'] if s['toolbar'] == 'band' else c['muted']}; border-top: 1px solid {c['border']}; }}
QStatusBar QLabel {{ color: {c['bar_fg'] if s['toolbar'] == 'band' else c['muted']}; padding: 0 8px; }}
QSplitter::handle {{ background: {c['border']}; }}
QToolTip {{ background: {c['text']}; color: {c['bg']}; border: none; border-radius: {min(r, 6)}px; padding: 5px 8px; }}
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


def base_point_size(theme_key: str, system_point: float) -> float:
    """The theme's text size (some fonts read small and are set larger), or the system's."""
    shape = THEMES.get(theme_key, {}).get("shape")
    return float(shape["font_size"]) if shape else system_point


def effective_fonts(theme_key: str, chosen: dict) -> dict:
    """{role: (family, scale)}: the user's choice, else the theme's, else the interface font ("")."""
    base = THEMES.get(theme_key, THEMES["original"])["fonts"]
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
