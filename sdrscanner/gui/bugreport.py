"""Report a bug: the user's description, a screenshot of the window, the logs and the program's state,
saved as one folder (and .zip) that is easy to read for a person or an AI assistant such as Claude."""

from __future__ import annotations

from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QPlainTextEdit, QVBoxLayout,
)

from ..bugreport import reports_dir

MAX_COMMENT = 20_000


def png_bytes(pixmap: QPixmap) -> bytes:
    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    pixmap.save(buf, "PNG")
    return bytes(buf.data())


class BugReportDialog(QDialog):
    """What went wrong, in the user's words, and what to include."""

    def __init__(self, screenshot: QPixmap | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Report a bug")
        self.resize(620, 560)
        intro = QLabel("Describe what went wrong. The report is saved on this computer (nothing is sent "
                       f"anywhere) in <b>{reports_dir()}</b>: share its REPORT.md and screenshot.png "
                       "(or the .zip) with whoever is helping you, such as Claude or a GitHub issue. "
                       "Passwords, tokens, keys and e-mail addresses are left out.")
        intro.setWordWrap(True)
        intro.setTextFormat(Qt.RichText)
        self.what = QPlainTextEdit()
        self.what.setPlaceholderText("What happened? Include any error message you saw.")
        self.expected = QPlainTextEdit()
        self.expected.setPlaceholderText("What did you expect to happen instead? (optional)")
        self.steps = QPlainTextEdit()
        self.steps.setPlaceholderText("How can it be made to happen again? e.g. 1. Add a second dongle "
                                      "2. Start receiving 3. … (optional)")
        for box, h in ((self.what, 120), (self.expected, 60), (self.steps, 80)):
            box.setMinimumHeight(h)
        self.include_shot = QCheckBox("A screenshot of the program's window")
        self.include_logs = QCheckBox("The logs (Messages tab, errors, program output) and recent activity")
        self.include_settings = QCheckBox("Settings: radio, receivers, channels, preferences, plugin settings")
        for c in (self.include_shot, self.include_logs, self.include_settings):
            c.setChecked(True)
        self.preview = QLabel()
        if screenshot is not None and not screenshot.isNull():
            self.preview.setPixmap(screenshot.scaledToWidth(220, Qt.SmoothTransformation))
        else:
            self.include_shot.setChecked(False)
            self.include_shot.setEnabled(False)
        form = QFormLayout()
        form.addRow("What happened:", self.what)
        form.addRow("Expected:", self.expected)
        form.addRow("Steps:", self.steps)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText("Save report")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(intro)
        lay.addLayout(form, 1)
        lay.addWidget(QLabel("<b>Include:</b>"))
        lay.addWidget(self.include_shot)
        lay.addWidget(self.preview)
        lay.addWidget(self.include_logs)
        lay.addWidget(self.include_settings)
        lay.addWidget(buttons)

    def comments(self) -> dict:
        return {"what": self.what.toPlainText().strip()[:MAX_COMMENT],
                "expected": self.expected.toPlainText().strip()[:MAX_COMMENT],
                "steps": self.steps.toPlainText().strip()[:MAX_COMMENT]}
