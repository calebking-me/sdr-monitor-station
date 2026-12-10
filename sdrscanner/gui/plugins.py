"""Plugins in the GUI: the Plugins dialog, plugin settings forms and the tables of decoder tabs."""

from __future__ import annotations

import csv
import html
from typing import Callable, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog, QFormLayout,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QSpinBox,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from ..activity import csv_safe
from ..plugins.api import MAX_TEXT_SETTING, Setting
from ..plugins.manager import LoadedPlugin, PluginManager
from . import theme

MAX_TABLE_ROWS = 5000
INT_LIMIT = 2_000_000_000


def cell_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        return f"{value:g}"
    return str(value)


class RecordTable(QWidget):
    """A decoder tab: the records a plugin publishes, newest first.

    A record with a "_key" replaces the row with the same key (a call that is still going on,
    a line of text that grows); "alert": True highlights the row.
    """

    def __init__(self, columns: tuple, parent=None):
        super().__init__(parent)
        self.columns = [(str(k), str(title)) for k, title in columns]
        self._order: list = []                         # row keys, top row first
        self._records: dict = {}
        self._auto = 0
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter (any column)")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self._apply_filter)
        self.count = QLabel("")
        clear = QPushButton("Clear")
        clear.clicked.connect(self.clear)
        export = QPushButton("Export CSV…")
        export.clicked.connect(self.export_csv)
        self.table = QTableWidget(0, len(self.columns))
        self.table.setHorizontalHeaderLabels([t for _, t in self.columns])
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(QHeaderView.Interactive)
        hdr.setStretchLastSection(True)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.verticalHeader().setVisible(False)
        self.table.setWordWrap(False)
        row = QHBoxLayout()
        row.addWidget(self.filter, 1)
        row.addWidget(self.count)
        row.addWidget(clear)
        row.addWidget(export)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.addLayout(row)
        lay.addWidget(self.table)
        self._sized = False

    def add_records(self, records: list[dict]) -> None:
        if not records:
            return
        self.table.setUpdatesEnabled(False)
        try:
            for rec in records:
                self._add(rec)
            while len(self._order) > MAX_TABLE_ROWS:
                key = self._order.pop()
                self._records.pop(key, None)
                self.table.removeRow(self.table.rowCount() - 1)
        finally:
            self.table.setUpdatesEnabled(True)
        if not self._sized and self.table.rowCount():
            self._sized = True
            self.table.resizeColumnsToContents()
        self._update_count()

    def _add(self, rec: dict) -> None:
        key = rec.get("_key")
        if key is None:
            self._auto += 1
            key = ("auto", self._auto)
        else:
            key = ("key", str(key))
        if key in self._records:
            row = self._order.index(key)
        else:
            self.table.insertRow(0)
            self._order.insert(0, key)
            row = 0
        self._records[key] = rec
        alert = bool(rec.get("alert"))
        for c, (k, _) in enumerate(self.columns):
            item = QTableWidgetItem(cell_text(rec.get(k)))
            if alert:
                f = QFont(item.font())
                f.setBold(True)
                item.setFont(f)
                color = QColor(theme.tokens()["warn"])
                color.setAlpha(60)
                item.setBackground(QBrush(color))
            self.table.setItem(row, c, item)
        self._filter_row(row)

    def _row_text(self, row: int) -> str:
        return " ".join(self.table.item(row, c).text() for c in range(self.table.columnCount())
                        if self.table.item(row, c) is not None).lower()

    def _filter_row(self, row: int) -> None:
        text = self.filter.text().strip().lower()
        self.table.setRowHidden(row, bool(text) and text not in self._row_text(row))

    def _apply_filter(self) -> None:
        for row in range(self.table.rowCount()):
            self._filter_row(row)
        self._update_count()

    def _update_count(self) -> None:
        n = self.table.rowCount()
        shown = sum(1 for r in range(n) if not self.table.isRowHidden(r))
        self.count.setText(f"{n}" if shown == n else f"{shown} of {n}")

    def clear(self) -> None:
        self.table.setRowCount(0)
        self._order.clear()
        self._records.clear()
        self._update_count()

    def rows(self) -> list[dict]:
        """The records shown, top row first."""
        return [self._records[k] for k in self._order]

    def export_csv(self, path: Optional[str] = None) -> int:
        if path is None:
            path, _ = QFileDialog.getSaveFileName(self, "Export", "decoded.csv", "CSV files (*.csv)")
            if not path:
                return 0
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f)
                w.writerow([t for _, t in self.columns])
                n = 0
                for rec in reversed(self.rows()):                   # oldest first in the file
                    w.writerow([csv_safe(cell_text(rec.get(k))) for k, _ in self.columns])
                    n += 1
        except OSError as e:
            QMessageBox.warning(self, "Export", f"Could not write the file:\n{e}")
            return 0
        return n


