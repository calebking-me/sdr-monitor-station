"""Dialogs: extra receivers (#11) and the talkgroup list with trunking settings (#18-#22)."""

from __future__ import annotations

import dataclasses
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog, QFormLayout, QGroupBox,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QMessageBox, QPushButton, QSpinBox, QTableWidget,
    QTableWidgetItem, QVBoxLayout,
)

from ..config import (
    MAX_RECEIVERS, RTL_SAMPLE_RATES, SOURCE_RTLSDR, SOURCE_RTLTCP, SOURCE_SOAPY, SOURCE_SPYSERVER, RadioConfig,
)
from ..trunking import TalkgroupDB, Talkgroup, TrunkSettings

RECEIVER_SOURCES = ((SOURCE_RTLSDR, "RTL-SDR (USB)"), (SOURCE_RTLTCP, "rtl_tcp server"),
                    (SOURCE_SOAPY, "SoapySDR device"), (SOURCE_SPYSERVER, "SpyServer"))


class ReceiversDialog(QDialog):
    """Extra dongles / servers received at the same time as the main one."""

    def __init__(self, receivers: list[RadioConfig], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Extra receivers")
        self.items = [dataclasses.replace(r) for r in receivers]
        self.list = QListWidget()
        self.list.currentRowChanged.connect(self._show)
        add = QPushButton("Add")
        add.clicked.connect(self._add)
        rm = QPushButton("Remove")
        rm.clicked.connect(self._remove)
        self.source = QComboBox()
        for key, label in RECEIVER_SOURCES:
            self.source.addItem(label, key)
        self.device = QSpinBox(minimum=0, maximum=15)
        self.host = QLineEdit()
        self.port = QSpinBox(minimum=1, maximum=65535)
        self.args = QLineEdit()
        self.args.setPlaceholderText("SoapySDR: driver=airspy")
        self.rate = QComboBox()
        for sr in RTL_SAMPLE_RATES:
            self.rate.addItem(f"{sr / 1e6:.3f} MS/s", float(sr))
        self.agc = QCheckBox("Automatic gain")
        self.gain = QDoubleSpinBox(decimals=1, minimum=0, maximum=60, suffix=" dB")
        self.ppm = QSpinBox(minimum=-500, maximum=500, suffix=" ppm")
        form = QFormLayout()
        form.addRow("Source", self.source)
        form.addRow("Device index", self.device)
        form.addRow("Host", self.host)
        form.addRow("Port", self.port)
        form.addRow("SoapySDR arguments", self.args)
        form.addRow("Sample rate", self.rate)
        form.addRow("", self.agc)
        form.addRow("Gain", self.gain)
        form.addRow("Correction", self.ppm)
        note = QLabel("Each extra receiver takes the band with the most channels it can cover; the main "
                      "receiver keeps the rest (and scans them if scanning is on). Trunked calls go to whichever "
                      "receiver covers them. Up to 3 extra receivers; each needs its own CPU time.")
        note.setWordWrap(True)
        left = QVBoxLayout()
        left.addWidget(self.list)
        row = QHBoxLayout()
        row.addWidget(add)
        row.addWidget(rm)
        left.addLayout(row)
        right = QVBoxLayout()
        right.addLayout(form)
        right.addWidget(note)
        cols = QHBoxLayout()
        cols.addLayout(left, 1)
        cols.addLayout(right, 2)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(cols)
        lay.addWidget(buttons)
        self._current = -1
        for i, _r in enumerate(self.items):
            self.list.addItem(f"Receiver {i + 2}")
        if self.items:
            self.list.setCurrentRow(0)
        self._sync()

    def _sync(self) -> None:
        on = self._current >= 0
        for w in (self.source, self.device, self.host, self.port, self.args, self.rate, self.agc, self.gain,
                  self.ppm):
            w.setEnabled(on)

    def _store(self) -> None:
        if not 0 <= self._current < len(self.items):
            return
        r = self.items[self._current]
        r.source = self.source.currentData()
        r.device_index = self.device.value()
        r.tcp_host = self.host.text().strip() or "127.0.0.1"
        r.tcp_port = self.port.value()
        r.soapy_args = " ".join(self.args.text().split())[:256]
        r.sample_rate = float(self.rate.currentData())
        r.agc = self.agc.isChecked()
        r.gain_db = self.gain.value()
        r.ppm = self.ppm.value()

    def _show(self, i: int) -> None:
        self._store()
        self._current = i
        self._sync()
        if not 0 <= i < len(self.items):
            return
        r = self.items[i]
        self.source.setCurrentIndex(max(0, self.source.findData(r.source)))
        self.device.setValue(r.device_index)
        self.host.setText(r.tcp_host)
        self.port.setValue(r.tcp_port)
        self.args.setText(r.soapy_args)
        self.rate.setCurrentIndex(max(0, self.rate.findData(float(r.sample_rate))))
        self.agc.setChecked(r.agc)
        self.gain.setValue(r.gain_db)
        self.ppm.setValue(r.ppm)

    def _add(self) -> None:
        if len(self.items) >= MAX_RECEIVERS - 1:
            return
        self._store()
        self.items.append(RadioConfig(device_index=len(self.items) + 1))
        self.list.addItem(f"Receiver {len(self.items) + 1}")
        self.list.setCurrentRow(len(self.items) - 1)

    def _remove(self) -> None:
        i = self.list.currentRow()
        if 0 <= i < len(self.items):
            self._current = -1
            del self.items[i]
            self.list.clear()
            for k in range(len(self.items)):
                self.list.addItem(f"Receiver {k + 2}")
            self.list.setCurrentRow(min(i, len(self.items) - 1))
            self._sync()

    def result_receivers(self) -> list[RadioConfig]:
        self._store()
        return self.items


COLS = ("Talkgroup", "Name", "Tag", "Priority", "Record", "Alert", "Lock out", "Receiver", "Output device",
        "Heard", "Last heard")


class TalkgroupDialog(QDialog):
    def __init__(self, db: TalkgroupDB, settings: TrunkSettings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Talkgroups and trunking")
        self.resize(980, 620)
        self.groups = {t.tg: dataclasses.replace(t) for t in db.by_tg.values()}
        self.table = QTableWidget(0, len(COLS))
        self.table.setHorizontalHeaderLabels(COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.only_unknown = QCheckBox("Only unknown (heard, not in your list)")
        self.only_unknown.toggled.connect(self._fill)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Filter")
        self.search.textChanged.connect(self._fill)
        imp = QPushButton("Import CSV…")
        imp.setToolTip("RadioReference talkgroup export (Decimal, Alpha Tag, Description, Tag...) or a simple "
                       "talkgroup,name list")
        imp.clicked.connect(self._import)
        add = QPushButton("Add")
        add.clicked.connect(self._add)
        rm = QPushButton("Remove selected")
        rm.clicked.connect(self._remove)
        top = QHBoxLayout()
        top.addWidget(self.search, 1)
        top.addWidget(self.only_unknown)
        top.addWidget(imp)
        top.addWidget(add)
        top.addWidget(rm)
        s = settings
        box = QGroupBox("Trunking")
        self.follow = QCheckBox("Follow voice grants (decoders that report them, e.g. DMR Tier III)")
        self.follow.setChecked(s.follow)
        self.sq = QDoubleSpinBox(decimals=0, minimum=-120, maximum=0, suffix=" dBFS")
        self.sq.setValue(s.follow_squelch_db)
        self.maxf = QSpinBox(minimum=1, maximum=16)
        self.maxf.setValue(s.max_follows)
        self.hold = QDoubleSpinBox(decimals=1, minimum=0.2, maximum=30, suffix=" s")
        self.hold.setValue(s.hold_s)
        self.log_unknown = QCheckBox("Add talkgroups not in the list as 'unknown'")
        self.log_unknown.setChecked(s.log_unknown)
        self.follow_unknown = QCheckBox("Follow unknown talkgroups")
        self.follow_unknown.setChecked(s.follow_unknown)
        self.rec_unknown = QCheckBox("Record unknown talkgroups")
        self.rec_unknown.setChecked(s.record_unknown)
        f = QFormLayout(box)
        f.addRow("", self.follow)
        f.addRow("Squelch of followed calls", self.sq)
        f.addRow("Calls followed at once (per receiver)", self.maxf)
        f.addRow("End a call after", self.hold)
        f.addRow("", self.log_unknown)
        f.addRow("", self.follow_unknown)
        f.addRow("", self.rec_unknown)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(self.table, 1)
        lay.addWidget(box)
        lay.addWidget(buttons)
        self._rows: list[int] = []
        self._fill()

    def _fill(self) -> None:
        self._read_table()
        flt = self.search.text().strip().lower()
        rows = []
        for t in sorted(self.groups.values(), key=lambda t: t.tg):
            if self.only_unknown.isChecked() and not t.unknown:
                continue
            if flt and flt not in f"{t.tg} {t.name} {t.tag}".lower():
                continue
            rows.append(t)
        rows = rows[:5000]
        self.table.setRowCount(len(rows))
        self._rows = [t.tg for t in rows]
        for i, t in enumerate(rows):
            tg = QTableWidgetItem(str(t.tg))
            tg.setFlags(tg.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(i, 0, tg)
            self.table.setItem(i, 1, QTableWidgetItem(t.name))
            self.table.setItem(i, 2, QTableWidgetItem(t.tag))
            self.table.setItem(i, 3, QTableWidgetItem(str(t.priority)))
            for col, val in ((4, t.record), (5, t.alert), (6, t.lockout)):
                it = QTableWidgetItem()
                it.setFlags((it.flags() | Qt.ItemIsUserCheckable) & ~Qt.ItemIsEditable)
                it.setCheckState(Qt.Checked if val else Qt.Unchecked)
                self.table.setItem(i, col, it)
            self.table.setItem(i, 7, QTableWidgetItem(str(t.receiver) if t.receiver else "any"))
            self.table.setItem(i, 8, QTableWidgetItem(t.audio_device))
            for col, text in ((9, str(t.count) if t.count else ""),
                              (10, datetime.fromtimestamp(t.last_seen).strftime("%Y-%m-%d %H:%M")
                               if t.last_seen else "")):
                it = QTableWidgetItem(text)
                it.setFlags(it.flags() & ~Qt.ItemIsEditable)
                self.table.setItem(i, col, it)

    def _read_table(self) -> None:
        for i, tg in enumerate(getattr(self, "_rows", [])):
            t = self.groups.get(tg)
            if t is None or self.table.item(i, 1) is None:
                continue
            name = self.table.item(i, 1).text().strip()[:64]
            if name != t.name:
                t.name, t.unknown = name, False
            t.tag = self.table.item(i, 2).text().strip()[:32]
            try:
                t.priority = min(10, max(1, int(self.table.item(i, 3).text())))
            except ValueError:
                pass
            t.record = self.table.item(i, 4).checkState() == Qt.Checked
            t.alert = self.table.item(i, 5).checkState() == Qt.Checked
            t.lockout = self.table.item(i, 6).checkState() == Qt.Checked
            rv = self.table.item(i, 7).text().strip().lower()
            t.receiver = int(rv) if rv.isdigit() and 1 <= int(rv) <= MAX_RECEIVERS else 0
            t.audio_device = self.table.item(i, 8).text().strip()[:256]

    def _import(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import talkgroups", "", "CSV files (*.csv *.txt);;All files (*)")
        if not path:
            return
        try:
            p = Path(path)
            if p.stat().st_size > 8 * 1024 * 1024:
                raise OSError("file too large")
            text = p.read_text(encoding="utf-8-sig", errors="replace")
        except OSError as e:
            QMessageBox.warning(self, "Import talkgroups", f"Could not read the file:\n{e}")
            return
        self._read_table()
        db = TalkgroupDB(list(self.groups.values()))
        n, problems = db.import_csv(text)
        self.groups = db.by_tg
        self._fill()
        box = QMessageBox(QMessageBox.Information, "Import talkgroups",
                          f"Imported {n} talkgroup(s)." + (f"\n{len(problems)} line(s) skipped." if problems else ""),
                          QMessageBox.Ok, self)
        box.setTextFormat(Qt.PlainText)
        if problems:
            box.setDetailedText("\n".join(problems))
        box.exec()

    def _add(self) -> None:
        self._read_table()
        tg = max(self.groups, default=0) + 1
        self.groups[tg] = Talkgroup(tg, name="New talkgroup")
        self._fill()

    def _remove(self) -> None:
        self._read_table()
        for r in sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True):
            if r < len(self._rows):
                self.groups.pop(self._rows[r], None)
        self._fill()

    def result_db(self) -> TalkgroupDB:
        self._read_table()
        return TalkgroupDB(list(self.groups.values()))

    def result_settings(self) -> TrunkSettings:
        return TrunkSettings(follow=self.follow.isChecked(), follow_squelch_db=self.sq.value(),
                             max_follows=self.maxf.value(), hold_s=self.hold.value(),
                             log_unknown=self.log_unknown.isChecked(), follow_unknown=self.follow_unknown.isChecked(),
                             record_unknown=self.rec_unknown.isChecked())

