"""Per-user display preferences (independent of channel profiles)."""

from __future__ import annotations

import json
import re
import os
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from ..config import user_config_dir

COLORMAPS = (
    ("theme", "The theme's own"), ("inferno", "Inferno"), ("magma", "Magma"), ("plasma", "Plasma"), ("viridis", "Viridis"),
    ("cividis", "Cividis"), ("turbo", "Turbo"), ("CET-L1", "Grayscale"),
)
FFT_SIZES = (1024, 2048, 4096, 8192)
WATERFALL_SPEEDS = ((1, "Fast"), (2, "Normal"), (4, "Slow"), (8, "Very slow"))
LABEL_MODES = (("all", "All channels"), ("active", "Active channels only"), ("off", "Off"))
WINDOW_MODES = ("normal", "borderless", "fullscreen")


def migrate(data: dict) -> dict:
    """Settings saved by earlier versions: until 0.9.4 "theme" held dark / light / contrast (now the
    Appearance) and "appearance" held the design (now the Theme, some of them renamed since)."""
    data = dict(data)
    if data.get("theme") in ("dark", "light", "contrast"):
        from .themes import LEGACY_THEMES, THEMES
        design = data.get("appearance", "original")
        data["appearance"] = data["theme"]
        design = LEGACY_THEMES.get(design, design)
        data["theme"] = design if design in THEMES else "original"
    if data.get("colormap") == "appearance":
        data["colormap"] = "theme"
    return data


