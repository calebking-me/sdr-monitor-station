"""Dialogs: extra receivers (#11) and the talkgroup list with trunking settings (#18-#22)."""

from __future__ import annotations

import dataclasses
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog, QFormLayout, QGroupBox,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton, QSpinBox,
    QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)

from ..config import (
    MAX_RECEIVERS, RECEIVER_ROLES, RTL_SAMPLE_RATES, SOURCE_FILE, SOURCE_RTLSDR, SOURCE_RTLTCP, SOURCE_SOAPY,
    SOURCE_SPYSERVER, RadioConfig,
)
from ..trunking import SiteDB, Talkgroup, TalkgroupDB, TrunkSettings

RECEIVER_SOURCES = ((SOURCE_RTLSDR, "RTL-SDR (USB)"), (SOURCE_RTLTCP, "rtl_tcp server"),
                    (SOURCE_SOAPY, "SoapySDR device"), (SOURCE_SPYSERVER, "SpyServer"))


def describe_radio(r: RadioConfig) -> str:
    """A short description of a receiver's source, e.g. 'RTL-SDR #1' or 'rtl_tcp 10.0.0.5:1234'."""
    if r.source == SOURCE_RTLSDR:
        return f"RTL-SDR #{r.device_index}"
    if r.source in (SOURCE_RTLTCP, SOURCE_SPYSERVER):
        kind = "rtl_tcp" if r.source == SOURCE_RTLTCP else "SpyServer"
        return f"{kind} {r.tcp_host}:{r.tcp_port}"
    if r.source == SOURCE_SOAPY:
        return f"SoapySDR {r.soapy_args}".strip()
    if r.source == SOURCE_FILE:
        return f"IQ file {Path(r.file_path).name}" if r.file_path else "IQ file"
    return r.source


