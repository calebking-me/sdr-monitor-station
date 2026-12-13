"""Plugin hub dialog (#49): browse a plugin index and install plugins after confirming."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox,
    QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from ..plugins.hub import HubError, fetch_index, install
from ..plugins.manager import user_plugin_dir


class HubDialog(QDialog):
    def __init__(self, manager, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Get plugins")
        self.manager = manager
        self.installed: list[str] = []
        self.entries = []
        from ..prefs import UserPrefs
        self._prefs = UserPrefs.load() if manager.store.persist else None
        self.url = QLineEdit(getattr(self._prefs, "plugin_index", "") if self._prefs else "")
        self.url.setPlaceholderText("https://… address of a plugin index (index.json)")
        load = QPushButton("Load")
        load.clicked.connect(self.load)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Plugin", "Version", "Author", "Declares", "Description"])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.install_btn = QPushButton("Install…")
        self.install_btn.clicked.connect(self.install_selected)
        note = QLabel("There is no built-in plugin index: enter the address of one you trust. Each download "
                      "is checked against the SHA-256 the index gives. Plugins are programs that run with this "
                      "program's rights.")
        note.setWordWrap(True)
        top = QHBoxLayout()
        top.addWidget(QLabel("Index"))
        top.addWidget(self.url, 1)
        top.addWidget(load)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(self.table, 1)
        lay.addWidget(note)
        row = QHBoxLayout()
        row.addWidget(self.install_btn)
        row.addStretch(1)
        row.addWidget(buttons)
        lay.addLayout(row)
        self.resize(820, 480)

    def _warn(self, text: str) -> None:
        box = QMessageBox(QMessageBox.Warning, "Get plugins", text, QMessageBox.Ok, self)
        box.setTextFormat(Qt.PlainText)
        box.exec()

    def load(self) -> None:
        url = self.url.text().strip()
        try:
            self.entries = fetch_index(url)
        except HubError as e:
            self._warn(str(e))
            return
        if self._prefs is not None:
            self._prefs.plugin_index = url
            try:
                self._prefs.save()
            except OSError:
                pass
        self.table.setRowCount(len(self.entries))
        for r, e in enumerate(self.entries):
            for c, v in enumerate((e.name, e.version, e.author, ", ".join(e.permissions) or "nothing",
                                   e.description)):
                self.table.setItem(r, c, QTableWidgetItem(v))

    def install_selected(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return
        e = self.entries[rows[0].row()]
        folder = self.manager.user_dir or user_plugin_dir()
        exists = (folder / f"{e.id}.py").exists() or (folder / e.id).exists()
        text = ((f"A plugin called '{e.id}' is already installed; it will be REPLACED.\n\n" if exists else "") +
                f"Install {e.name} {e.version}?\n\nFrom: {e.url}\nSHA-256: {e.sha256}\n"
                f"Declares that it uses: {', '.join(e.permissions) or 'nothing special'}\n\n"
                "A plugin runs with this program's rights. Only install plugins from people you trust.")
        box = QMessageBox(QMessageBox.Question, "Install plugin", text, QMessageBox.Yes | QMessageBox.No, self)
        box.setTextFormat(Qt.PlainText)
        if box.exec() != QMessageBox.Yes:
            return
        builtin = tuple(lp.id for lp in self.manager.plugins() if lp.builtin)
        try:
            install(e, folder, builtin_ids=builtin)
        except (HubError, OSError) as err:
            self._warn(f"Not installed: {err}")
            return
        self.installed.append(e.name)
