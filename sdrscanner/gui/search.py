"""Search tab (#13, #14): sweep a range for activity, then turn finds into channels."""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QDoubleSpinBox, QHBoxLayout, QHeaderView, QLabel, QPushButton, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from ..search import MAX_LOCKOUTS, Hit, SearchSettings

COLUMNS = ("Frequency (MHz)", "Level (dBFS)", "Above floor (dB)", "Width (kHz)", "Seen", "First", "Last",
           "Channel")


class _Num(QTableWidgetItem):
    """Sorts by number, not text."""

    def __init__(self, text: str, value: float):
        super().__init__(text)
        self.value = value

    def __lt__(self, other):
        return self.value < getattr(other, "value", 0)


class SearchPanel(QWidget):
    addChannel = Signal(object)             # Hit
    listen = Signal(float)                  # Hz
    startRequested = Signal(object)         # SearchSettings
    stopRequested = Signal()

    def __init__(self, settings: SearchSettings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.start = QDoubleSpinBox(decimals=4, minimum=0.1, maximum=6000, suffix=" MHz")
        self.stop = QDoubleSpinBox(decimals=4, minimum=0.1, maximum=6000, suffix=" MHz")
        self.step = QDoubleSpinBox(decimals=2, minimum=0.1, maximum=1000, suffix=" kHz")
        self.dwell = QDoubleSpinBox(decimals=2, minimum=0.1, maximum=10, singleStep=0.1, suffix=" s")
        self.threshold = QDoubleSpinBox(decimals=0, minimum=3, maximum=60, suffix=" dB")
        self.start.setValue(settings.start_hz / 1e6)
        self.stop.setValue(settings.stop_hz / 1e6)
        self.step.setValue(settings.step_hz / 1e3)
        self.dwell.setValue(settings.dwell_s)
        self.threshold.setValue(settings.threshold_db)
        for w, tip in ((self.start, "Lowest frequency searched"), (self.stop, "Highest frequency searched"),
                       (self.step, "Channel raster: finds are rounded to this step"),
                       (self.dwell, "Time on each tuning (longer catches shorter transmissions)"),
                       (self.threshold, "How far above the local noise floor counts as a signal")):
            w.setToolTip(tip)
            w.setAccessibleName(tip)
        self.go = QPushButton("Start search")
        self.go.setCheckable(True)
        self.go.toggled.connect(self._toggle)
        self.status = QLabel("")
        top = QHBoxLayout()
        for label, w in (("From", self.start), ("to", self.stop), ("step", self.step), ("dwell", self.dwell),
                         ("threshold", self.threshold)):
            top.addWidget(QLabel(label))
            top.addWidget(w)
        top.addWidget(self.go)
        top.addStretch(1)

        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSortingEnabled(True)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        self.table.cellDoubleClicked.connect(lambda r, _c: self._emit_listen(r))
        self.btn_add = QPushButton("Add as channel")
        self.btn_add.clicked.connect(self._add)
        self.btn_listen = QPushButton("Listen")
        self.btn_listen.clicked.connect(lambda: self._emit_listen(self.table.currentRow()))
        self.btn_lock = QPushButton("Lock out frequency")
        self.btn_lock.setToolTip("Never report this frequency again (e.g. a pager or data transmitter)")
        self.btn_lock.clicked.connect(self._lock)
        self.btn_clear = QPushButton("Clear")
        self.btn_clear.clicked.connect(self._clear)
        bottom = QHBoxLayout()
        for b in (self.btn_add, self.btn_listen, self.btn_lock, self.btn_clear):
            bottom.addWidget(b)
        bottom.addWidget(self.status, 1)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.addLayout(top)
        lay.addWidget(self.table)
        lay.addLayout(bottom)
        self._hits: dict[float, Hit] = {}
        self.cleared = False

    def current_settings(self) -> SearchSettings:
        s = self.settings
        s.start_hz = self.start.value() * 1e6
        s.stop_hz = self.stop.value() * 1e6
        if s.stop_hz <= s.start_hz:
            s.start_hz, s.stop_hz = s.stop_hz, s.start_hz + 1e6
        s.step_hz = self.step.value() * 1e3
        s.dwell_s = self.dwell.value()
        s.threshold_db = self.threshold.value()
        return s

    def _toggle(self, on: bool) -> None:
        self.go.setText("Stop search" if on else "Start search")
        if on:
            self.startRequested.emit(self.current_settings())
        else:
            self.stopRequested.emit()

    def set_running(self, on: bool) -> None:
        self.go.blockSignals(True)
        self.go.setChecked(on)
        self.go.setText("Stop search" if on else "Start search")
        self.go.blockSignals(False)

    def update_hits(self, hits: list[Hit], sweeps: int, step: int, steps: int) -> None:
        self.status.setText(f"sweep {sweeps + 1}, step {step + 1}/{steps} · {len(hits)} frequencies found")
        changed = {h.frequency: h for h in hits}
        if changed == self._hits:
            return
        self._hits = changed
        selected = self._selected_freq()
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(hits))
        for r, h in enumerate(sorted(hits, key=lambda x: x.frequency)):
            cells = (_Num(f"{h.frequency / 1e6:.4f}", h.frequency), _Num(f"{h.level_db:.0f}", h.level_db),
                     _Num(f"{h.snr_db:.0f}", h.snr_db), _Num(f"{h.width_hz / 1e3:.1f}", h.width_hz),
                     _Num(str(h.count), h.count), _Num(datetime.fromtimestamp(h.first).strftime("%H:%M:%S"), h.first),
                     _Num(datetime.fromtimestamp(h.last).strftime("%H:%M:%S"), h.last), QTableWidgetItem(h.channel))
            cells[0].setData(Qt.UserRole, h.frequency)
            for c, item in enumerate(cells):
                self.table.setItem(r, c, item)
            if h.frequency == selected:
                self.table.selectRow(r)
        self.table.setSortingEnabled(True)

    def _selected_freq(self):
        r = self.table.currentRow()
        item = self.table.item(r, 0) if r >= 0 else None
        return item.data(Qt.UserRole) if item is not None else None

    def _hit(self, row: int):
        item = self.table.item(row, 0) if row >= 0 else None
        return self._hits.get(item.data(Qt.UserRole)) if item is not None else None

    def _add(self) -> None:
        for r in sorted({i.row() for i in self.table.selectedIndexes()}):
            h = self._hit(r)
            if h is not None:
                self.addChannel.emit(h)

    def _emit_listen(self, row: int) -> None:
        h = self._hit(row)
        if h is not None:
            self.listen.emit(h.frequency)

    def _lock(self) -> None:
        for r in sorted({i.row() for i in self.table.selectedIndexes()}):
            h = self._hit(r)
            if h is not None and len(self.settings.lockouts) < MAX_LOCKOUTS:
                self.settings.lockouts.append([h.frequency, max(self.settings.step_hz, 2_000.0)])
        self.status.setText(f"{len(self.settings.lockouts)} frequencies locked out of the search")

    def _clear(self) -> None:
        self.cleared = True
        self._hits = {}
        self.table.setRowCount(0)