class ReceiversDialog(QDialog):
    """Extra dongles / servers received at the same time as the main one.

    Each extra receiver can be turned off (it stays configured), and any of them can be made
    the main receiver: the two swap their dongle and its settings, while each position keeps
    its job (the main one gets the channel list and scanning; an extra one keeps its role).
    """

    def __init__(self, receivers: list[RadioConfig], parent=None, main: RadioConfig | None = None):
        super().__init__(parent)
        self.setWindowTitle("Extra receivers")
        self.items = [dataclasses.replace(r) for r in receivers]
        self.main = dataclasses.replace(main) if main is not None else None
        self.main_changed = False
        self.main_label = QLabel()
        self.main_label.setWordWrap(True)
        self.list = QListWidget()
        self.list.currentRowChanged.connect(self._show)
        self.list.itemChanged.connect(self._on_item_changed)
        add = QPushButton("Add")
        add.clicked.connect(self._add)
        rm = QPushButton("Remove")
        rm.clicked.connect(self._remove)
        self.make_main = QPushButton("Make main receiver")
        self.make_main.setToolTip("Swap this dongle with the main one: it takes over the channel list and "
                                  "scanning; the main dongle takes this receiver's place and role")
        self.make_main.clicked.connect(self._make_main)
        self.make_main.setVisible(self.main is not None)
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
        # The same per-dongle radio options the main receiver has (Radio > Radio settings).
        self.direct = QComboBox()
        for label, key in (("Off", "off"), ("I branch", "i"), ("Q branch (RTL-SDR Blog V3)", "q"),
                           ("Automatic: Q branch below 24 MHz", "auto")):
            self.direct.addItem(label, key)
        self.direct.setToolTip("Direct sampling receives HF (about 0.5-28.8 MHz) without an upconverter on "
                               "dongles wired for it, such as the RTL-SDR Blog V3 (Q branch)")
        self.upconv = QDoubleSpinBox(decimals=3, minimum=0, maximum=2000, singleStep=1, suffix=" MHz")
        self.upconv.setSpecialValueText("none")
        self.upconv.setToolTip("Offset of an external upconverter (e.g. 125 MHz for a Ham It Up)")
        self.bias = QCheckBox("Bias tee: power an LNA or active antenna")
        self.bias.setToolTip("Puts about 4.5 V on this dongle's antenna connector (RTL-SDR Blog dongles), e.g. "
                             "for an ADS-B LNA. Only with equipment made to be powered this way.")
        self.dcfix = QCheckBox("Remove the DC spike at the centre")
        self.iqfix = QCheckBox("Correct I/Q imbalance (mirror images)")
        self.role = QComboBox()
        for key, label in RECEIVER_ROLES.items():
            self.role.addItem(label, key)
        self.role.setToolTip("Follow trunked voice calls: this receiver takes no channels; it retunes to each "
                             "call a trunking decoder (P25, DMR Tier III) asks to follow, wherever it is")
        form = QFormLayout()
        form.addRow("Use for", self.role)
        form.addRow("Source", self.source)
        form.addRow("Device index", self.device)
        form.addRow("Host", self.host)
        form.addRow("Port", self.port)
        form.addRow("SoapySDR arguments", self.args)
        form.addRow("Sample rate", self.rate)
        form.addRow("", self.agc)
        form.addRow("Gain", self.gain)
        form.addRow("Correction", self.ppm)
        form.addRow("Direct sampling (HF)", self.direct)
        form.addRow("Upconverter offset", self.upconv)
        form.addRow("", self.bias)
        form.addRow("", self.dcfix)
        form.addRow("", self.iqfix)
        note = QLabel("Tick a receiver to use it, untick to turn it off (it keeps its settings). "
                      "Each extra receiver takes the band with the most channels it can cover; the main "
                      "receiver keeps the rest (and scans them if scanning is on). Trunked calls go to whichever "
                      "receiver covers them; a receiver used to follow trunked voice calls retunes to each call "
                      "that no other receiver covers (one dongle on the control channel, one on the voice). "
                      "Up to 3 extra receivers; each needs its own CPU time.")
        note.setWordWrap(True)
        left = QVBoxLayout()
        left.addWidget(self.main_label)
        left.addWidget(self.list)
        row = QHBoxLayout()
        row.addWidget(add)
        row.addWidget(rm)
        left.addLayout(row)
        left.addWidget(self.make_main)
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
        self._fill_list()
        if self.items:
            self.list.setCurrentRow(0)
        self._sync()

    def _label(self, i: int) -> str:
        r = self.items[i]
        job = "follows trunked calls" if r.role == "voice" else "channels"
        return f"Receiver {i + 2}: {describe_radio(r)} ({job})"

    def _fill_list(self) -> None:
        self.list.blockSignals(True)
        self.list.clear()
        for i, r in enumerate(self.items):
            it = QListWidgetItem(self._label(i))
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if r.enabled else Qt.Unchecked)
            self.list.addItem(it)
        self.list.blockSignals(False)
        if self.main is not None:
            self.main_label.setText(f"Main receiver (Receiver 1): {describe_radio(self.main)}. "
                                    "Its settings are under Radio > Radio settings.")

    def _on_item_changed(self, it) -> None:
        i = self.list.row(it)
        if 0 <= i < len(self.items):
            self.items[i].enabled = it.checkState() == Qt.Checked

    def _make_main(self) -> None:
        i = self.list.currentRow()
        if self.main is None or not 0 <= i < len(self.items):
            return
        self._store()
        if self.main.source == SOURCE_FILE:
            QMessageBox.information(self, "Make main receiver",
                                    "The main receiver plays an IQ file; extra receivers can't. Choose a "
                                    "dongle or server for the main receiver in Radio settings first.")
            return
        other = self.items[i]
        # The dongles swap; each position keeps its job (role) and the extra one stays turned on.
        self.items[i] = dataclasses.replace(self.main, role=other.role, enabled=True)
        self.main = dataclasses.replace(other, role="channels", enabled=True)
        self.main_changed = True
        self._current = -1
        self._fill_list()
        self.list.setCurrentRow(i)

    def result_main(self) -> RadioConfig | None:
        return self.main

    def _sync(self) -> None:
        on = self._current >= 0
        for w in (self.role, self.source, self.device, self.host, self.port, self.args, self.rate, self.agc,
                  self.gain, self.ppm, self.direct, self.upconv, self.bias, self.dcfix, self.iqfix, self.make_main):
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
        r.direct_sampling = self.direct.currentData()
        r.upconverter_hz = float(round(self.upconv.value() * 1e6))
        r.bias_tee = self.bias.isChecked()
        r.dc_correction = self.dcfix.isChecked()
        r.iq_correction = self.iqfix.isChecked()
        r.role = self.role.currentData()
        it = self.list.item(self._current)
        if it is not None:
            self.list.blockSignals(True)
            it.setText(self._label(self._current))
            self.list.blockSignals(False)

    def _show(self, i: int) -> None:
        self._store()
        self._current = i
        self._sync()
        if not 0 <= i < len(self.items):
            return
        r = self.items[i]
        if self.source.findData(r.source) < 0:          # e.g. a main receiver swapped in (KiwiSDR...)
            self.source.addItem(r.source, r.source)
        if self.rate.findData(float(r.sample_rate)) < 0:
            self.rate.addItem(f"{r.sample_rate / 1e6:.3f} MS/s", float(r.sample_rate))
        self.source.setCurrentIndex(max(0, self.source.findData(r.source)))
        self.device.setValue(r.device_index)
        self.host.setText(r.tcp_host)
        self.port.setValue(r.tcp_port)
        self.args.setText(r.soapy_args)
        self.rate.setCurrentIndex(max(0, self.rate.findData(float(r.sample_rate))))
        self.agc.setChecked(r.agc)
        self.gain.setValue(r.gain_db)
        self.ppm.setValue(r.ppm)
        self.direct.setCurrentIndex(max(0, self.direct.findData(r.direct_sampling)))
        self.upconv.setValue(r.upconverter_hz / 1e6)
        self.bias.setChecked(r.bias_tee)
        self.dcfix.setChecked(r.dc_correction)
        self.iqfix.setChecked(r.iq_correction)
        self.role.setCurrentIndex(max(0, self.role.findData(r.role)))

    def _add(self) -> None:
        if len(self.items) >= MAX_RECEIVERS - 1:
            return
        self._store()
        self.items.append(RadioConfig(device_index=len(self.items) + 1))
        self._fill_list()
        self.list.setCurrentRow(len(self.items) - 1)

    def _remove(self) -> None:
        i = self.list.currentRow()
        if 0 <= i < len(self.items):
            self._current = -1
            del self.items[i]
            self._fill_list()
            self.list.setCurrentRow(min(i, len(self.items) - 1))
            self._sync()

    def result_receivers(self) -> list[RadioConfig]:
        self._store()
        return self.items


