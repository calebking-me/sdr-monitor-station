"""Radio / source settings dialog."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog,
    QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSizePolicy, QSpinBox,
    QStackedWidget, QVBoxLayout, QWidget,
)

from ..config import (
    MAX_PRIORITY_INTERVAL, MAX_SCAN_BUSY, MAX_SCAN_DWELL, MAX_SCAN_LISTEN, MAX_SCAN_SETTLE_MS, MIN_SCAN_LISTEN, RTL_SAMPLE_RATES,
    SOURCE_FILE, SOURCE_KIWI, SOURCE_RTLSDR, SOURCE_RTLTCP, SOURCE_SOAPY, SOURCE_SPYSERVER, AppConfig,
)
from ..sources import inspect_iq_file, list_rtlsdr_devices


def format_bytes(n: float) -> str:
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def usage_text(directory) -> str:
    """How much the recordings folder holds: this program's recordings, and other files it never deletes."""
    from ..activity import recordings_usage
    used, count, other = recordings_usage(directory)
    text = f"Recordings now: {format_bytes(used)} in {count:,} file{'s' if count != 1 else ''}"
    if other:
        text += f"; other files (IQ recordings, your own): {format_bytes(other)}, never deleted"
    return text


class SettingsDialog(QDialog):
    def __init__(self, cfg: AppConfig, parent=None, prefs=None):
        super().__init__(parent)
        self.setWindowTitle("Radio settings")
        self.cfg = cfg
        self.prefs = prefs                  # per-user preferences: the storage limit lives there
        r = cfg.radio

        self.source = QComboBox()
        self.source.addItem("RTL-SDR (USB)", SOURCE_RTLSDR)
        self.source.addItem("rtl_tcp server", SOURCE_RTLTCP)
        self.source.addItem("IQ file playback", SOURCE_FILE)
        self.source.addItem("SoapySDR device (Airspy, HackRF, SDRplay...)", SOURCE_SOAPY)
        self.source.addItem("SpyServer", SOURCE_SPYSERVER)
        self.source.addItem("KiwiSDR (HF, one channel at a time)", SOURCE_KIWI)
        self.source.setCurrentIndex(max(0, self.source.findData(r.source)))

        # --- RTL-SDR page
        rtl_page = QWidget()
        self.device_index = QSpinBox(minimum=0, maximum=15)
        self.device_index.setValue(r.device_index)
        self.device_list = QLabel("")
        self.device_list.setTextFormat(Qt.PlainText)      # USB strings come from the device
        self.device_list.setWordWrap(True)
        scan = QPushButton("Detect devices")
        scan.clicked.connect(self._scan)
        f = QFormLayout(rtl_page)
        row = QHBoxLayout()
        row.addWidget(self.device_index)
        row.addWidget(scan)
        f.addRow("Device index", row)
        f.addRow("", self.device_list)

        # --- rtl_tcp page
        tcp_page = QWidget()
        self.host = QLineEdit(r.tcp_host)
        self.port = QSpinBox(minimum=1, maximum=65535)
        self.port.setValue(r.tcp_port)
        f = QFormLayout(tcp_page)
        f.addRow("Host", self.host)
        f.addRow("Port", self.port)

        # --- file page
        file_page = QWidget()
        self.file_path = QLineEdit(r.file_path)
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse)
        self.file_center = QDoubleSpinBox(decimals=5, minimum=0, maximum=6000, suffix=" MHz")
        self.file_center.setValue(r.file_center / 1e6)
        self.file_rate = QDoubleSpinBox(decimals=4, minimum=0, maximum=40, suffix=" MS/s")
        self.file_rate.setValue(r.file_rate / 1e6)
        self.file_loop = QCheckBox("Loop playback")
        self.file_loop.setChecked(r.file_loop)
        self.file_info = QLabel("Supports SigMF (.sigmf-meta), WAV IQ (SDR#/SDR++), and raw "
                                ".cu8/.bin (rtl_sdr), .cs8, .cs16, .cf32/.cfile. Centre and rate "
                                "are read from metadata or the file name when available.")
        self.file_info.setTextFormat(Qt.PlainText)
        self.file_info.setWordWrap(True)
        f = QFormLayout(file_page)
        row = QHBoxLayout()
        row.addWidget(self.file_path)
        row.addWidget(browse)
        f.addRow("File", row)
        f.addRow("Centre freq", self.file_center)
        f.addRow("Sample rate", self.file_rate)
        f.addRow("", self.file_loop)
        f.addRow(self.file_info)

        # --- SoapySDR page
        soapy_page = QWidget()
        self.soapy_args = QLineEdit(r.soapy_args)
        self.soapy_args.setPlaceholderText("driver=airspy   (empty = first device found)")
        self.soapy_rate = QDoubleSpinBox(decimals=3, minimum=0, maximum=61.44, suffix=" MS/s")
        self.soapy_rate.setSpecialValueText("as the tuner sample rate")
        self.soapy_rate.setValue(r.soapy_rate / 1e6)
        self.soapy_list = QLabel("")
        self.soapy_list.setTextFormat(Qt.PlainText)
        self.soapy_list.setWordWrap(True)
        find = QPushButton("Detect devices")
        find.clicked.connect(self._scan_soapy)
        f = QFormLayout(soapy_page)
        f.addRow("Device arguments", self.soapy_args)
        f.addRow("Sample rate", self.soapy_rate)
        f.addRow(find, self.soapy_list)

        # --- SpyServer / KiwiSDR pages (host and port; default ports 5555 / 8073)
        def server_page(default_port: int, note: str):
            page = QWidget()
            host = QLineEdit(r.tcp_host if r.source in (SOURCE_SPYSERVER, SOURCE_KIWI) else "")
            port = QSpinBox(minimum=1, maximum=65535)
            port.setValue(r.tcp_port if r.source in (SOURCE_SPYSERVER, SOURCE_KIWI) and r.tcp_port != 1234
                          else default_port)
            label = QLabel(note)
            label.setWordWrap(True)
            ff = QFormLayout(page)
            ff.addRow("Host", host)
            ff.addRow("Port", port)
            ff.addRow(label)
            return page, host, port
        spy_page, self.spy_host, self.spy_port = server_page(
            5555, "Receives the server's IQ stream. If another client controls the server, this one "
                  "receives wherever it is tuned.")
        kiwi_page, self.kiwi_host, self.kiwi_port = server_page(
            8073, "Public KiwiSDRs only (no password). A KiwiSDR gives 12 kHz of IQ, so it receives one "
                  "channel at a time; turn on scanning for several. Please respect the owner's time limits.")

        self.pages = QStackedWidget()
        for p in (rtl_page, tcp_page, file_page, soapy_page, spy_page, kiwi_page):
            self.pages.addWidget(p)
        self.source.currentIndexChanged.connect(self._on_source)

        # --- tuner
        tuner = QGroupBox("Tuner (RTL-SDR / rtl_tcp)")
        self.rate = QComboBox()
        for sr in RTL_SAMPLE_RATES:
            self.rate.addItem(f"{sr / 1e6:.3f} MS/s", float(sr))
        i = self.rate.findData(float(r.sample_rate))
        self.rate.setCurrentIndex(i if i >= 0 else self.rate.findData(2_400_000.0))
        self.agc = QCheckBox("Automatic gain (AGC)")
        self.agc.setChecked(r.agc)
        self.gain = QDoubleSpinBox(decimals=1, minimum=0, maximum=50, singleStep=1, suffix=" dB")
        self.gain.setValue(r.gain_db)
        self.agc.toggled.connect(lambda v: self.gain.setEnabled(not v))
        self.gain.setEnabled(not r.agc)
        self.ppm = QSpinBox(minimum=-500, maximum=500, suffix=" ppm")
        self.ppm.setValue(r.ppm)
        self.auto_center = QCheckBox("Choose centre frequency automatically")
        self.auto_center.setChecked(r.auto_center)
        self.manual_center = QDoubleSpinBox(decimals=4, minimum=0.1, maximum=2200, suffix=" MHz")
        self.manual_center.setValue(r.manual_center / 1e6)
        self.auto_center.toggled.connect(lambda v: self.manual_center.setEnabled(not v))
        self.manual_center.setEnabled(not r.auto_center)
        f = QFormLayout(tuner)
        f.addRow("Sample rate", self.rate)
        f.addRow("", self.agc)
        f.addRow("Gain", self.gain)
        f.addRow("Frequency correction", self.ppm)
        f.addRow("", self.auto_center)
        f.addRow("Manual centre", self.manual_center)
        self.direct = QComboBox()
        for label, key in (("Off", "off"), ("I branch", "i"), ("Q branch (RTL-SDR Blog V3)", "q"),
                           ("Automatic: Q branch below 24 MHz", "auto")):
            self.direct.addItem(label, key)
        self.direct.setCurrentIndex(max(0, self.direct.findData(r.direct_sampling)))
        self.direct.setToolTip("Direct sampling receives HF (about 0.5-28.8 MHz) without an upconverter, on "
                               "dongles wired for it such as the RTL-SDR Blog V3 (Q branch). Automatic "
                               "switches it on only for tunings below 24 MHz, so HF and VHF can be scanned "
                               "together. The RTL-SDR Blog V4 has an upconverter built in and needs none of this.")
        self.upconv = QDoubleSpinBox(decimals=3, minimum=0, maximum=2000, singleStep=1, suffix=" MHz")
        self.upconv.setSpecialValueText("none")
        self.upconv.setValue(r.upconverter_hz / 1e6)
        self.upconv.setToolTip("Offset of an external upconverter (e.g. 125 MHz for a Ham It Up). Enter the "
                               "real frequencies; the dongle is tuned this much higher.")
        self.bias = QCheckBox("Bias tee: power an LNA or active antenna")
        self.bias.setChecked(r.bias_tee)
        self.bias.setToolTip("Puts about 4.5 V on the antenna connector (RTL-SDR Blog dongles). Only use it "
                             "with equipment made to be powered this way: a DC short can damage the dongle.")
        f.addRow("Direct sampling (HF)", self.direct)
        f.addRow("Upconverter offset", self.upconv)
        f.addRow("", self.bias)
        self.dcfix = QCheckBox("Remove the DC spike at the centre")
        self.dcfix.setChecked(r.dc_correction)
        self.iqfix = QCheckBox("Correct I/Q imbalance (mirror images of strong signals)")
        self.iqfix.setChecked(r.iq_correction)
        self.nb = QDoubleSpinBox(decimals=0, minimum=0, maximum=50, singleStep=1, suffix=" × level")
        self.nb.setSpecialValueText("off")
        self.nb.setValue(cfg.noise_blanker)
        self.nb.setToolTip("Blank short impulses (ignition, arcing, switching noise) this many times above "
                           "the typical signal level, before the channels are separated. 8-15 is a good "
                           "start; lower blanks more.")
        f.addRow("", self.dcfix)
        f.addRow("", self.iqfix)
        f.addRow("Noise blanker", self.nb)

        sc = cfg.scan
        scan = QGroupBox("Scanning (channels too far apart for one tuning)")
        self.scan_enabled = QCheckBox("Scan: step the receiver between sets of channels")
        self.scan_enabled.setChecked(sc.enabled)
        self.scan_enabled.setToolTip("Channels that fit in the receiver's bandwidth together form a set. "
                                     "The receiver tunes to one set at a time, and stays on a set while "
                                     "something is heard there. Scanning always chooses the centre "
                                     "frequencies itself.")
        self.scan_listen = QDoubleSpinBox(decimals=2, minimum=MIN_SCAN_LISTEN, maximum=MAX_SCAN_LISTEN,
                                          singleStep=0.05, suffix=" s")
        self.scan_listen.setValue(sc.listen_time)
        self.scan_listen.setToolTip("Scan speed: how long each quiet set is checked before moving on. "
                                    "Channels with CTCSS/DCS automatically get the time their tone needs.")
        self.scan_dwell = QDoubleSpinBox(decimals=1, minimum=0.0, maximum=MAX_SCAN_DWELL, singleStep=0.5,
                                         suffix=" s")
        self.scan_dwell.setValue(sc.dwell_time)
        self.scan_dwell.setToolTip("How long to stay on a set after a transmission ends, to hear the reply")
        self.scan_busy = QDoubleSpinBox(decimals=0, minimum=0.0, maximum=MAX_SCAN_BUSY, singleStep=5,
                                        suffix=" s")
        self.scan_busy.setSpecialValueText("never")
        self.scan_busy.setValue(sc.max_dwell)
        self.scan_busy.setToolTip("Move on from a set that has been busy this long, so a channel that never "
                                  "stops (a weather broadcast, a stuck transmitter) cannot stop the scan")
        self.scan_settle = QSpinBox(minimum=0, maximum=int(MAX_SCAN_SETTLE_MS), singleStep=10, suffix=" ms")
        self.scan_settle.setSpecialValueText("automatic")
        self.scan_settle.setValue(int(round(sc.settle_ms)))
        self.scan_settle.setToolTip("Samples thrown away after each retune while the tuner settles and old "
                                    "samples drain (automatic: 50 ms for USB, 150 ms for rtl_tcp)")
        self.scan_prio = QDoubleSpinBox(decimals=1, minimum=0.0, maximum=MAX_PRIORITY_INTERVAL, singleStep=0.5,
                                        suffix=" s")
        self.scan_prio.setSpecialValueText("off")
        self.scan_prio.setValue(sc.priority_interval)
        self.scan_prio.setToolTip("While the scanner is elsewhere - even staying on a busy set - it briefly "
                                  "checks the sets with priority (★) channels this often, and stays there if "
                                  "one is active. The interrupted transmission continues afterwards.")
        f = QFormLayout(scan)
        f.addRow("", self.scan_enabled)
        f.addRow("Time per set (scan speed)", self.scan_listen)
        f.addRow("Dwell after a transmission", self.scan_dwell)
        f.addRow("Leave a busy set after", self.scan_busy)
        f.addRow("Check priority channels every", self.scan_prio)
        f.addRow("Retune settle time", self.scan_settle)

        behaviour = QGroupBox("Squelch, priority and alerts")
        self.duck = QDoubleSpinBox(decimals=0, minimum=-60, maximum=0, suffix=" dB")
        self.duck.setValue(cfg.priority_duck_db)
        self.duck.setToolTip("How much quieter other channels become while a priority channel is active "
                             "(-60 dB is practically muted).")
        self.alert_popup = QCheckBox("Show a pop-up notification")
        self.alert_popup.setChecked(cfg.alert_popup)
        self.alert_sound = QCheckBox("Play the system alert sound")
        self.alert_sound.setChecked(cfg.alert_sound)
        self.prebuffer = QCheckBox("Keep the start of tone-squelched transmissions")
        self.prebuffer.setChecked(cfg.tone_prebuffer)
        self.prebuffer.setToolTip("While a channel's CTCSS/DCS tone is being checked (about 0.3 s), its audio is "
                                  "kept and played once the tone matches, so the first words are not lost. "
                                  "Such channels are then heard that much later.")
        f = QFormLayout(behaviour)
        f.addRow("Tone squelch", self.prebuffer)
        f.addRow("Other channels during priority", self.duck)
        f.addRow("Alert channels", self.alert_popup)
        f.addRow("", self.alert_sound)

        misc = QGroupBox("Recording")
        self.rec_dir = QLineEdit(cfg.recordings_dir)
        self.rec_dir.setPlaceholderText(str(cfg.effective_recordings_dir()))
        rd = QPushButton("Browse…")
        rd.clicked.connect(self._browse_dir)
        f = QFormLayout(misc)
        row = QHBoxLayout()
        row.addWidget(self.rec_dir)
        row.addWidget(rd)
        f.addRow("Recordings folder", row)
        self.limit = QDoubleSpinBox(decimals=1, minimum=0, maximum=100_000, singleStep=1.0, suffix=" GB")
        self.limit.setSpecialValueText("no limit")
        self.limit.setValue(prefs.retention_gb if prefs is not None else 0.0)
        self.limit.setEnabled(prefs is not None)
        self.limit.setToolTip("When the recordings pass this size, the oldest are deleted until they fit. "
                              "Only transmission recordings this program made, directly in the folder, are "
                              "ever deleted (never IQ recordings, sub-folders or other files, nor a recording "
                              "less than two minutes old). Kept in your own settings, not in profiles.")
        f.addRow("Storage limit", self.limit)
        self.usage = QLabel("")
        self.usage.setWordWrap(True)
        self.usage.setTextFormat(Qt.PlainText)
        f.addRow("", self.usage)
        self.rec_dir.editingFinished.connect(self._show_usage)
        self._show_usage()

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        # Two columns keep the dialog short enough for small (768 px) screens.
        lay = QVBoxLayout(self)
        cols = QHBoxLayout()
        left, right = QVBoxLayout(), QVBoxLayout()
        src_form = QFormLayout()
        src_form.addRow("Source", self.source)
        left.addLayout(src_form)
        left.addWidget(self.pages)
        left.addWidget(tuner)
        left.addStretch(1)
        for w in (scan, behaviour, misc):
            right.addWidget(w)
        right.addStretch(1)
        cols.addLayout(left, 1)
        cols.addSpacing(8)
        cols.addLayout(right, 1)
        lay.addLayout(cols)
        lay.addWidget(buttons)
        self._on_source()

    def _on_source(self) -> None:
        self.pages.setCurrentIndex(self.source.currentIndex())
        # Only the visible page counts for the layout (no gap under the short pages).
        for i in range(self.pages.count()):
            pol = QSizePolicy.Preferred if i == self.pages.currentIndex() else QSizePolicy.Ignored
            self.pages.widget(i).setSizePolicy(pol, pol)
        self.pages.adjustSize()

    def _scan(self) -> None:
        try:
            devs = list_rtlsdr_devices()
            self.device_list.setText("\n".join(devs) if devs else "No RTL-SDR devices found.")
        except Exception as e:
            self.device_list.setText(f"librtlsdr not available: {e}")

    def _scan_soapy(self) -> None:
        try:
            from ..sources_net import list_soapy_devices
            devs = list_soapy_devices()
            self.soapy_list.setText("\n".join(devs) if devs else "No SoapySDR devices found.")
        except Exception as e:
            self.soapy_list.setText(f"SoapySDR is not installed: {e}")

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Open IQ recording", self.file_path.text(),
            "IQ recordings (*.sigmf-meta *.sigmf-data *.wav *.cu8 *.u8 *.bin *.cs8 *.cs16 *.cf32 *.cfile *.fc32 *.raw);;All files (*)")
        if not path:
            return
        self.file_path.setText(path)
        try:
            info = inspect_iq_file(path)
            # Values the new file does not provide are cleared rather than kept from the old one.
            self.file_center.setValue((info.center or 0.0) / 1e6)
            self.file_rate.setValue((info.sample_rate or 0.0) / 1e6)
            missing = [n for n, v in (("centre", info.center), ("rate", info.sample_rate)) if not v]
            self.file_info.setText(f"Format: {info.kind}" + (
                f" — enter {' and '.join(missing)} manually" if missing else " — metadata found"))
        except Exception as e:
            self.file_info.setText(f"Cannot read file: {e}")

    def _browse_dir(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Recordings folder", self.rec_dir.text())
        if d:
            self.rec_dir.setText(d)
            self._show_usage()

    def _show_usage(self) -> None:
        from pathlib import Path
        folder = Path(self.rec_dir.text().strip()) if self.rec_dir.text().strip() else \
            AppConfig(recordings_dir="").effective_recordings_dir()
        self.usage.setText(usage_text(folder) if folder.is_dir() else "The folder doesn't exist yet")

    def apply(self) -> bool:
        """Write the dialog values back. Returns True if a restart is needed."""
        r = self.cfg.radio
        before = (r.source, r.device_index, r.tcp_host, r.tcp_port, r.file_path, r.soapy_args, r.soapy_rate,
                  r.file_center, r.file_rate, r.sample_rate, r.file_loop, r.direct_sampling, r.upconverter_hz)
        r.source = self.source.currentData()
        r.device_index = self.device_index.value()
        if r.source == SOURCE_SPYSERVER:
            r.tcp_host, r.tcp_port = self.spy_host.text().strip() or "127.0.0.1", self.spy_port.value()
        elif r.source == SOURCE_KIWI:
            r.tcp_host, r.tcp_port = self.kiwi_host.text().strip() or "127.0.0.1", self.kiwi_port.value()
        else:
            r.tcp_host = self.host.text().strip() or "127.0.0.1"
            r.tcp_port = self.port.value()
        r.soapy_args = " ".join(self.soapy_args.text().split())[:256]
        r.soapy_rate = self.soapy_rate.value() * 1e6
        r.file_path = self.file_path.text().strip()
        r.file_center = self.file_center.value() * 1e6
        r.file_rate = self.file_rate.value() * 1e6
        r.file_loop = self.file_loop.isChecked()
        r.sample_rate = float(self.rate.currentData())
        r.agc = self.agc.isChecked()
        r.gain_db = self.gain.value()
        r.ppm = self.ppm.value()
        r.auto_center = self.auto_center.isChecked()
        r.manual_center = self.manual_center.value() * 1e6
        self.cfg.recordings_dir = self.rec_dir.text().strip()
        if self.prefs is not None:
            self.prefs.retention_gb = self.limit.value()
        self.cfg.priority_duck_db = self.duck.value()
        self.cfg.alert_popup = self.alert_popup.isChecked()
        self.cfg.alert_sound = self.alert_sound.isChecked()
        self.cfg.tone_prebuffer = self.prebuffer.isChecked()
        sc = self.cfg.scan
        sc.enabled = self.scan_enabled.isChecked()
        sc.listen_time = self.scan_listen.value()
        sc.dwell_time = self.scan_dwell.value()
        sc.max_dwell = self.scan_busy.value()
        sc.settle_ms = float(self.scan_settle.value())
        sc.priority_interval = self.scan_prio.value()
        r.direct_sampling = self.direct.currentData()
        r.upconverter_hz = float(round(self.upconv.value() * 1e6))
        r.bias_tee = self.bias.isChecked()
        r.dc_correction = self.dcfix.isChecked()
        r.iq_correction = self.iqfix.isChecked()
        self.cfg.noise_blanker = self.nb.value()
        after = (r.source, r.device_index, r.tcp_host, r.tcp_port, r.file_path, r.soapy_args, r.soapy_rate,
                 r.file_center, r.file_rate, r.sample_rate, r.file_loop, r.direct_sampling, r.upconverter_hz)
        return before != after
