"""Preferences dialog: per-user settings that never come from profiles (recording format and
retention, instant replay, audio streams; later tabs: alerts, web API, lookups)."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel,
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


TARGET_LABELS = {"webhook": "Webhook (HTTPS POST, JSON)", "mqtt": "MQTT broker", "telegram": "Telegram bot",
                 "email": "E-mail (SMTP)"}
# Which fields each alert target kind uses.
TARGET_FIELDS = {"webhook": {"url"}, "mqtt": {"host", "port", "tls", "topic", "user", "password"},
                 "telegram": {"token", "chat_id"}, "email": {"host", "port", "user", "password", "sender", "to"}}


class AlertTargetEditor(QWidget):
    def __init__(self, targets: list, parent=None):
        super().__init__(parent)
        from ..notify import Target
        self._Target = Target
        self.targets = [Target(**vars(t)) for t in targets]
        self.list = QListWidget()
        self.list.currentRowChanged.connect(self._show)
        add = QPushButton("Add")
        add.clicked.connect(self._add)
        rm = QPushButton("Remove")
        rm.clicked.connect(self._remove)
        self.test = QPushButton("Send test")
        self.test.setToolTip("Save these settings and send a test message to the selected target")
        self.enabled = QCheckBox("Enabled")
        self.name = QLineEdit()
        self.kind = QComboBox()
        for k, label in TARGET_LABELS.items():
            self.kind.addItem(label, k)
        self.kind.currentIndexChanged.connect(self._sync_enabled)
        self.f = {k: QLineEdit() for k in ("url", "host", "topic", "user", "password", "token", "chat_id",
                                           "sender", "to")}
        self.f["password"].setEchoMode(QLineEdit.Password)
        self.f["token"].setEchoMode(QLineEdit.Password)
        self.f["url"].setPlaceholderText("https://example.org/hook")
        self.f["to"].setPlaceholderText("you@example.org")
        self.port = QSpinBox(minimum=0, maximum=65535)
        self.port.setSpecialValueText("default")
        self.tls = QCheckBox("Use TLS")
        form = QFormLayout()
        form.addRow("", self.enabled)
        form.addRow("Name", self.name)
        form.addRow("Type", self.kind)
        form.addRow("Webhook URL", self.f["url"])
        form.addRow("Server", self.f["host"])
        form.addRow("Port", self.port)
        form.addRow("", self.tls)
        form.addRow("MQTT topic", self.f["topic"])
        form.addRow("User", self.f["user"])
        form.addRow("Password", self.f["password"])
        form.addRow("Bot token", self.f["token"])
        form.addRow("Chat id", self.f["chat_id"])
        form.addRow("From", self.f["sender"])
        form.addRow("To", self.f["to"])
        left = QVBoxLayout()
        left.addWidget(self.list)
        row = QHBoxLayout()
        row.addWidget(add)
        row.addWidget(rm)
        left.addLayout(row)
        left.addWidget(self.test)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(left, 1)
        lay.addLayout(form, 2)
        self._current = -1
        for t in self.targets:
            self.list.addItem(t.name or TARGET_LABELS[t.kind])
        if self.targets:
            self.list.setCurrentRow(0)
        self._sync_enabled()

    def _sync_enabled(self) -> None:
        on = self._current >= 0
        used = TARGET_FIELDS.get(self.kind.currentData(), set())
        for w in (self.enabled, self.name, self.kind, self.test):
            w.setEnabled(on)
        for k, w in self.f.items():
            w.setEnabled(on and k in used)
        self.port.setEnabled(on and "port" in used)
        self.tls.setEnabled(on and "tls" in used)

    def _store(self) -> None:
        i = self._current
        if not 0 <= i < len(self.targets):
            return
        t = self.targets[i]
        t.enabled = self.enabled.isChecked()
        t.name = self.name.text().strip()
        t.kind = self.kind.currentData()
        for k, w in self.f.items():
            setattr(t, k, w.text().strip() if k != "password" else w.text())
        t.port = self.port.value()
        t.tls = self.tls.isChecked()
        self.list.item(i).setText(t.name or TARGET_LABELS[t.kind])

    def _show(self, i: int) -> None:
        self._store()
        self._current = i
        if 0 <= i < len(self.targets):
            t = self.targets[i]
            self.enabled.setChecked(t.enabled)
            self.name.setText(t.name)
            self.kind.setCurrentIndex(max(0, self.kind.findData(t.kind)))
            for k, w in self.f.items():
                w.setText(getattr(t, k))
            self.port.setValue(t.port)
            self.tls.setChecked(t.tls)
        self._sync_enabled()

    def _add(self) -> None:
        if len(self.targets) >= 8:
            return
        self._store()
        self.targets.append(self._Target(kind="webhook", name=f"Target {len(self.targets) + 1}"))
        self.list.addItem(self.targets[-1].name)
        self.list.setCurrentRow(len(self.targets) - 1)

    def _remove(self) -> None:
        i = self.list.currentRow()
        if 0 <= i < len(self.targets):
            self._current = -1
            del self.targets[i]
            self.list.takeItem(i)
            self._show(self.list.currentRow())

    def result(self) -> list:
        self._store()
        return self.targets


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
        note = QLabel("Clean-up only deletes recordings this program made (its file names and formats) "
                      "directly in the recordings folder, never other files or one less than two minutes old. "
                      "It runs at start-up, then hourly; with a size limit every five minutes and as soon as a "
                      "recording takes the folder past it. (The limit is also under Radio → Settings, next to "
                      "the recordings folder.)")
        note.setWordWrap(True)
        f.addRow(note)
        f.addRow("Instant replay keeps", self.replay)
        self.streams = StreamEditor(prefs.streams, channels)
        self.tabs = QTabWidget()
        self.tabs.addTab(rec, "Recording && replay")
        self.tabs.addTab(self.streams, "Streaming")
        self._build_alerts(prefs, channels)
        self._build_web(prefs)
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
        al = self.alert_settings()
        p.alerts = al.to_dict()
        api = dict(p.api)
        api.update(enabled=self.api_on.isChecked(), port=self.api_port.value(),
                   allow_remote=self.api_remote.isChecked(), metrics_public=self.api_metrics.isChecked(),
                   token=self.api_token.text().strip())
        p.api = api
        p.data_log = self.data_log.isChecked()
        p.lookups_online = self.lookups.isChecked()
        p.map_tiles = self.tiles.isChecked()

    def alert_settings(self):
        from ..notify import AlertSettings
        al = AlertSettings(enabled=self.al_on.isChecked(), send_alerts=self.al_plugin.isChecked(),
                           keywords=[k.strip() for k in self.al_keywords.text().split(",") if k.strip()][:50],
                           channels=[self._channels[r].id for r in range(self.al_channels.count())
                                     if self.al_channels.item(r).isSelected()],
                           min_interval_s=self.al_interval.value(), targets=self.targets.result())
        return al

    def _test_target(self) -> None:
        from ..notify import Notifier
        n = Notifier()
        n.configure(self.alert_settings().to_dict())
        err = n.test(self.targets.list.currentRow())
        from PySide6.QtWidgets import QMessageBox
        box = QMessageBox(QMessageBox.Warning if err else QMessageBox.Information, "Alert test",
                          f"The test failed:\n{err}" if err else "Test message sent.", QMessageBox.Ok, self)
        box.setTextFormat(Qt.PlainText)
        box.exec()

    # ---------------------------------------------------------------- tabs: alerts, web & data
    def _build_alerts(self, prefs: UserPrefs, channels: list) -> None:
        from ..notify import AlertSettings
        al = AlertSettings.from_dict(prefs.alerts)
        self._channels = channels
        page = QWidget()
        self.al_on = QCheckBox("Send alerts")
        self.al_on.setChecked(al.enabled)
        self.al_plugin = QCheckBox("Plugin alerts (keyword hits, emergencies...)")
        self.al_plugin.setChecked(al.send_alerts)
        self.al_keywords = QLineEdit(", ".join(al.keywords))
        self.al_keywords.setPlaceholderText("words in decoded messages, comma separated")
        self.al_channels = QListWidget()
        self.al_channels.setSelectionMode(QListWidget.MultiSelection)
        self.al_channels.setMaximumHeight(90)
        for c in channels:
            self.al_channels.addItem(c.name)
            if c.id in al.channels:
                self.al_channels.item(self.al_channels.count() - 1).setSelected(True)
        self.al_interval = QDoubleSpinBox(decimals=0, minimum=1, maximum=3600, suffix=" s")
        self.al_interval.setValue(al.min_interval_s)
        self.targets = AlertTargetEditor(al.targets)
        self.targets.test.clicked.connect(self._test_target)
        f = QFormLayout(page)
        f.addRow("", self.al_on)
        f.addRow("", self.al_plugin)
        f.addRow("Decoded text containing", self.al_keywords)
        f.addRow("Activity on channels", self.al_channels)
        f.addRow("At most one per target every", self.al_interval)
        f.addRow(self.targets)
        note = QLabel("Alerts leave this computer. Webhooks must use https (http only inside your own "
                      "network); e-mail always uses TLS. Passwords and tokens are stored in your own "
                      "preferences file, readable only by you.")
        note.setWordWrap(True)
        f.addRow(note)
        self.tabs.addTab(page, "Alerts")

    def _build_web(self, prefs: UserPrefs) -> None:
        from ..webapi import ApiSettings, new_token
        api = ApiSettings.from_dict(prefs.api)
        page = QWidget()
        self.api_on = QCheckBox("Web UI and remote-control API")
        self.api_on.setChecked(api.enabled)
        self.api_port = QSpinBox(minimum=1024, maximum=65535)
        self.api_port.setValue(api.port)
        self.api_remote = QCheckBox("Allow other computers to connect (otherwise this computer only)")
        self.api_remote.setChecked(api.allow_remote)
        self.api_metrics = QCheckBox("Serve /metrics without the token (for Prometheus)")
        self.api_metrics.setChecked(api.metrics_public)
        self.api_token = QLineEdit(api.token)
        self.api_token.setEchoMode(QLineEdit.PasswordEchoOnEdit)
        self.api_token.setPlaceholderText("made automatically when you switch the API on")
        regen = QPushButton("New token")
        regen.clicked.connect(lambda: self.api_token.setText(new_token()))
        copy = QPushButton("Copy")
        copy.clicked.connect(lambda: QApplication.clipboard().setText(self.api_token.text()))
        tok = QHBoxLayout()
        tok.addWidget(self.api_token, 1)
        tok.addWidget(regen)
        tok.addWidget(copy)
        self.data_log = QCheckBox("Keep an activity and decode database (sdrscanner.sqlite in the recordings "
                                  "folder) for statistics")
        self.data_log.setChecked(prefs.data_log)
        self.lookups = QCheckBox("Offer 'Look up on the web' for aircraft, ships and call signs")
        self.lookups.setChecked(prefs.lookups_online)
        self.tiles = QCheckBox("Show OpenStreetMap tiles on the map (downloads map images)")
        self.tiles.setChecked(prefs.map_tiles)
        f = QFormLayout(page)
        f.addRow("", self.api_on)
        f.addRow("Port", self.api_port)
        f.addRow("", self.api_remote)
        f.addRow("Access token", tok)
        f.addRow("", self.api_metrics)
        note = QLabel("The web UI is at http://127.0.0.1:<port>/ - paste the access token there. Every API "
                      "call needs the token. Allowing other computers sends it unencrypted over your "
                      "network; use it only on a network you trust (or behind an HTTPS proxy).")
        note.setWordWrap(True)
        f.addRow(note)
        f.addRow("", self.data_log)
        f.addRow("", self.lookups)
        f.addRow("", self.tiles)
        self.tabs.addTab(page, "Web && data")
