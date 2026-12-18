"""Plugins in the GUI: the Plugins dialog, plugin settings forms and the tables of decoder tabs.

Records may mark characters of a column as doubtful (api.MARKS); the table underlines
them with a red wavy line, like a spelling checker. A plugin's "word_wrap" setting
(api.WORD_WRAP) makes its table wrap long text.
"""

from __future__ import annotations

import csv
import html
import os
from typing import Callable, Optional

from PySide6.QtCore import QEvent, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush, QColor, QFont, QPainterPath, QPalette, QPen, QTextCharFormat, QTextCursor, QTextDocument, QTextOption,
)
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog,
    QFormLayout, QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMenu, QMessageBox, QPlainTextEdit, QPushButton,
    QScrollArea, QSpinBox, QStyle, QStyledItemDelegate, QStyleOptionViewItem, QTableWidget, QTableWidgetItem,
    QTabWidget, QVBoxLayout, QWidget,
)

from ..activity import csv_safe
from ..plugins.api import MARKS, MAX_TEXT_SETTING, Setting
from ..plugins.manager import LoadedPlugin, PluginManager
from . import palette

MAX_TABLE_ROWS = 5000
INT_LIMIT = 2_000_000_000
MARKS_ROLE = Qt.UserRole + 1          # [(start, end), ...] of doubtful characters in a cell
DOUBTFUL_TIP = "Underlined characters were received damaged and may be wrong"


def clean_marks(marks, length: int) -> list[tuple[int, int]]:
    """Valid, sorted, non-overlapping character ranges within a text of `length`."""
    out: list[tuple[int, int]] = []
    if not isinstance(marks, (list, tuple)):
        return out
    for m in marks[:500]:
        try:
            a, b = int(m[0]), int(m[1])
        except (TypeError, ValueError, IndexError):
            continue
        a, b = max(0, a), min(length, b)
        if a < b:
            out.append((a, b))
    out.sort()
    merged: list[tuple[int, int]] = []
    for a, b in out:
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged


