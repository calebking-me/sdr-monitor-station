"""Channel dialog pages: audio processing (#1-#7) and scanning & recording options (#15, #16, #39)."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QGridLayout, QHBoxLayout, QLabel, QSlider, QSpinBox, QWidget,
)

from ..config import MAX_NOTCHES, MAX_PRE_ROLL, MAX_SCAN_DWELL, ChannelConfig


def _strength_slider(value: float) -> tuple[QSlider, QLabel, QWidget]:
    s = QSlider(Qt.Horizontal)
    s.setRange(0, 100)
    s.setValue(int(round(value * 100)))
    lbl = QLabel()
    lbl.setMinimumWidth(36)

    def show(v: int) -> None:
        lbl.setText("off" if v == 0 else f"{v}%")
    s.valueChanged.connect(show)
    show(s.value())
    box = QWidget()
    row = QHBoxLayout(box)
    row.setContentsMargins(0, 0, 0, 0)
    row.addWidget(s, 1)
    row.addWidget(lbl)
    return s, lbl, box


class ProcessingPage(QWidget):
    """Noise reduction, notches, EQ, levelling and voice squelch for one channel."""

    def __init__(self, cfg: ChannelConfig, parent=None):
        super().__init__(parent)
        self.nr, _, nr_box = _strength_slider(cfg.nr)
        self.nr.setAccessibleName("Audio noise reduction strength")
        self.nr.setToolTip("Reduces steady background hiss in the audio. Higher removes more noise but "
                           "can make weak voices sound processed.")
        self.if_nr, _, if_box = _strength_slider(cfg.if_nr)
        self.if_nr.setAccessibleName("IF noise reduction strength")
        self.if_nr.setToolTip("Reduces noise before demodulation: most useful for SSB and weak AM. "
                              "Carriers are kept.")
        self.auto_notch = QCheckBox("Remove steady tones and heterodynes automatically")
        self.auto_notch.setChecked(cfg.auto_notch)
        self.level = QCheckBox("Level loudness (quiet and loud stations come out alike)")
        self.level.setChecked(cfg.level)
        self.vad = QCheckBox("Voice squelch: open only on speech, not on any carrier")
        self.vad.setChecked(cfg.vad)
        self.vad.setToolTip("Keeps the channel shut on data, tones and noise strong enough to open the "
                            "normal squelch. The first fraction of a second of speech may be clipped.")

        self.eq = []
        eq_box = QWidget()
        eq_row = QHBoxLayout(eq_box)
        eq_row.setContentsMargins(0, 0, 0, 0)
        for label, value in (("Low", cfg.eq_low_db), ("Mid", cfg.eq_mid_db), ("High", cfg.eq_high_db)):
            sb = QDoubleSpinBox(decimals=1, minimum=-12, maximum=12, singleStep=1, suffix=" dB")
            sb.setValue(value)
            sb.setAccessibleName(f"Equaliser {label.lower()}")
            eq_row.addWidget(QLabel(label))
            eq_row.addWidget(sb)
            self.eq.append(sb)

        self.notch_rows = []
        grid_box = QWidget()
        grid = QGridLayout(grid_box)
        grid.setContentsMargins(0, 0, 0, 0)
        for col, title in enumerate(("", "Frequency", "Width", "Depth")):
            grid.addWidget(QLabel(title), 0, col)
        for i in range(MAX_NOTCHES):
            on = QCheckBox()
            f = QDoubleSpinBox(decimals=0, minimum=50, maximum=23_900, singleStep=10, suffix=" Hz")
            w = QDoubleSpinBox(decimals=0, minimum=5, maximum=2_000, singleStep=10, suffix=" Hz")
            d = QDoubleSpinBox(decimals=0, minimum=3, maximum=60, singleStep=3, suffix=" dB")
            f.setValue(1000.0)
            w.setValue(80.0)
            d.setValue(30.0)
            if i < len(cfg.notches):
                on.setChecked(True)
                f.setValue(cfg.notches[i][0])
                w.setValue(cfg.notches[i][1])
                d.setValue(cfg.notches[i][2])
            for widget, name in ((on, "enabled"), (f, "frequency"), (w, "width"), (d, "depth")):
                widget.setAccessibleName(f"Notch {i + 1} {name}")
            for col, widget in enumerate((on, f, w, d)):
                grid.addWidget(widget, i + 1, col)
            self.notch_rows.append((on, f, w, d))

        form = QFormLayout(self)
        form.addRow(QLabel("<b>Noise</b>"))
        form.addRow("Noise reduction", nr_box)
        form.addRow("IF noise reduction", if_box)
        form.addRow("", self.auto_notch)
        form.addRow(QLabel("<b>Manual notches</b> (audio frequency)"))
        form.addRow(grid_box)
        form.addRow(QLabel("<b>Tone</b>"))
        form.addRow("Equaliser", eq_box)
        form.addRow("", self.level)
        form.addRow(QLabel("<b>Squelch</b>"))
        form.addRow("", self.vad)
        note = QLabel("Decoders always receive the unprocessed signal.")
        note.setWordWrap(True)
        form.addRow(note)

    def apply(self, c: ChannelConfig) -> None:
        c.nr = self.nr.value() / 100.0
        c.if_nr = self.if_nr.value() / 100.0
        c.auto_notch = self.auto_notch.isChecked()
        c.level = self.level.isChecked()
        c.vad = self.vad.isChecked()
        c.eq_low_db, c.eq_mid_db, c.eq_high_db = (sb.value() for sb in self.eq)
        c.notches = [[f.value(), w.value(), d.value()] for on, f, w, d in self.notch_rows if on.isChecked()]


class ScanRecordPage(QWidget):
    """Lockout, scan weighting and dwell; recording pre-/post-roll."""

    def __init__(self, cfg: ChannelConfig, parent=None):
        super().__init__(parent)
        self.lockout = QCheckBox("Lock out: skip this channel when scanning and searching")
        self.lockout.setChecked(cfg.lockout)
        self.every = QSpinBox(minimum=1, maximum=20, suffix=" pass(es)")
        self.every.setValue(cfg.scan_every)
        self.every.setToolTip("Check this channel's scan set only every Nth pass (1 = every pass). Sets with "
                              "several channels are checked as often as their most frequent channel asks.")
        self.dwell_on = QCheckBox("Own dwell time")
        self.dwell = QDoubleSpinBox(decimals=1, minimum=0, maximum=MAX_SCAN_DWELL, singleStep=0.5, suffix=" s")
        self.dwell_on.setChecked(cfg.dwell_s >= 0)
        self.dwell.setValue(max(0.0, cfg.dwell_s) if cfg.dwell_s >= 0 else 2.0)
        self.dwell.setEnabled(cfg.dwell_s >= 0)
        self.dwell_on.toggled.connect(self.dwell.setEnabled)
        dwell_box = QWidget()
        row = QHBoxLayout(dwell_box)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.dwell_on)
        row.addWidget(self.dwell, 1)
        self.pre = QDoubleSpinBox(decimals=1, minimum=0, maximum=MAX_PRE_ROLL, singleStep=0.5, suffix=" s")
        self.pre.setValue(cfg.pre_roll)
        self.pre.setToolTip("Keep this much audio from before the squelch opened in each recording")
        self.post = QDoubleSpinBox(decimals=1, minimum=0, maximum=MAX_PRE_ROLL, singleStep=0.5, suffix=" s")
        self.post.setValue(cfg.post_roll)
        self.post.setToolTip("Keep recording this long after the squelch closed")
        form = QFormLayout(self)
        form.addRow(QLabel("<b>Scanning</b>"))
        form.addRow("", self.lockout)
        form.addRow("Check every", self.every)
        form.addRow("Dwell after a transmission", dwell_box)
        self.trigger = QComboBox()
        for key, label in (("squelch", "Every transmission"), ("tone", "Only when a CTCSS/DCS tone was heard"),
                           ("decoder", "Only when a decoder on this channel decoded something")):
            self.trigger.addItem(label, key)
        self.trigger.setCurrentIndex(max(0, self.trigger.findData(cfg.record_trigger)))
        form.addRow(QLabel("<b>Recording</b>"))
        form.addRow("Keep recordings", self.trigger)
        form.addRow("Pre-roll", self.pre)
        form.addRow("Post-roll", self.post)

    def apply(self, c: ChannelConfig) -> None:
        c.lockout = self.lockout.isChecked()
        c.scan_every = self.every.value()
        c.dwell_s = self.dwell.value() if self.dwell_on.isChecked() else -1.0
        c.pre_roll = self.pre.value()
        c.post_roll = self.post.value()
        c.record_trigger = self.trigger.currentData()