@dataclass
class ViewSettings:
    appearance: str = "dark"            # light | dark | contrast (high contrast): applies to every theme
    layout: str = "vertical"            # vertical (spectrum above channels) | horizontal
    window_mode: str = "normal"         # normal | borderless | fullscreen
    always_on_top: bool = False
    show_spectrum: bool = True
    show_waterfall: bool = True
    show_panel: bool = True
    show_toolbar: bool = True
    show_statusbar: bool = True
    compact_strips: bool = False
    streamlined: bool = False           # hide menu bar, toolbar and panel tabs (second-monitor view)
    channel_labels: str = "all"
    colormap: str = "inferno"
    fft_size: int = 2048
    averaging: float = 0.6              # spectrum smoothing, 0 (none) .. 0.95
    waterfall_speed: int = 1            # spectrum rows averaged into one waterfall line
    auto_levels: bool = True
    level_min: float = -100.0
    level_max: float = -40.0
    peak_hold: bool = False
    check_updates: bool = True          # check GitHub for a newer release at start-up
    update_skip: str = ""               # a release version the user chose to skip
    geometry: str = ""                  # base64 QMainWindow.saveGeometry()
    splitter: str = ""                  # base64 QSplitter.saveState()
    tab: int = 0
    text_scale: float = 1.0             # 0.8 .. 2.0 x the system font size
    language: str = ""                  # "" = the system language (translations in sdrscanner/i18n)
    smeter: bool = False                # show S-units on the channel strips
    smeter_s9: float = -50.0            # dBFS that reads S9 (calibrate against a known signal)
    spectrum_receiver: int = 1          # which receiver the spectrum shows (1 = main, 2.. = extra ones)
    waterfall_receiver: int = 1         # and the waterfall
    theme: str = "original"             # the design of the whole program (gui/themes.py)
    fonts: dict = field(default_factory=dict)   # per kind of text: {"family": "", "scale": 1.0}
    hidden_columns: dict = field(default_factory=dict)  # plugin id -> keys of the table columns the user hid

    def validate(self) -> "ViewSettings":
        d = ViewSettings()
        from .themes import APPEARANCE_KEYS, THEMES, clean_fonts
        if self.appearance not in APPEARANCE_KEYS:
            self.appearance = d.appearance
        if self.theme not in THEMES:
            self.theme = d.theme
        if self.layout not in ("vertical", "horizontal"):
            self.layout = d.layout
        if self.window_mode not in WINDOW_MODES:
            self.window_mode = d.window_mode
        if self.channel_labels not in {k for k, _ in LABEL_MODES}:
            self.channel_labels = d.channel_labels
        if self.colormap not in {k for k, _ in COLORMAPS}:
            self.colormap = d.colormap
        if self.fft_size not in FFT_SIZES:
            self.fft_size = d.fft_size
        if self.waterfall_speed not in {k for k, _ in WATERFALL_SPEEDS}:
            self.waterfall_speed = d.waterfall_speed
        try:
            self.averaging = min(0.95, max(0.0, float(self.averaging)))
            self.level_min = min(0.0, max(-160.0, float(self.level_min)))
            self.level_max = min(0.0, max(-160.0, float(self.level_max)))
        except (TypeError, ValueError):
            self.averaging, self.level_min, self.level_max = d.averaging, d.level_min, d.level_max
        if self.level_max <= self.level_min + 5:
            self.level_max = self.level_min + 5
        for f in ("always_on_top", "show_spectrum", "show_waterfall", "show_panel", "show_toolbar",
                  "show_statusbar", "compact_strips", "streamlined", "auto_levels", "peak_hold",
                  "check_updates"):
            setattr(self, f, bool(getattr(self, f)))
        self.update_skip = self.update_skip if isinstance(self.update_skip, str) and \
            len(self.update_skip) < 64 else ""
        if not (self.show_spectrum or self.show_waterfall or self.show_panel):
            self.show_panel = True
        self.geometry = self.geometry if isinstance(self.geometry, str) and len(self.geometry) < 4096 else ""
        self.splitter = self.splitter if isinstance(self.splitter, str) and len(self.splitter) < 4096 else ""
        self.tab = self.tab if isinstance(self.tab, int) and 0 <= self.tab < 30 else 0
        try:
            self.text_scale = min(2.0, max(0.8, float(self.text_scale)))
            self.smeter_s9 = min(0.0, max(-140.0, float(self.smeter_s9)))
        except (TypeError, ValueError):
            self.text_scale, self.smeter_s9 = d.text_scale, d.smeter_s9
        self.smeter = bool(self.smeter)
        for f in ("spectrum_receiver", "waterfall_receiver"):
            v = getattr(self, f)
            setattr(self, f, v if isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= 8 else 1)
        self.fonts = clean_fonts(self.fonts)
        hidden = {}
        if isinstance(self.hidden_columns, dict):
            for k, v in list(self.hidden_columns.items())[:64]:
                if isinstance(k, str) and 0 < len(k) <= 64 and isinstance(v, list):
                    keys = [x for x in v if isinstance(x, str) and 0 < len(x) <= 64][:64]
                    if keys:
                        hidden[k] = keys
        self.hidden_columns = hidden
        self.language = self.language if isinstance(self.language, str) and \
            re.fullmatch(r"[a-z]{0,3}(_[A-Z]{2})?", self.language) else ""
        return self

    @classmethod
    def path(cls) -> Path:
        return user_config_dir() / "view.json"

    @classmethod
    def load(cls, path: Path | None = None) -> "ViewSettings":
        p = path or cls.path()
        try:
            if p.stat().st_size > 256 * 1024:
                return cls()
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls()
        if not isinstance(data, dict):
            return cls()
        data = migrate(data)
        names = {f.name: f for f in fields(cls)}
        kwargs = {}
        for k, v in data.items():
            f = names.get(k)
            if f is None:
                continue
            default = getattr(cls(), k)
            if isinstance(default, bool):
                if isinstance(v, bool):
                    kwargs[k] = v
            elif isinstance(default, (int, float)) and not isinstance(default, bool):
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    kwargs[k] = type(default)(v)
            elif isinstance(v, type(default)):
                kwargs[k] = v
        return cls(**kwargs).validate()

    def save(self, path: Path | None = None) -> None:
        p = path or self.path()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")
        os.replace(tmp, p)