class MarkedTextDelegate(QStyledItemDelegate):
    """Draws cells with doubtful characters, underlining those with a wavy line (wrapping if the
    table wraps); other cells are drawn as usual."""

    def __init__(self, view: QTableWidget):
        super().__init__(view)
        self.view = view

    def _document(self, option: QStyleOptionViewItem, index, width: float | None) -> QTextDocument:
        doc = QTextDocument()
        doc.setDocumentMargin(3)
        doc.setDefaultFont(option.font)
        text_option = QTextOption()
        text_option.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere if width is not None
                                else QTextOption.NoWrap)
        doc.setDefaultTextOption(text_option)
        selected = bool(option.state & QStyle.State_Selected)
        normal = QTextCharFormat()
        normal.setForeground(option.palette.color(QPalette.HighlightedText if selected else QPalette.Text))
        QTextCursor(doc).insertText(str(index.data(Qt.DisplayRole) or ""), normal)
        if width is not None:
            doc.setTextWidth(max(10.0, width))
        return doc

    @staticmethod
    def _squiggles(painter, doc: QTextDocument, marks: list[tuple[int, int]]) -> None:
        """A red wavy line under each doubtful character range (on every line it spans)."""
        doc.documentLayout()                           # lays the text out
        block = doc.firstBlock()
        layout = block.layout()
        if layout is None:
            return
        pen = QPen(palette.color("bad"))
        pen.setWidthF(1.2)
        pen.setCapStyle(Qt.RoundCap)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        origin = layout.position()
        for a, b in marks:
            for i in range(layout.lineCount()):
                line = layout.lineAt(i)
                start, end = max(a, line.textStart()), min(b, line.textStart() + line.textLength())
                if start >= end:
                    continue
                x0 = origin.x() + line.cursorToX(start)[0]
                x1 = origin.x() + line.cursorToX(end)[0]
                y = origin.y() + line.y() + line.ascent() + 2.0
                path = QPainterPath()
                path.moveTo(x0, y)
                x, up, step = x0, True, 2.0
                while x < x1:
                    nx = min(x1, x + step)
                    path.lineTo(nx, y - 1.5 if up else y + 0.5)
                    x, up = nx, not up
                painter.drawPath(path)

    def paint(self, painter, option, index) -> None:
        if not index.data(MARKS_ROLE):
            super().paint(painter, option, index)
            return
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""                                   # background, selection and focus only
        style = opt.widget.style() if opt.widget is not None else QApplication.style()
        style.drawControl(QStyle.CE_ItemViewItem, opt, painter, opt.widget)
        rect = opt.rect
        doc = self._document(opt, index, rect.width() if self.view.wordWrap() else None)
        text = str(index.data(Qt.DisplayRole) or "")
        painter.save()
        top = max(0.0, (rect.height() - doc.size().height()) / 2)
        painter.translate(rect.left(), rect.top() + top)
        painter.setClipRect(QRectF(0, -top, rect.width(), rect.height()))
        doc.drawContents(painter, QRectF(0, -top, rect.width(), rect.height()))
        self._squiggles(painter, doc, clean_marks(index.data(MARKS_ROLE), len(text)))
        painter.restore()

    def sizeHint(self, option, index) -> QSize:
        if not index.data(MARKS_ROLE):
            return super().sizeHint(option, index)
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        width = self.view.columnWidth(index.column()) if self.view.wordWrap() else None
        doc = self._document(opt, index, width)
        return QSize(int(doc.idealWidth()) + 2, int(doc.size().height()) + 2)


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
    a line of text that grows); "alert": True highlights the row. The plugin can limit the columns
    shown (set_visible_columns, from Plugin.visible_columns), and the user can hide more by
    right-clicking the column titles (columnsChanged reports the keys they hid, to keep).
    """

    columnsChanged = Signal(list)

    def __init__(self, columns: tuple, parent=None):
        super().__init__(parent)
        self.columns = [(str(k), str(title)) for k, title in columns]
        self._offered: Optional[set] = None            # the plugin's choice (None: every column)
        self._hidden: set = set()                      # the user's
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
        hdr.setContextMenuPolicy(Qt.CustomContextMenu)
        hdr.customContextMenuRequested.connect(self._column_menu)
        hdr.setToolTip("Right-click to choose the columns")
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.verticalHeader().setVisible(False)
        self.table.setWordWrap(False)
        self.table.setItemDelegate(MarkedTextDelegate(self.table))
        self._relayout = QTimer(self, singleShot=True, interval=150)
        self._relayout.timeout.connect(self._fit_rows)
        hdr.sectionResized.connect(lambda *_: self.table.wordWrap() and self._relayout.start())
        row = QHBoxLayout()
        row.addWidget(self.filter, 1)
        row.addWidget(self.count)
        row.addWidget(clear)
        row.addWidget(export)
        # The plugin's status lines (host.status): what each channel is, what it found, what is missing.
        self.status = QLabel()
        self.status.setObjectName("pluginStatus")
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.status.setVisible(False)
        self._style_status()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.addWidget(self.status)
        lay.addLayout(row)
        lay.addWidget(self.table)
        self._sized = False

    def _style_status(self) -> None:
        t = palette.tokens()
        self.status.setStyleSheet(f"QLabel#pluginStatus {{ background: {t['alt']}; color: {t['text']}; "
                                  f"border-left: 3px solid {t['highlight']}; padding: 4px 8px; }}")

    def set_status(self, lines: list[str]) -> None:
        """The plugin's status lines at the top of its tab (hidden when there are none)."""
        self.status.setText("\n".join(lines))
        self.status.setVisible(bool(lines))

    def changeEvent(self, e) -> None:
        if e.type() == QEvent.PaletteChange:
            self._style_status()                    # light / dark or another theme
        super().changeEvent(e)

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
            if self.table.wordWrap():
                self._fit_rows()
        self._update_count()

    # ---------------------------------------------------------------- columns
    def set_visible_columns(self, keys) -> None:
        """The columns the plugin wants shown now (None: all of them)."""
        self._offered = None if keys is None else {str(k) for k in keys} & {k for k, _ in self.columns}
        if self._offered is not None and not self._offered:
            self._offered = None
        self._apply_columns()

    def set_hidden_columns(self, keys) -> None:
        """The columns the user hid (kept between sessions)."""
        self._hidden = {str(k) for k in keys} & {k for k, _ in self.columns}
        self._apply_columns()

    def offered_keys(self) -> list[str]:
        return [k for k, _ in self.columns if self._offered is None or k in self._offered]

    def visible_keys(self) -> list[str]:
        keys = [k for k in self.offered_keys() if k not in self._hidden]
        return keys or self.offered_keys()             # never an empty table

    def _apply_columns(self) -> None:
        shown = set(self.visible_keys())
        for i, (k, _) in enumerate(self.columns):
            self.table.setColumnHidden(i, k not in shown)

    def _column_menu(self, pos) -> None:
        menu = self.column_menu()
        menu.exec(self.table.horizontalHeader().mapToGlobal(pos))
        menu.deleteLater()

    def column_menu(self) -> QMenu:
        """The column titles' right-click menu: tick the columns to show."""
        menu = QMenu(self)
        for k, title in self.columns:
            if k not in self.offered_keys():
                continue
            a = menu.addAction(title)
            a.setCheckable(True)
            a.setChecked(k not in self._hidden)
            a.toggled.connect(lambda on, k=k: self._toggle_column(k, on))
        menu.addSeparator()
        menu.addAction("Show all columns", self._show_all_columns).setEnabled(bool(self._hidden))
        return menu

    def _toggle_column(self, key: str, on: bool) -> None:
        if on:
            self._hidden.discard(key)
        elif len([k for k in self.offered_keys() if k not in self._hidden]) > 1:
            self._hidden.add(key)                      # (the last visible column stays)
        self._apply_columns()
        self.columnsChanged.emit(sorted(self._hidden))

    def _show_all_columns(self) -> None:
        self._hidden.clear()
        self._apply_columns()
        self.columnsChanged.emit([])

    def set_word_wrap(self, on: bool) -> None:
        """Wrap long text onto several lines (rows grow), or keep every row one line high."""
        on = bool(on)
        if on == self.table.wordWrap():
            return
        self.table.setWordWrap(on)
        self._fit_rows()

    def _fit_rows(self) -> None:
        self.table.resizeRowsToContents()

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
        marks = rec.get(MARKS) if isinstance(rec.get(MARKS), dict) else {}
        for c, (k, _) in enumerate(self.columns):
            text = cell_text(rec.get(k))
            item = QTableWidgetItem(text)
            doubtful = clean_marks(marks.get(k), len(text))
            if doubtful:
                item.setData(MARKS_ROLE, doubtful)
                item.setToolTip(DOUBTFUL_TIP)
            if alert:
                f = QFont(item.font())
                f.setBold(True)
                item.setFont(f)
                color = QColor(palette.tokens()["warn"])
                color.setAlpha(60)
                item.setBackground(QBrush(color))
            self.table.setItem(row, c, item)
        if self.table.wordWrap():
            self.table.resizeRowToContents(row)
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
            shown = set(self.visible_keys())                         # the columns on screen
            cols = [(k, t) for k, t in self.columns if k in shown]
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f)
                w.writerow([t for _, t in cols])
                n = 0
                for rec in reversed(self.rows()):                   # oldest first in the file
                    w.writerow([csv_safe(cell_text(rec.get(k))) for k, _ in cols])
                    n += 1
        except OSError as e:
            QMessageBox.warning(self, "Export", f"Could not write the file:\n{e}")
            return 0
        return n


