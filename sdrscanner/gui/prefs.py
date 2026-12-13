"""Preferences dialog: per-user settings that never come from profiles (recording format and
retention, instant replay, audio streams; later tabs: alerts, web API, lookups)."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QPushButton, QSpinBox, QTabWidget, QVBoxLayout, QWidget,
)

from ..prefs import MAX_STREAMS, RECORD_FORMATS, StreamConfig, UserPrefs

FORMAT_LABELS = {"wav": "WAV (uncompressed)", "flac": "FLAC (lossless, about half the size)",
                 "ogg": "Ogg Vorbis (small)", "opus": "Opus (smallest, made for speech)"}
KIND_LABELS = {"udp": "UDP (raw 16-bit PCM)", "rtp": "RTP (L16)", "icecast": "Icecast (Ogg)"}


class StreamEditor(QWidget):
    def __init__(self, streams: list[StreamConfig], channels: list, parent=None):
        super().__init__(parent)
        self.streams = [StreamConfig(**vars(s)) for s in streams]
        self.channels = channels
        self.list = QListWidget()
        self.list.currentRowChanged.connect(self._show)
        add = QPushButton("Add")
        add.clicked.connect(self._add)
        rm = QPushButton("Remove")
        rm.clicked.connect(self._remove)
        self.enabled = QCheckBox("Enabled")
        self.name = QLineEdit()
        self.kind = QComboBox()
        for k, label in KIND_LABELS.items():
            self.kind.addItem(label, k)
        self.host = QLineEdit()
        self.port = QSpinBox(minimum=1, maximum=65535)
        self.rate = QComboBox()
        for r in (8000, 16000, 48000):
            self.rate.addItem(f"{r // 1000} kHz", r)
        self.mount = QLineEdit()
        self.user = QLineEdit()
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.Password)
        self.codec = QComboBox()
        self.codec.addItem("Opus", "opus")
        self.codec.addItem("Vorbis", "vorbis")
        self.which = QListWidget()
        self.which.setMaximumHeight(110)
        self.which.setToolTip("Channels mixed into this stream; none ticked = everything you hear")
        for c in channels:
            self.which.addItem(c.name)
        form = QFormLayout()
        form.addRow("", self.enabled)
        form.addRow("Name", self.name)
        form.addRow("Type", self.kind)
        form.addRow("Host", self.host)
        form.addRow("Port", self.port)
        form.addRow("Sample rate", self.rate)
        form.addRow("Icecast mount", self.mount)
        form.addRow("Icecast user", self.user)
        form.addRow("Icecast password", self.password)
        form.addRow("Icecast codec", self.codec)
        form.addRow("Channels", self.which)
        note = QLabel("Streams send audio to other computers. They are kept in your own preferences, never "
                      "in profiles. UDP and RTP are not encrypted; only stream where you trust the network.")
        note.setWordWrap(True)
        left = QVBoxLayout()
        left.addWidget(self.list)
        row = QHBoxLayout()
        row.addWidget(add)
        row.addWidget(rm)
        left.addLayout(row)
        lay = QHBoxLayout(self)
        lay.addLayout(left, 1)
        right = QVBoxLayout()
        right.addLayout(form)
        right.addWidget(note)
        lay.addLayout(right, 2)
        self._current = -1
        for s in self.streams:
            self.list.addItem(s.name)
        if self.streams:
            self.list.setCurrentRow(0)
        self._sync_enabled()

    def _sync_enabled(self) -> None:
        on = self._current >= 0
        for w in (self.enabled, self.name, self.kind, self.host, self.port, self.rate, self.mount, self.user,
                  self.password, self.codec, self.which):
            w.setEnabled(on)

    def _store(self) -> None:
        i = self._current
        if not 0 <= i < len(self.streams):
            return
        s = self.streams[i]
        s.enabled = self.enabled.isChecked()
        s.name = self.name.text().strip() or "Stream"
        s.kind = self.kind.currentData()
        s.host = self.host.text().strip() or "127.0.0.1"
        s.port = self.port.value()
        s.rate = self.rate.currentData()
        s.mount = self.mount.text().strip() or "/scanner.ogg"
        s.user = self.user.text().strip()
        s.password = self.password.text()
        s.codec = self.codec.currentData()
        s.channels = [self.channels[r].id for r in range(self.which.count()) if self.which.item(r).isSelected()]
        self.list.item(i).setText(s.name)

    def _show(self, i: int) -> None:
        self._store()
        self._current = i
        self._sync_enabled()
        if not 0 <= i < len(self.streams):
            return
        s = self.streams[i]
        self.enabled.setChecked(s.enabled)
        self.name.setText(s.name)
        self.kind.setCurrentIndex(max(0, self.kind.findData(s.kind)))
        self.host.setText(s.host)
        self.port.setValue(s.port)
        self.rate.setCurrentIndex(max(0, self.rate.findData(s.rate)))
        self.mount.setText(s.mount)
        self.user.setText(s.user)
        self.password.setText(s.password)
        self.codec.setCurrentIndex(max(0, self.codec.findData(s.codec)))
        self.which.setSelectionMode(QListWidget.MultiSelection)
        for r, c in enumerate(self.channels):
            self.which.item(r).setSelected(c.id in s.channels)

    def _add(self) -> None:
        if len(self.streams) >= MAX_STREAMS:
            return
        self._store()
        self.streams.append(StreamConfig(name=f"Stream {len(self.streams) + 1}"))
        self.list.addItem(self.streams[-1].name)
        self.list.setCurrentRow(len(self.streams) - 1)

    def _remove(self) -> None:
        i = self.list.currentRow()
        if 0 <= i < len(self.streams):
            self._current = -1
            del self.streams[i]
            self.list.takeItem(i)
            self._show(self.list.currentRow())

    def result(self) -> list[StreamConfig]:
        self._store()
        return self.streams


class PrefsDialog(QDialog):
    def __init__(self, prefs: UserPrefs, channels: list, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Preferences")
        self.prefs = prefs
        rec = QWidget()
        self.fmt = QComboBox()
        import importlib.util
        formats = RECORD_FORMATS if importlib.util.find_spec("soundfile") else ("wav",)
        for f in formats:
            self.fmt.addItem(FORMAT_LABELS[f], f)
        self.fmt.setCurrentIndex(max(0, self.fmt.findData(prefs.record_format)))
        self.days = QDoubleSpinBox(decimals=0, minimum=0, maximum=3650, suffix=" days")
        self.days.setSpecialValueText("keep")
        self.days.setValue(prefs.retention_days)
        self.gb = QDoubleSpinBox(decimals=1, minimum=0, maximum=100_000, suffix=" GB")
        self.gb.setSpecialValueText("no limit")
        self.gb.setValue(prefs.retention_gb)
        self.replay = QDoubleSpinBox(decimals=0, minimum=0, maximum=600, singleStep=10, suffix=" s")
        self.replay.setSpecialValueText("off")
        self.replay.setValue(prefs.replay_seconds)
        f = QFormLayout(rec)
        f.addRow("Recording format", self.fmt)
        f.addRow("Delete recordings older than", self.days)
        f.addRow("Keep the recordings under", self.gb)
        note = QLabel("Clean-up only deletes recordings this program made (its file names and formats) in "
                      "the recordings folder, never other files, and runs at start-up and hourly.")
        note.setWordWrap(True)
        f.addRow(note)
        f.addRow("Instant replay keeps", self.replay)
        self.streams = StreamEditor(prefs.streams, channels)
        self.tabs = QTabWidget()
        self.tabs.addTab(rec, "Recording && replay")
        self.tabs.addTab(self.streams, "Streaming")
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(self.tabs)
        lay.addWidget(buttons)
        self.resize(720, 520)

    def apply(self) -> None:
        p = self.prefs
        p.record_format = self.fmt.currentData()
        p.retention_days = self.days.value()
        p.retention_gb = self.gb.value()
        p.replay_seconds = self.replay.value()
        p.streams = self.streams.result()
