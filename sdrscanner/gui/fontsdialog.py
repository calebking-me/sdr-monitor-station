"""View > Fonts: the font (and size) of each kind of text."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QGridLayout, QLabel, QPushButton, QVBoxLayout,
)

from . import appearance

SAMPLES = {"ui": "Start  ·  Add channel  ·  Radio settings",
           "names": "Fire Dispatch   Marine 16   NOAA Weather",
           "numbers": "152.0300 MHz   −38.0 dBFS   CTCSS 100.0",
           "logs": "12:01:33  TG 17500 ← 1234567  ACARS .N123AB"}


class FontsDialog(QDialog):
    """A font and a size for each kind of text; "the appearance's own" follows the chosen appearance."""

    def __init__(self, appearance_key: str, fonts: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Fonts")
        self.appearance_key = appearance_key
        own = appearance.APPEARANCES.get(appearance_key, appearance.APPEARANCES["original"])["fonts"]
        families = appearance.available_families()
        self.family: dict[str, QComboBox] = {}
        self.scale: dict[str, QComboBox] = {}
        self.sample: dict[str, QLabel] = {}
        grid = QGridLayout()
        grid.addWidget(QLabel("<b>Text</b>"), 0, 0)
        grid.addWidget(QLabel("<b>Font</b>"), 0, 1)
        grid.addWidget(QLabel("<b>Size</b>"), 0, 2)
        for row, (role, label, help_text) in enumerate(appearance.FONT_ROLES, start=1):
            name = QLabel(label)
            name.setToolTip(help_text)
            fam = QComboBox()
            fam.setMinimumWidth(230)
            default = own.get(role) or ("the interface font" if role != "ui" else "the system font")
            fam.addItem(f"Appearance's own ({default})", "")
            for f in families:
                fam.addItem(f, f)
            fam.setToolTip(help_text)
            size = QComboBox()
            for sc in appearance.FONT_SCALES:
                size.addItem(f"{round(sc * 100)}%", sc)
            cur = fonts.get(role, {}) if isinstance(fonts, dict) else {}
            fam.setCurrentIndex(max(0, fam.findData(cur.get("family", ""))))
            size.setCurrentIndex(max(0, size.findData(float(cur.get("scale", 1.0)))))
            sample = QLabel(SAMPLES[role])
            sample.setTextFormat(Qt.PlainText)
            sample.setMinimumWidth(300)
            fam.currentIndexChanged.connect(lambda _i, r=role: self._preview(r))
            size.currentIndexChanged.connect(lambda _i, r=role: self._preview(r))
            self.family[role], self.scale[role], self.sample[role] = fam, size, sample
            grid.addWidget(name, row, 0)
            grid.addWidget(fam, row, 1)
            grid.addWidget(size, row, 2)
            grid.addWidget(sample, row, 3)
        reset = QPushButton("Use the appearance's fonts")
        reset.clicked.connect(self.reset)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.addButton(reset, QDialogButtonBox.ResetRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        note = QLabel(f"Fonts for the {appearance.label(appearance_key)} appearance's kinds of text. "
                      "Overall text size is under View > Text size. Bundled fonts: Inter, Inter Display, "
                      "JetBrains Mono, Carlito and DejaVu.")
        note.setWordWrap(True)
        lay = QVBoxLayout(self)
        lay.addWidget(note)
        lay.addLayout(grid)
        lay.addWidget(buttons)
        for role in self.family:
            self._preview(role)

    def _preview(self, role: str) -> None:
        fonts = appearance.effective_fonts(self.appearance_key, self.result_fonts())
        fam, scale = fonts[role]
        f = QFont(self.font())
        if fam:
            f.setFamily(fam)
        f.setPointSizeF(max(5.0, self.font().pointSizeF() * scale))
        self.sample[role].setFont(f)

    def reset(self) -> None:
        for role in self.family:
            self.family[role].setCurrentIndex(0)
            self.scale[role].setCurrentIndex(self.scale[role].findData(1.0))

    def result_fonts(self) -> dict:
        return appearance.clean_fonts({role: {"family": self.family[role].currentData() or "",
                                              "scale": self.scale[role].currentData()}
                                       for role in self.family})
