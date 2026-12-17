"""The extra receivers dialog (#11). (Talkgroups, sites and trunking are tabs in the trunking plugins'
settings: see trunkpages.py.)"""

from __future__ import annotations

import dataclasses
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMessageBox, QPushButton, QSpinBox, QVBoxLayout,
)

from ..config import (
    MAX_RECEIVERS, RECEIVER_ROLES, RTL_SAMPLE_RATES, SOURCE_FILE, SOURCE_RTLSDR, SOURCE_RTLTCP, SOURCE_SOAPY,
    SOURCE_SPYSERVER, RadioConfig,
)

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
