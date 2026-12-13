"""Frequency calibration (#8) and spur blacklist (#9) dialogs."""

from __future__ import annotations

import numpy as np
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from ..calibrate import MAX_SPURS, clean_spurs, find_spurs

# Steady carriers that make good references (NOAA weather radio in North America; broadcast and
# beacon carriers vary by country, so the user can type any frequency).
REFERENCES = (("NOAA Weather 162.400 MHz", 162.400e6), ("NOAA Weather 162.425 MHz", 162.425e6),
              ("NOAA Weather 162.450 MHz", 162.450e6), ("NOAA Weather 162.475 MHz", 162.475e6),
              ("NOAA Weather 162.500 MHz", 162.500e6), ("NOAA Weather 162.525 MHz", 162.525e6),
              ("NOAA Weather 162.550 MHz", 162.550e6))


class CalibrationDialog(QDialog):
    """Measure where a known steady carrier appears and correct the dongle's ppm error."""

    def __init__(self, engine, config, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Calibrate frequency")
        self.engine, self.config = engine, config
        self.preset = QComboBox()
        self.preset.addItem("Type a frequency…", 0.0)
        for label, hz in REFERENCES:
            self.preset.addItem(label, hz)
        self.freq = QDoubleSpinBox(decimals=4, minimum=1, maximum=6000, suffix=" MHz")
        self.freq.setValue(162.55)
        self.preset.currentIndexChanged.connect(self._on_preset)
        self.measure_btn = QPushButton("Measure")
        self.measure_btn.clicked.connect(self.measure)
        self.apply_btn = QPushButton("Apply correction")
        self.apply_btn.setEnabled(False)
        self.apply_btn.clicked.connect(self.apply_correction)
        self.result_label = QLabel("Tune so the reference is inside the received band (for example add or "
                             "listen to a channel near it), then press Measure. A station with a steady "
                             "carrier is needed: a weather broadcast, a beacon or an AM station.")
        self.result_label.setWordWrap(True)
        self.current = QLabel(f"Current correction: {config.radio.ppm} ppm")
        form = QFormLayout()
        form.addRow("Reference", self.preset)
        form.addRow("Frequency", self.freq)
        row = QHBoxLayout()
        row.addWidget(self.measure_btn)
        row.addWidget(self.apply_btn)
        row.addStretch(1)
        close = QDialogButtonBox(QDialogButtonBox.Close)
        close.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addLayout(row)
        lay.addWidget(self.current)
        lay.addWidget(self.result_label)
        lay.addWidget(close)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._poll)
        self._suggested = None

    def _on_preset(self) -> None:
        hz = self.preset.currentData()
        if hz:
            self.freq.setValue(hz / 1e6)

    def measure(self) -> None:
        if not self.engine.running:
            self.result_label.setText("Start receiving first (F5).")
            return
        self.apply_btn.setEnabled(False)
        self.measure_btn.setEnabled(False)
        self.result_label.setText("Measuring…")
        self.engine.measure_reference(self.freq.value() * 1e6, 2.0)
        self._timer.start(100)

    def _poll(self) -> None:
        r = self.engine.measure_result
        if r is None:
            if not self.engine.running:
                self._timer.stop()
                self.measure_btn.setEnabled(True)
                self.result_label.setText("Receiving stopped before the measurement finished.")
            return
        self._timer.stop()
        self.measure_btn.setEnabled(True)
        if "error" in r:
            self.result_label.setText(r["error"])
            return
        self._suggested = r["suggested_ppm"]
        self.result_label.setText(
            f"The carrier appeared {r['offset_hz']:+.1f} Hz from {r['freq'] / 1e6:.4f} MHz "
            f"({r['ppm']:+.2f} ppm; {r['snr_db']:.0f} dB above the noise). "
            + ("Already within 0.5 ppm: no change needed." if abs(r["ppm"]) < 0.5 else
               f"Suggested correction: {self._suggested} ppm."))
        self.apply_btn.setEnabled(abs(r["ppm"]) >= 0.5)

    def apply_correction(self) -> None:
        if self._suggested is None:
            return
        self.config.radio.ppm = int(max(-500, min(500, self._suggested)))
        self.engine.radio_changed()
        self.current.setText(f"Current correction: {self.config.radio.ppm} ppm")
        self.apply_btn.setEnabled(False)
        self.result_label.setText("Applied. Measure again to check: the error should now be close to 0 ppm.")

    def closeEvent(self, ev) -> None:
        self._timer.stop()
        super().closeEvent(ev)


class SpurDialog(QDialog):
    """The spur (birdie) blacklist: frequencies the receiver itself generates."""

    def __init__(self, config, spectrum=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Spurs (birdies)")
        self.config = config
        self.spectrum = spectrum
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["Frequency (MHz)", "Width (kHz)"])
        self.table.horizontalHeader().setStretchLastSection(True)
        for f, w in config.spurs:
            self._add_row(f, w)
        add = QPushButton("Add")
        add.clicked.connect(lambda: self._add_row(146e6, 2000))
        remove = QPushButton("Remove")
        remove.clicked.connect(self._remove)
        learn = QPushButton("Learn from the spectrum")
        learn.setToolTip("Find narrow peaks in the current averaged spectrum. Do this with the antenna "
                         "disconnected (or on a quiet band) so only the receiver's own spurs show.")
        learn.clicked.connect(self.learn)
        self.note = QLabel("Spurs are notched out of any channel they fall in, and searching ignores them.")
        self.note.setWordWrap(True)
        row = QHBoxLayout()
        for b in (add, remove, learn):
            row.addWidget(b)
        row.addStretch(1)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(self.table)
        lay.addLayout(row)
        lay.addWidget(self.note)
        lay.addWidget(buttons)
        self.resize(420, 420)

    def _add_row(self, f: float, w: float) -> None:
        if self.table.rowCount() >= MAX_SPURS:
            return
        r = self.table.rowCount()
        self.table.insertRow(r)
        self.table.setItem(r, 0, QTableWidgetItem(f"{f / 1e6:.6f}"))
        self.table.setItem(r, 1, QTableWidgetItem(f"{w / 1e3:g}"))

    def _remove(self) -> None:
        for r in sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True):
            self.table.removeRow(r)

    def learn(self) -> None:
        sp = self.spectrum
        avg = getattr(sp, "_avg", None) if sp is not None else None
        if avg is None or len(avg) < 16:
            self.note.setText("No spectrum yet: start receiving first.")
            return
        freqs = sp._freq_axis(len(avg)) * 1e6
        found = find_spurs(np.asarray(avg), freqs)
        existing = {round(float(self.table.item(r, 0).text()) * 1e6) for r in range(self.table.rowCount())
                    if self.table.item(r, 0)}
        added = 0
        for f, w in found:
            if all(abs(f - e) > w for e in existing):
                self._add_row(f, w)
                added += 1
        self.note.setText(f"Found {len(found)} spur(s); {added} added." if found else
                          "No narrow peaks stand out of the noise here.")

    def spurs(self) -> list[list[float]]:
        rows = []
        for r in range(self.table.rowCount()):
            try:
                rows.append([float(self.table.item(r, 0).text()) * 1e6, float(self.table.item(r, 1).text()) * 1e3])
            except (AttributeError, ValueError):
                continue
        return clean_spurs(rows)

    def accept(self) -> None:
        self.config.spurs = self.spurs()
        super().accept()