class FolderField(QWidget):
    """A folder setting: the path, and Browse... to pick the folder."""

    def __init__(self, value: str, title: str, parent=None):
        super().__init__(parent)
        self.title = title
        self.edit = QLineEdit(str(value))
        self.edit.setMaxLength(MAX_TEXT_SETTING)
        self.edit.setPlaceholderText("(none)")
        self.browse_button = QPushButton("Browse…")
        self.browse_button.clicked.connect(self.browse)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.edit, 1)
        lay.addWidget(self.browse_button)

    def text(self) -> str:
        return self.edit.text()

    def setText(self, text: str) -> None:
        self.edit.setText(str(text))

    def browse(self) -> None:
        start = self.text().strip().strip('"')
        while start and not os.path.isdir(start):              # the nearest folder that exists
            parent = os.path.dirname(start.rstrip("/\\"))
            start = "" if parent == start else parent
        path = QFileDialog.getExistingDirectory(self, self.title, start or os.path.expanduser("~"))
        if path:
            self.setText(os.path.normpath(path))


def _setting_widget(s: Setting, value):
    tip = s.help
    if s.kind == "folder":
        w = FolderField(value, s.label)
        if tip:
            w.edit.setToolTip("<qt>" + html.escape(tip) + "</qt>")
        return w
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