def _setting_widget(s: Setting, value):
    tip = s.help
    if s.kind == "bool":
        w = QCheckBox(s.label)
        w.setChecked(bool(value))
    elif s.kind == "int":
        w = QSpinBox(minimum=int(max(s.minimum, -INT_LIMIT)), maximum=int(min(s.maximum, INT_LIMIT)))
        w.setValue(int(value))
    elif s.kind == "float":
        w = QDoubleSpinBox(decimals=3, minimum=max(s.minimum, -1e9), maximum=min(s.maximum, 1e9))
        w.setValue(float(value))
    elif s.kind == "choice":
        w = QComboBox()
        for v, label in s.choices:
            w.addItem(str(label), v)
        w.setCurrentIndex(max(0, w.findData(value)))
    else:
        w = QLineEdit(str(value))
        w.setMaxLength(MAX_TEXT_SETTING)
    if tip:
        w.setToolTip("<qt>" + html.escape(tip) + "</qt>")
    return w


def _widget_value(s: Setting, w):
    if s.kind == "bool":
        return w.isChecked()
    if s.kind in ("int", "float"):
        return w.value()
    if s.kind == "choice":
        return w.currentData()
    return w.text()


class PluginSettingsDialog(QDialog):
    """A form built from a plugin's Setting list."""

    def __init__(self, title: str, settings: tuple, values: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.settings = list(settings)
        self.widgets = {}
        form = QFormLayout()
        for s in self.settings:
            w = _setting_widget(s, values.get(s.key, s.default))
            self.widgets[s.key] = w
            form.addRow("" if s.kind == "bool" else s.label, w)
            if s.help:
                note = QLabel(html.escape(s.help))
                note.setWordWrap(True)
                note.setStyleSheet(f"color:{theme.tokens()['muted']}; font-size: 90%")
                form.addRow("", note)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel | QDialogButtonBox.RestoreDefaults)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        buttons.button(QDialogButtonBox.RestoreDefaults).clicked.connect(self.restore_defaults)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(buttons)
        self.setMinimumWidth(520)

    def restore_defaults(self) -> None:
        for s in self.settings:
            w = self.widgets[s.key]
            if s.kind == "bool":
                w.setChecked(bool(s.default))
            elif s.kind in ("int", "float"):
                w.setValue(s.default)
            elif s.kind == "choice":
                w.setCurrentIndex(max(0, w.findData(s.default)))
            else:
                w.setText(str(s.default))

    def values(self) -> dict:
        return {s.key: _widget_value(s, self.widgets[s.key]) for s in self.settings}