COLS = ("Talkgroup", "Name", "Tag", "Category", "Priority", "Record", "Alert", "Lock out", "Encrypted", "Receiver",
        "Output device", "Heard", "Last heard")
SITE_COLS = ("System", "System ID", "RFSS", "Site", "Name", "County", "Control channels (MHz)", "Frequencies")
C_PRIO, C_REC, C_ALERT, C_LOCK, C_ENC, C_RX, C_DEV, C_HEARD, C_LAST = 4, 5, 6, 7, 8, 9, 10, 11, 12


class PasteDialog(QDialog):
    """Paste text copied from a RadioReference page (or load a file)."""

    def __init__(self, title: str, help_text: str, parent=None, system_fields: bool = False):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(760, 480)
        lay = QVBoxLayout(self)
        note = QLabel(help_text)
        note.setWordWrap(True)
        lay.addWidget(note)
        self.system = QLineEdit()
        self.system.setPlaceholderText("e.g. TACN")
        self.sysid = QLineEdit()
        self.sysid.setPlaceholderText("hex, e.g. 2A5 (optional)")
        if system_fields:
            f = QFormLayout()
            f.addRow("System name", self.system)
            f.addRow("System ID", self.sysid)
            lay.addLayout(f)
        self.text = QPlainTextEdit()
        self.text.setPlaceholderText("Paste here (Ctrl+V)")
        lay.addWidget(self.text, 1)
        load = QPushButton("Load from a file…")
        load.clicked.connect(self._load)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        row = QHBoxLayout()
        row.addWidget(load)
        row.addStretch(1)
        row.addWidget(buttons)
        lay.addLayout(row)

    def _load(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Load", "", "CSV or text (*.csv *.txt *.tsv);;All files (*)")
        if not path:
            return
        try:
            p = Path(path)
            if p.stat().st_size > 8 * 1024 * 1024:
                raise OSError("file too large")
            self.text.setPlainText(p.read_text(encoding="utf-8-sig", errors="replace"))
        except OSError as e:
            QMessageBox.warning(self, "Load", f"Could not read the file:\n{e}")

    def sysid_value(self):
        t = self.sysid.text().strip().lower().removeprefix("0x")
        try:
            v = int(t, 16)
            return v if 0 < v <= 0xFFF else None
        except ValueError:
            return None


def _report(parent, title: str, text: str, problems: list[str]) -> None:
    box = QMessageBox(QMessageBox.Information, title, text + (f"\n{len(problems)} line(s) skipped."
                                                             if problems else ""), QMessageBox.Ok, parent)
    box.setTextFormat(Qt.PlainText)
    if problems:
        box.setDetailedText("\n".join(problems))
    box.exec()


class TalkgroupDialog(QDialog):
    def __init__(self, db: TalkgroupDB, settings: TrunkSettings, parent=None, sites: SiteDB | None = None):
        super().__init__(parent)
        self.setWindowTitle("Talkgroups, sites and trunking")
        self.resize(1040, 660)
        self.groups = {t.tg: dataclasses.replace(t) for t in db.by_tg.values()}
        self.sites = [dataclasses.replace(x, freqs=list(x.freqs), control=list(x.control))
                      for x in (sites.sites if sites is not None else [])]
        self.new_channels: list[tuple[str, float]] = []      # (name, Hz) control channels to add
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
        paste = QPushButton("Paste from RadioReference…")
        paste.setToolTip("Copy the talkgroup table from a RadioReference system page and paste it")
        paste.clicked.connect(self._paste)
        imp = QPushButton("Import CSV…")
        imp.setToolTip("RadioReference talkgroup export (Decimal, Hex, Alpha Tag, Mode, Description, Tag...) or "
                       "a simple talkgroup,name list")
        imp.clicked.connect(self._import)
        lock_enc = QPushButton("Lock out encrypted")
        lock_enc.setToolTip("Lock out every talkgroup RadioReference lists as encrypted (mode DE, TE...)")
        lock_enc.clicked.connect(self._lock_encrypted)
        add = QPushButton("Add")
        add.clicked.connect(self._add)
        rm = QPushButton("Remove selected")
        rm.clicked.connect(self._remove)
        top = QHBoxLayout()
        top.addWidget(self.search, 1)
        top.addWidget(self.only_unknown)
        top.addWidget(paste)
        top.addWidget(imp)
        top.addWidget(lock_enc)
        top.addWidget(add)
        top.addWidget(rm)
        tg_page = QWidget()
        tl = QVBoxLayout(tg_page)
        tl.addLayout(top)
        tl.addWidget(self.table, 1)

        # Sites
        self.site_table = QTableWidget(0, len(SITE_COLS))
        self.site_table.setHorizontalHeaderLabels(SITE_COLS)
        self.site_table.verticalHeader().setVisible(False)
        self.site_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.site_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.site_table.horizontalHeader().setStretchLastSection(True)
        sp = QPushButton("Paste sites from RadioReference…")
        sp.clicked.connect(self._paste_sites)
        sc = QPushButton("Add control channels of selected sites")
        sc.setToolTip("Adds a channel for each control channel, decoded by the P25 trunking plugin")
        sc.clicked.connect(self._add_control)
        sr = QPushButton("Remove selected")
        sr.clicked.connect(self._remove_sites)
        row = QHBoxLayout()
        row.addWidget(sp)
        row.addWidget(sc)
        row.addStretch(1)
        row.addWidget(sr)
        site_page = QWidget()
        sl = QVBoxLayout(site_page)
        snote = QLabel("Sites name the site a control channel belongs to in the P25 call log, and give you its "
                       "control channels. On RadioReference, open the system (e.g. TACN), select the site table "
                       "(RFSS, Site, Name, County, Freqs) and copy it; control channels are marked 'c'.")
        snote.setWordWrap(True)
        sl.addWidget(snote)
        sl.addLayout(row)
        sl.addWidget(self.site_table, 1)

        s = settings
        box = QGroupBox("Trunking")
        self.follow = QCheckBox("Follow voice grants (decoders that report them: P25, DMR Tier III)")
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
        tabs = QTabWidget()
        tabs.addTab(tg_page, "Talkgroups")
        tabs.addTab(site_page, "Sites")
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(tabs, 1)
        lay.addWidget(box)
        lay.addWidget(buttons)
        self._rows: list[int] = []
        self._fill()
        self._fill_sites()

    # ------------------------------------------------------------ talkgroups
    def _fill(self) -> None:
        self._read_table()
        flt = self.search.text().strip().lower()
        rows = []
        for t in sorted(self.groups.values(), key=lambda t: t.tg):
            if self.only_unknown.isChecked() and not t.unknown:
                continue
            if flt and flt not in f"{t.tg} {t.name} {t.tag} {t.category}".lower():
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
            self.table.setItem(i, 3, QTableWidgetItem(t.category))
            self.table.setItem(i, C_PRIO, QTableWidgetItem(str(t.priority)))
            for col, val in ((C_REC, t.record), (C_ALERT, t.alert), (C_LOCK, t.lockout), (C_ENC, t.encrypted)):
                it = QTableWidgetItem()
                it.setFlags((it.flags() | Qt.ItemIsUserCheckable) & ~Qt.ItemIsEditable)
                it.setCheckState(Qt.Checked if val else Qt.Unchecked)
                self.table.setItem(i, col, it)
            self.table.setItem(i, C_RX, QTableWidgetItem(str(t.receiver) if t.receiver else "any"))
            self.table.setItem(i, C_DEV, QTableWidgetItem(t.audio_device))
            for col, text in ((C_HEARD, str(t.count) if t.count else ""),
                              (C_LAST, datetime.fromtimestamp(t.last_seen).strftime("%Y-%m-%d %H:%M")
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
            t.category = self.table.item(i, 3).text().strip()[:64]
            try:
                t.priority = min(10, max(1, int(self.table.item(i, C_PRIO).text())))
            except ValueError:
                pass
            t.record = self.table.item(i, C_REC).checkState() == Qt.Checked
            t.alert = self.table.item(i, C_ALERT).checkState() == Qt.Checked
            t.lockout = self.table.item(i, C_LOCK).checkState() == Qt.Checked
            t.encrypted = self.table.item(i, C_ENC).checkState() == Qt.Checked
            rv = self.table.item(i, C_RX).text().strip().lower()
            t.receiver = int(rv) if rv.isdigit() and 1 <= int(rv) <= MAX_RECEIVERS else 0
            t.audio_device = self.table.item(i, C_DEV).text().strip()[:256]

    def _merge(self, text: str, title: str) -> None:
        self._read_table()
        db = TalkgroupDB(list(self.groups.values()))
        n, problems = db.import_csv(text)
        self.groups = db.by_tg
        self._fill()
        _report(self, title, f"Imported {n} talkgroup(s).", problems)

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
        self._merge(text, "Import talkgroups")

    def _paste(self) -> None:
        dlg = PasteDialog("Talkgroups from RadioReference",
                          "On RadioReference, open the system's page, select the talkgroup table including its "
                          "header row (DEC, HEX, Mode, Alpha Tag, Description, Tag) and copy it. Category "
                          "headings are kept. Mode DE / TE marks encrypted talkgroups.", self)
        if dlg.exec() and dlg.text.toPlainText().strip():
            self._merge(dlg.text.toPlainText(), "Talkgroups from RadioReference")

    def _lock_encrypted(self) -> None:
        self._read_table()
        n = 0
        for t in self.groups.values():
            if t.encrypted and not t.lockout:
                t.lockout = True
                n += 1
        self._rows = []
        self._fill()
        QMessageBox.information(self, "Lock out encrypted", f"Locked out {n} talkgroup(s).")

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

    # ------------------------------------------------------------ sites
    def _fill_sites(self) -> None:
        t = self.site_table
        t.setRowCount(len(self.sites))
        for i, x in enumerate(self.sites):
            vals = (x.system, "" if x.sysid is None else f"{x.sysid:03X}", "" if x.rfss is None else str(x.rfss),
                    str(x.site), x.name, x.county, ", ".join(f"{f / 1e6:.5f}" for f in x.control),
                    ", ".join(f"{f / 1e6:.5f}" for f in x.freqs))
            for c, v in enumerate(vals):
                t.setItem(i, c, QTableWidgetItem(v))

    def _paste_sites(self) -> None:
        dlg = PasteDialog("Sites from RadioReference",
                          "On RadioReference, open the system's page and copy the site table (RFSS, Site, Name, "
                          "County, Freqs). Frequencies ending in 'c' (or 'a', alternate) are control channels. "
                          "Sites of the same system name are replaced.", self, system_fields=True)
        if not dlg.exec() or not dlg.text.toPlainText().strip():
            return
        db = SiteDB(self.sites)
        n, problems = db.import_text(dlg.text.toPlainText(), dlg.system.text().strip(), dlg.sysid_value())
        self.sites = db.sites
        self._fill_sites()
        _report(self, "Sites from RadioReference", f"Imported {n} site(s).", problems)

    def _selected_sites(self) -> list:
        rows = sorted({i.row() for i in self.site_table.selectedIndexes()})
        return [self.sites[r] for r in rows if r < len(self.sites)]

    def _add_control(self) -> None:
        chosen = self._selected_sites()
        if not chosen:
            QMessageBox.information(self, "Control channels", "Select one or more sites first.")
            return
        n = 0
        for x in chosen:
            for k, f in enumerate(x.control or x.freqs[:1]):
                name = f"{x.system + ' ' if x.system else ''}{x.name or x.site} CC" + (f" {k + 1}" if k else "")
                if all(abs(f - g) > 1 for _, g in self.new_channels):
                    self.new_channels.append((name[:64], float(f)))
                    n += 1
        QMessageBox.information(self, "Control channels",
                                f"{n} control channel(s) will be added as channels (decoded by the P25 trunking "
                                "plugin) when you press OK.")

    def _remove_sites(self) -> None:
        drop = {id(x) for x in self._selected_sites()}
        self.sites = [x for x in self.sites if id(x) not in drop]
        self._fill_sites()

    # ------------------------------------------------------------ results
    def result_db(self) -> TalkgroupDB:
        self._read_table()
        return TalkgroupDB(list(self.groups.values()))

    def result_sites(self) -> SiteDB:
        return SiteDB(self.sites)

    def result_settings(self) -> TrunkSettings:
        return TrunkSettings(follow=self.follow.isChecked(), follow_squelch_db=self.sq.value(),
                             max_follows=self.maxf.value(), hold_s=self.hold.value(),
                             log_unknown=self.log_unknown.isChecked(), follow_unknown=self.follow_unknown.isChecked(),
                             record_unknown=self.rec_unknown.isChecked())