def _set_widget_value(s: Setting, w, value) -> None:
    if s.kind == "bool":
        w.setChecked(bool(value))
    elif s.kind in ("int", "float"):
        w.setValue(value)
    elif s.kind == "choice":
        w.setCurrentIndex(max(0, w.findData(value)))
    else:
        w.setText(str(value))


class PluginSettingsDialog(QDialog):
    """A form built from a plugin's Setting list, and the program's trunking tabs (Plugin.trunking)."""

    def __init__(self, title: str, settings: tuple, values: dict, parent=None, trunk=None, pages: tuple = ()):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.settings = list(settings)
        self.trunk_tabs = None
        self.widgets = {}
        body = QWidget()
        form = QFormLayout(body)
        self.buttons = {}
        for s in self.settings:
            w = _setting_widget(s, values.get(s.key, s.default))
            self.widgets[s.key] = w
            field = w
            if s.button:                           # the plugin's own button beside the setting (API 4)
                b = QPushButton(s.button[0])
                b.clicked.connect(lambda _=False, s=s: self.press(s))
                self.buttons[s.key] = b
                field = QWidget()
                row = QHBoxLayout(field)
                row.setContentsMargins(0, 0, 0, 0)
                row.addWidget(w, 1)
                row.addWidget(b)
            title = QLabel("" if s.kind == "bool" else s.label)
            title.setTextFormat(Qt.PlainText)           # the plugin's words exactly, never read as HTML
            form.addRow(title, field)
            if s.help:
                note = QLabel(s.help)
                note.setTextFormat(Qt.PlainText)
                note.setWordWrap(True)
                note.setStyleSheet(f"color:{palette.tokens()['muted']}; font-size: 90%")
                form.addRow("", note)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel | QDialogButtonBox.RestoreDefaults)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        buttons.button(QDialogButtonBox.RestoreDefaults).clicked.connect(self.restore_defaults)
        scroll = QScrollArea()                         # plugins can have many settings
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(body)
        lay = QVBoxLayout(self)
        self.setMinimumWidth(560)
        screen = QApplication.primaryScreen()
        avail = screen.availableGeometry() if screen is not None else None
        tall = avail.height() if avail is not None else 900
        if trunk is not None and pages:
            from .trunkpages import TrunkTabs
            self.trunk_tabs = TrunkTabs(trunk, tuple(pages))
            self.tabs = QTabWidget()
            if self.settings:
                self.tabs.addTab(scroll, "Settings")
            for name, page in self.trunk_tabs.pages:
                self.tabs.addTab(page, name)
            lay.addWidget(self.tabs, 1)
            wide = avail.width() if avail is not None else 1400
            self.resize(min(1060, int(wide * 0.9)), min(int(tall * 0.85), 700))
        else:
            self.tabs = None
            lay.addWidget(scroll)
            self.resize(600, min(int(tall * 0.8), body.sizeHint().height() + 90))
        lay.addWidget(buttons)

    def show_tab(self, name: str) -> None:
        if self.tabs is not None:
            for i in range(self.tabs.count()):
                if self.tabs.tabText(i) == name:
                    self.tabs.setCurrentIndex(i)

    def trunk_result(self):
        """The edited trunking data (TrunkEdit), or None when the plugin has no trunking tabs."""
        return self.trunk_tabs.commit() if self.trunk_tabs is not None else None

    def press(self, s: Setting) -> None:
        """A setting's button: the plugin's function, which may give the setting a new value."""
        w = self.widgets[s.key]
        try:
            new = s.button[1](self, _widget_value(s, w))
            if new is not None:
                _set_widget_value(s, w, s.clean(new))
        except Exception as e:                     # the plugin's code: report it, keep the dialog
            QMessageBox.warning(self, self.windowTitle(), f"{s.button[0].rstrip('…. ')}: {type(e).__name__}: {e}")

    def restore_defaults(self) -> None:
        for s in self.settings:
            _set_widget_value(s, self.widgets[s.key], s.default)

    def values(self) -> dict:
        return {s.key: _widget_value(s, self.widgets[s.key]) for s in self.settings}