class PluginsDialog(QDialog):
    """Turn plugins on and off, change their settings, see what failed to load."""

    pluginsChanged = Signal()

    COLUMNS = ["On", "Plugin", "Version", "From", "Status"]

    def __init__(self, manager: PluginManager, open_folder: Callable[[], None], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Plugins")
        self.manager = manager
        self.table = QTableWidget(0, len(self.COLUMNS))
        self.table.setHorizontalHeaderLabels(self.COLUMNS)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.itemSelectionChanged.connect(self._show_selected)
        self.table.itemChanged.connect(self._on_item_changed)
        self.table.cellDoubleClicked.connect(lambda *_: self.edit_settings())
        self.about = QLabel("")
        self.about.setWordWrap(True)
        self.about.setTextFormat(Qt.RichText)
        self.settings_btn = QPushButton("Settings…")
        self.settings_btn.clicked.connect(self.edit_settings)
        folder = QPushButton("Open plugin folder")
        folder.clicked.connect(open_folder)
        self.problems = QPlainTextEdit(readOnly=True)
        self.problems.setMaximumHeight(90)
        note = QLabel("Plugin files (.py) in the plugin folder are loaded when the program starts. Plugins run "
                      "with the same rights as this program: only add plugins you trust. Attach a plugin to a "
                      "channel in the channel's settings or its right-click menu (Decoders).")
        note.setWordWrap(True)
        note.setStyleSheet(f"color:{theme.tokens()['muted']}")
        close = QDialogButtonBox(QDialogButtonBox.Close)
        close.rejected.connect(self.reject)
        row = QHBoxLayout()
        row.addWidget(self.settings_btn)
        row.addWidget(folder)
        row.addStretch(1)
        lay = QVBoxLayout(self)
        lay.addWidget(self.table)
        lay.addWidget(self.about)
        lay.addLayout(row)
        self.problems_label = QLabel("<b>Problems</b>")
        lay.addWidget(self.problems_label)
        lay.addWidget(self.problems)
        lay.addWidget(note)
        lay.addWidget(close)
        self.resize(760, 520)
        self.refresh()
        if self.table.rowCount():
            self.table.selectRow(0)

    def _plugins(self) -> list[LoadedPlugin]:
        return self.manager.plugins()

    def refresh(self) -> None:
        self.table.blockSignals(True)
        plugins = self._plugins()
        self.table.setRowCount(len(plugins))
        for r, lp in enumerate(plugins):
            on = QTableWidgetItem()
            on.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            on.setCheckState(Qt.Checked if lp.enabled else Qt.Unchecked)
            on.setData(Qt.UserRole, lp.id)
            self.table.setItem(r, 0, on)
            self.table.setItem(r, 1, QTableWidgetItem(lp.name))
            self.table.setItem(r, 2, QTableWidgetItem(str(lp.cls.version)))
            self.table.setItem(r, 3, QTableWidgetItem("built-in" if lp.builtin else lp.source))
            status = lp.error or ("on" if lp.enabled else "off")
            if lp.enabled and lp.dropped:
                status += f" ({lp.dropped} blocks skipped: too slow)"
            self.table.setItem(r, 4, QTableWidgetItem(status))
        self.table.blockSignals(False)
        text = "\n".join(f"{p.source}: {p.error}" for p in self.manager.problems)
        self.problems.setPlainText(text)
        self.problems.setVisible(bool(text))
        self.problems_label.setVisible(bool(text))
        self._show_selected()

    def selected(self) -> Optional[LoadedPlugin]:
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        if not rows:
            return None
        item = self.table.item(rows[0].row(), 0)
        return self.manager.get(item.data(Qt.UserRole)) if item is not None else None

    def _show_selected(self) -> None:
        lp = self.selected()
        if lp is None:
            self.about.setText("")
            self.settings_btn.setEnabled(False)
            return
        cls = lp.cls
        modes = ", ".join(cls.modes)
        by = f" by {html.escape(cls.author)}" if cls.author else ""
        self.about.setText(f"<b>{html.escape(cls.name)}</b> {html.escape(str(cls.version))}{by}<br>"
                           f"{html.escape(cls.description)}<br>"
                           f"<span style='color:{theme.tokens()['muted']}'>Works on {html.escape(modes)} "
                           f"channels.</span>")
        self.settings_btn.setEnabled(bool(cls.settings))

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if item.column() != 0:
            return
        pid = item.data(Qt.UserRole)
        self.manager.set_enabled(pid, item.checkState() == Qt.Checked)
        self.refresh()
        self.pluginsChanged.emit()

    def edit_settings(self) -> None:
        lp = self.selected()
        if lp is None or not lp.cls.settings:
            return
        dlg = PluginSettingsDialog(f"{lp.name} settings", lp.cls.settings, self.manager.settings_of(lp.id), self)
        if dlg.exec() == QDialog.Accepted:
            self.manager.set_settings(lp.id, dlg.values())