PERMISSION_TEXT = {"network": "sends or receives data over the network",
                   "files": "reads or writes files outside its own data folder",
                   "process": "runs other programs", "listen": "accepts network connections"}


class PluginsDialog(QDialog):
    """Turn plugins on and off, change their settings, see what failed to load."""

    pluginsChanged = Signal()
    settingsChanged = Signal(str)                      # plugin id

    COLUMNS = ["On", "Plugin", "Version", "From", "Status"]

    def __init__(self, manager: PluginManager, open_folder: Callable[[], None], parent=None,
                 trunk: Optional[tuple] = None):
        super().__init__(parent)
        self.setWindowTitle("Plugins")
        self.manager = manager
        # (make(plugin id) -> TrunkEdit, apply(TrunkEdit)): the program's trunking data for Plugin.trunking tabs
        self.trunk = trunk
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
        self.settings_btn.clicked.connect(lambda: self.edit_settings())
        folder = QPushButton("Open plugin folder")
        folder.clicked.connect(open_folder)
        self.reload_btn = QPushButton("Reload")
        self.reload_btn.setToolTip("Load the plugin's files again after you edited them")
        self.reload_btn.clicked.connect(self.reload_selected)
        self.isolate_btn = QPushButton("Run in its own process")
        self.isolate_btn.setCheckable(True)
        self.isolate_btn.setToolTip("A crash or hang then only stops the plugin's own process (plugin-folder "
                                    "plugins only; their custom panel is replaced by the standard table)")
        self.isolate_btn.clicked.connect(self.toggle_isolated)
        hub = QPushButton("Get plugins…")
        hub.setToolTip("Install plugins from a plugin index (an address you choose)")
        hub.clicked.connect(self.open_hub)
        self.problems = QPlainTextEdit(readOnly=True)
        self.problems.setMaximumHeight(90)
        note = QLabel("Plugin files (.py) or plugin folders in the plugin folder are loaded when the program "
                      "starts; a plugin folder can be its own repository you clone in. Plugins run with the "
                      "same rights as this program: only add plugins you trust. Attach a plugin to a channel "
                      "in the channel's settings or its right-click menu (Decoders).")
        note.setWordWrap(True)
        note.setStyleSheet(f"color:{palette.tokens()['muted']}")
        close = QDialogButtonBox(QDialogButtonBox.Close)
        close.rejected.connect(self.reject)
        row = QHBoxLayout()
        row.addWidget(self.settings_btn)
        row.addWidget(self.reload_btn)
        row.addWidget(self.isolate_btn)
        row.addWidget(folder)
        row.addWidget(hub)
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
            src = QTableWidgetItem("built-in" if lp.builtin else lp.source)
            if lp.from_folder:
                src.setToolTip(lp.source)
            self.table.setItem(r, 3, src)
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
            self.reload_btn.setEnabled(False)
            self.isolate_btn.setEnabled(False)
            return
        self.reload_btn.setEnabled(lp.from_folder)
        self.isolate_btn.setEnabled(lp.from_folder and not lp.builtin)
        self.isolate_btn.setChecked(self.manager.store.isolated(lp.id))
        cls = lp.cls
        modes = ", ".join(cls.modes)
        by = f" by {html.escape(cls.author)}" if cls.author else ""
        self.about.setText(f"<b>{html.escape(cls.name)}</b> {html.escape(str(cls.version))}{by}<br>"
                           f"{html.escape(cls.description)}<br>"
                           f"<span style='color:{palette.tokens()['muted']}'>Works on {html.escape(modes)} "
                           f"channels.</span>" + self._permissions_html(cls)
                           + (f"<br><span style='color:{palette.tokens()['muted']}'>Files: "
                              f"{html.escape(lp.source)}</span>" if lp.from_folder else ""))
        self.settings_btn.setEnabled(bool(cls.settings) or bool(self._pages(cls)))

    @staticmethod
    def _permissions_html(cls) -> str:
        perms = [p for p in getattr(cls, "permissions", ()) or ()]
        if not perms:
            return ""
        return "<br><b>Declares that it:</b> " + html.escape(", ".join(PERMISSION_TEXT.get(p, p) for p in perms))

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if item.column() != 0:
            return
        pid = item.data(Qt.UserRole)
        on = item.checkState() == Qt.Checked
        lp = self.manager.get(pid)
        perms = list(getattr(lp.cls, "permissions", ()) or ()) if lp is not None else []
        if on and lp is not None and not lp.enabled and perms:
            text = (f"{lp.name} declares that it:\n\n" + "\n".join(f"  • {PERMISSION_TEXT.get(p, p)}" for p in perms)
                    + "\n\nTurn it on?")
            box = QMessageBox(QMessageBox.Question, "Turn on plugin", text, QMessageBox.Yes | QMessageBox.No, self)
            box.setTextFormat(Qt.PlainText)
            if box.exec() != QMessageBox.Yes:
                self.refresh()
                return
        self.manager.set_enabled(pid, on)
        self.refresh()
        self.pluginsChanged.emit()

    def reload_selected(self) -> None:
        lp = self.selected()
        if lp is None:
            return
        problem = self.manager.reload(lp.id)
        self.refresh()
        self.pluginsChanged.emit()
        box = QMessageBox(QMessageBox.Warning if problem else QMessageBox.Information, "Reload plugin",
                          f"Could not reload {lp.name} (the previous version keeps running):\n{problem}"
                          if problem else f"{lp.name} reloaded.", QMessageBox.Ok, self)
        box.setTextFormat(Qt.PlainText)
        box.exec()

    def toggle_isolated(self) -> None:
        lp = self.selected()
        if lp is None:
            return
        problem = self.manager.set_isolated(lp.id, self.isolate_btn.isChecked())
        if problem:
            QMessageBox.warning(self, "Plugins", problem)
        self.refresh()
        self.pluginsChanged.emit()

    def open_hub(self) -> None:
        from .hub import HubDialog
        dlg = HubDialog(self.manager, self)
        dlg.exec()
        if dlg.installed:
            QMessageBox.information(self, "Plugins", "Installed: " + ", ".join(dlg.installed) +
                                    "\n\nNew plugins are loaded when the program starts next time "
                                    "(an updated one can be reloaded here).")

    def _pages(self, cls) -> tuple:
        pages = getattr(cls, "trunking", ()) or ()
        return tuple(p for p in pages if isinstance(p, str)) if self.trunk is not None else ()

    def settings_dialog(self, lp: LoadedPlugin) -> Optional[PluginSettingsDialog]:
        pages = self._pages(lp.cls)
        if not lp.cls.settings and not pages:
            return None
        edit = self.trunk[0](lp.id) if pages else None
        return PluginSettingsDialog(f"{lp.name} settings", lp.cls.settings, self.manager.settings_of(lp.id), self,
                                    trunk=edit, pages=pages)

    def apply_settings(self, lp: LoadedPlugin, dlg: PluginSettingsDialog) -> None:
        self.manager.set_settings(lp.id, dlg.values())
        edit = dlg.trunk_result()
        if edit is not None:
            self.trunk[1](edit)
        self.settingsChanged.emit(lp.id)

    def edit_settings(self, tab: str = "") -> None:
        lp = self.selected()
        dlg = self.settings_dialog(lp) if lp is not None else None
        if dlg is None:
            return
        if tab:
            dlg.show_tab(tab)
        if dlg.exec() == QDialog.Accepted:
            self.apply_settings(lp, dlg)
