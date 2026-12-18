"""Trunking tabs in a trunking plugin's settings (Plugin.trunking): system configurations, talkgroup
lists, site lists or channel plans, and how followed calls are received.

The tabs edit copies (TrunkEdit); the settings dialog hands them back to the program when OK is pressed.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog, QFormLayout,
    QGridLayout, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QMenu, QMessageBox, QPlainTextEdit,
    QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from ..config import MAX_RECEIVERS
from ..trunking import (
    MAX_CHANNEL_NUMBER, MAX_LISTS, MAX_SITES, MAX_TALKGROUPS, PROTOCOL_NAMES, Site, SiteDB, Talkgroup, TalkgroupDB,
    TrunkLibrary, TrunkSettings, channel_plan_text, new_id, parse_channel_plan,
)
from . import palette

MAX_SHOWN = 5000                       # talkgroup rows shown at once (the filter finds the rest)
TG_COLS = ("Talkgroup", "Name", "Tag", "Category", "Priority", "Record", "Alert", "Lock out", "Encrypted",
           "Receiver", "Output device", "Heard", "Last heard")
C_TG, C_NAME, C_TAG, C_CAT, C_PRIO, C_REC, C_ALERT, C_LOCK, C_ENC, C_RX, C_DEV, C_HEARD, C_LAST = range(13)
SITE_COLS = ("System", "System ID", "RFSS", "Site", "Name", "County", "Control channels (MHz)", "Frequencies")
PLAN_COLS = ("System", "Site", "Name", "County", "Control channel (MHz)", "Channels (number = MHz)")
MIXED = "(mixed)"
NUMBERS_NOTE = ("RadioReference doesn't list NXDN channel numbers, and systems use their own: the top of the "
                "plugin's tab shows the number the control channel gives itself, and says if the plan numbers "
                "that frequency differently.")


@dataclass
class TrunkEdit:
    """What the trunking tabs of one plugin's settings edit (copies, applied on OK)."""

    plugin: str
    library: TrunkLibrary
    settings: TrunkSettings
    new_channels: list = field(default_factory=list)     # (name, Hz): control channels to add as channels

    @property
    def protocol(self) -> str:
        return PROTOCOL_NAMES.get(self.plugin, self.plugin.upper())


class _Hub(QObject):
    listsChanged = Signal()              # a list was added, renamed or removed


def _muted(text: str) -> QLabel:
    note = QLabel(text)
    note.setTextFormat(Qt.PlainText)
    note.setWordWrap(True)
    note.setStyleSheet(f"color:{palette.tokens()['muted']}")
    return note


def _item(text: str, editable: bool = False) -> QTableWidgetItem:
    it = QTableWidgetItem(text)
    if not editable:
        it.setFlags(it.flags() & ~Qt.ItemIsEditable)
    return it


def _fit_columns(table: QTableWidget) -> None:
    """Columns as wide as what they show (a sample of the rows), within limits."""
    h = table.horizontalHeader()
    h.setResizeContentsPrecision(200)
    h.setMaximumSectionSize(340)
    table.resizeColumnsToContents()


def _check(on: bool) -> QTableWidgetItem:
    it = QTableWidgetItem()
    it.setFlags((it.flags() | Qt.ItemIsUserCheckable) & ~Qt.ItemIsEditable)
    it.setCheckState(Qt.Checked if on else Qt.Unchecked)
    return it


def _report(parent, title: str, text: str, problems: list[str]) -> None:
    box = QMessageBox(QMessageBox.Information, title, text + (f"\n{len(problems)} line(s) skipped."
                                                             if problems else ""), QMessageBox.Ok, parent)
    box.setTextFormat(Qt.PlainText)
    if problems:
        box.setDetailedText("\n".join(problems))
    box.exec()


def _mhz(hz: float) -> str:
    return f"{hz / 1e6:.5f}"


def _hex(text: str) -> Optional[int]:
    t = text.strip().lower().removeprefix("0x")
    if not t:
        return None
    try:
        v = int(t, 16)
    except ValueError:
        raise ValueError("the system ID is hexadecimal, e.g. 2A5") from None
    if not 0 <= v <= 0xFFF:
        raise ValueError("the system ID is 3 hex digits at most")
    return v


def _save_text(parent, title: str, name: str, text: str, path: Optional[str] = None) -> Optional[str]:
    """Write an export: to `path`, or where the user chooses. Returns the path written (None if cancelled)."""
    if path is None:
        safe = "".join(c if c.isalnum() or c in " -_." else "_" for c in name).strip() or "export"
        path, _ = QFileDialog.getSaveFileName(parent, title, f"{safe}.csv", "CSV files (*.csv);;All files (*)")
        if not path:
            return None
    try:
        Path(path).write_text(text, encoding="utf-8-sig", newline="")
    except OSError as e:
        QMessageBox.warning(parent, title, f"Could not write the file:\n{e}")
        return None
    return path


# ============================================================================ choosing a list

class ListBar(QWidget):
    """The talkgroup list (or site list) shown in a tab, and New / Rename / Duplicate / Delete."""

    changed = Signal()

    def __init__(self, edit: TrunkEdit, hub: _Hub, kind: str, noun: str, parent=None):
        super().__init__(parent)
        self.edit, self.hub, self.kind, self.noun = edit, hub, kind, noun
        self.combo = QComboBox()
        self.combo.setMinimumWidth(220)
        self.combo.currentIndexChanged.connect(lambda _i: self.changed.emit())
        buttons = []
        for text, fn in (("New…", self.new), ("Rename…", self.rename), ("Duplicate", self.duplicate),
                         ("Delete…", self.delete)):
            b = QPushButton(text)
            b.clicked.connect(lambda _=False, fn=fn: fn())
            buttons.append(b)
        self.rename_btn, self.dup_btn, self.del_btn = buttons[1:]
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(QLabel(noun[:1].upper() + noun[1:] + ":"))
        row.addWidget(self.combo, 1)
        for b in buttons:
            row.addWidget(b)
        hub.listsChanged.connect(self.refresh)
        self.refresh()

    def lists(self) -> list:
        lib = self.edit.library
        return lib.talkgroup_lists_of(self.edit.plugin) if self.kind == "talkgroups" else \
            lib.site_lists_of(self.edit.plugin)

    def all_lists(self) -> list:
        lib = self.edit.library
        return lib.talkgroup_lists if self.kind == "talkgroups" else lib.site_lists

    def current(self):
        lid = self.combo.currentData()
        return next((x for x in self.lists() if x.id == lid), None)

    def refresh(self) -> None:
        keep = self.combo.currentData()
        self.combo.blockSignals(True)
        self.combo.clear()
        for x in self.lists():
            self.combo.addItem(x.name, x.id)
        i = self.combo.findData(keep)
        self.combo.setCurrentIndex(i if i >= 0 else (0 if self.combo.count() else -1))
        self.combo.blockSignals(False)
        has = self.combo.count() > 0
        for b in (self.rename_btn, self.dup_btn, self.del_btn):
            b.setEnabled(has)
        if self.combo.currentData() != keep:
            self.changed.emit()

    def select(self, lid: str) -> None:
        i = self.combo.findData(lid)
        if i >= 0:
            self.combo.setCurrentIndex(i)

    def _ask(self, title: str, text: str = "") -> Optional[str]:
        name, ok = QInputDialog.getText(self, title, "Name:", text=text)
        name = name.strip()[:64]
        return name if ok and name else None

    def _add(self, name: str):
        lib = self.edit.library
        if len(self.all_lists()) >= MAX_LISTS:
            QMessageBox.information(self, self.noun.capitalize(), f"At most {MAX_LISTS} lists.")
            return None
        x = lib.add_talkgroup_list(name, self.edit.plugin) if self.kind == "talkgroups" else \
            lib.add_site_list(name, self.edit.plugin)
        attr = "talkgroups" if self.kind == "talkgroups" else "sites"
        systems = lib.systems_of(self.edit.plugin)
        empty = [y for y in systems if not getattr(y, attr)]
        if not systems and len(lib.systems) < MAX_LISTS:
            # The plugin's first list: a system configuration that uses it (and the only list of the other
            # kind, if there is one), so it is used straight away.
            others = lib.site_lists_of(self.edit.plugin) if self.kind == "talkgroups" else \
                lib.talkgroup_lists_of(self.edit.plugin)
            other = others[0].id if len(others) == 1 else ""
            tg, st = (x.id, other) if self.kind == "talkgroups" else (other, x.id)
            default = name in (f"{self.edit.protocol} talkgroups", "Sites", "Channel plans")
            lib.add_system(f"{self.edit.protocol} system" if default else x.name, self.edit.plugin, tg, st)
        elif len(empty) == 1:
            setattr(empty[0], attr, x.id)             # the one configuration without a list of this kind uses it
        self.hub.listsChanged.emit()
        self.select(x.id)
        return x

    def new(self, name: Optional[str] = None):
        name = name or self._ask(f"New {self.noun}")
        return self._add(name) if name else None

    def ensure(self, name: str):
        """The list shown, or a new one called `name` when there is none yet."""
        return self.current() or self._add(name or self.noun.capitalize())

    def rename(self, name: Optional[str] = None) -> None:
        x = self.current()
        if x is None:
            return
        name = name or self._ask(f"Rename {self.noun}", x.name)
        if not name or name == x.name:
            return
        x.name = self.edit.library.unique_name([y for y in self.lists() if y is not x], name, self.edit.plugin)
        self.hub.listsChanged.emit()

    def duplicate(self) -> None:
        x = self.current()
        if x is None or len(self.all_lists()) >= MAX_LISTS:
            return
        y = x.copy()
        y.id = new_id()
        y.name = self.edit.library.unique_name(self.lists(), f"{x.name} copy", self.edit.plugin)
        self.all_lists().append(y)
        self.hub.listsChanged.emit()
        self.select(y.id)

    def delete(self, confirm: bool = True) -> None:
        x = self.current()
        if x is None:
            return
        if confirm and QMessageBox.question(self, f"Delete {self.noun}",
                                            f"Delete the {self.noun} '{x.name}'? System configurations using it "
                                            "will have none.") != QMessageBox.Yes:
            return
        if self.kind == "talkgroups":
            self.edit.library.remove_talkgroup_list(x.id)
        else:
            self.edit.library.remove_site_list(x.id)
        self.hub.listsChanged.emit()


# ============================================================================ pasting

class PasteDialog(QDialog):
    """Paste text copied from a RadioReference page (or load a file)."""

    def __init__(self, title: str, help_text: str, parent=None, system_fields: bool = False,
                 site_fields: bool = False):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(760, 480)
        lay = QVBoxLayout(self)
        note = QLabel(help_text)
        note.setTextFormat(Qt.PlainText)
        note.setWordWrap(True)
        lay.addWidget(note)
        self.system = QLineEdit()
        self.system.setPlaceholderText("e.g. TACN")
        self.sysid = QLineEdit()
        self.sysid.setPlaceholderText("hex, e.g. 2A5 (optional)")
        self.site_name = QLineEdit()
        self.site_name.setPlaceholderText("e.g. Clarksville West")
        self.site_no = QLineEdit()
        self.site_no.setPlaceholderText("e.g. 14 (optional)")
        self.first = QSpinBox(minimum=0, maximum=MAX_CHANNEL_NUMBER)
        self.first.setValue(1)
        self.first.setToolTip("The control channel sends channel numbers: the frequencies are numbered from "
                              "this in the order given. Systems use their own numbers, so check them")
        if system_fields or site_fields:
            f = QFormLayout()
            f.addRow("System name", self.system)
            if system_fields:
                f.addRow("System ID", self.sysid)
            if site_fields:
                f.addRow("Site name", self.site_name)
                f.addRow("Site number", self.site_no)
                f.addRow("Number the channels from", self.first)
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

    def sysid_value(self) -> Optional[int]:
        try:
            v = _hex(self.sysid.text())
        except ValueError:
            return None
        return v if v else None

    def site_value(self) -> Optional[int]:
        t = self.site_no.text().strip()
        return int(t) if t.isdigit() and int(t) <= 9999 else None


# ============================================================================ editing several at once

class _Fields(QWidget):
    """Rows of editors; with several items, each has a tick: only ticked ones are changed."""

    def __init__(self, multi: bool, parent=None):
        super().__init__(parent)
        self.multi = multi
        self.grid = QGridLayout(self)
        self.grid.setColumnStretch(1, 1)
        self.rows: dict[str, tuple[Optional[QCheckBox], QWidget]] = {}

    def add(self, key: str, label: str, editor: QWidget, always: bool = False) -> None:
        r = self.grid.rowCount()
        if self.multi and not always:
            box = QCheckBox(label)
            box.setToolTip("Ticked: changed for every selected row. Changing the value ticks it.")
            self.grid.addWidget(box, r, 0)
            # Using the editor ticks the box.
            for sig in ("textEdited", "valueChanged", "activated", "textChanged"):
                s = getattr(editor, sig, None)
                if s is not None:
                    s.connect(lambda *_a, b=box: b.setChecked(True))
        else:
            box = None
            title = QLabel(label)
            self.grid.addWidget(title, r, 0)
        self.grid.addWidget(editor, r, 1)
        self.rows[key] = (box, editor)

    def changing(self, key: str) -> bool:
        box, _ = self.rows[key]
        return box is None or box.isChecked()

    def tick(self, key: str) -> None:
        box, _ = self.rows.get(key, (None, None))
        if box is not None:
            box.setChecked(True)


def _yes_no(multi: bool, value: Optional[bool]) -> QComboBox:
    """Yes / No; with several rows that differ, "(mixed)" until one is chosen."""
    c = QComboBox()
    if multi and value is None:
        c.addItem(MIXED, None)
    c.addItem("Yes", True)
    c.addItem("No", False)
    c.setCurrentIndex(c.findData(value) if value is not None else 0)
    return c


def _shared(values: list):
    """The value every item has, or None."""
    return values[0] if values and all(v == values[0] for v in values) else None


class TalkgroupEditDialog(QDialog):
    """Edit one talkgroup, or the same settings of several at once."""

    def __init__(self, groups: list[Talkgroup], parent=None, taken: Callable[[int], bool] = lambda n: False):
        super().__init__(parent)
        self.groups = groups
        self.taken = taken
        multi = len(groups) > 1
        self.setWindowTitle(f"Edit {len(groups)} talkgroups" if multi else f"Edit talkgroup {groups[0].tg}")
        f = self.fields = _Fields(multi)
        first = groups[0]

        def same(attr):
            return _shared([getattr(t, attr) for t in groups])
        if not multi:
            self.number = QLineEdit(str(first.tg))
            f.add("tg", "Talkgroup", self.number)
            self.name = QLineEdit(first.name)
            self.name.setMaxLength(64)
            f.add("name", "Name", self.name)
        self.tag = QLineEdit(same("tag") or "")
        self.tag.setMaxLength(32)
        f.add("tag", "Tag", self.tag)
        self.category = QLineEdit(same("category") or "")
        self.category.setMaxLength(64)
        f.add("category", "Category", self.category)
        for attr, w in (("tag", self.tag), ("category", self.category)):
            if multi and same(attr) is None:
                w.setPlaceholderText(MIXED)
        self.priority = QSpinBox(minimum=1, maximum=10)
        self.priority.setValue(same("priority") or 5)
        self.priority.setToolTip("1 = highest. When too many calls run at once, the lowest priority one makes way")
        f.add("priority", "Priority", self.priority)
        self.flags = {}
        for attr, label in (("record", "Record"), ("alert", "Alert"), ("lockout", "Lock out (don't follow)"),
                            ("encrypted", "Encrypted")):
            c = _yes_no(multi, same(attr))
            self.flags[attr] = c
            f.add(attr, label, c)
        self.receiver = QComboBox()
        self.receiver.addItem("Any receiver", 0)
        for k in range(1, MAX_RECEIVERS + 1):
            self.receiver.addItem(f"Only receiver {k}" + (" (the main one)" if k == 1 else ""), k)
        rv = same("receiver")
        self.receiver.setCurrentIndex(max(0, self.receiver.findData(rv if rv is not None else 0)))
        f.add("receiver", "Receiver", self.receiver)
        self.device = QLineEdit(same("audio_device") or "")
        self.device.setPlaceholderText("default output")
        f.add("audio_device", "Output device", self.device)
        lay = QVBoxLayout(self)
        if multi:
            lay.addWidget(_muted("Tick what to change; the rest of each talkgroup stays as it is."))
        lay.addWidget(f)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._ok)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)
        self.new_number: Optional[int] = None

    def _ok(self) -> None:
        if not self.fields.multi:
            t = self.number.text().strip()
            if not t.isdigit() or not 0 <= int(t) < 2 ** 32:
                QMessageBox.warning(self, self.windowTitle(), "The talkgroup is a number.")
                return
            n = int(t)
            if n != self.groups[0].tg and self.taken(n):
                QMessageBox.warning(self, self.windowTitle(), f"Talkgroup {n} is in the list already.")
                return
            self.new_number = n if n != self.groups[0].tg else None
        self.accept()

    def apply(self) -> None:
        f = self.fields
        for t in self.groups:
            if not f.multi:
                name = self.name.text().strip()[:64]
                if name != t.name:
                    t.name, t.unknown = name, False
            if f.changing("tag"):
                t.tag = self.tag.text().strip()[:32]
            if f.changing("category"):
                t.category = self.category.text().strip()[:64]
            if f.changing("priority"):
                t.priority = self.priority.value()
            for attr, c in self.flags.items():
                if f.changing(attr) and c.currentData() is not None:
                    setattr(t, attr, bool(c.currentData()))
            if f.changing("receiver"):
                t.receiver = int(self.receiver.currentData())
            if f.changing("audio_device"):
                t.audio_device = self.device.text().strip()[:256]
            if f.multi and any(f.changing(k) for k in ("tag", "category", "priority", "record", "alert", "lockout")):
                t.unknown = False


class SiteEditDialog(QDialog):
    """Edit one site (or channel plan), or the same settings of several at once."""

    def __init__(self, sites: list[Site], numbered: bool, parent=None):
        super().__init__(parent)
        self.sites, self.numbered = sites, numbered
        multi = len(sites) > 1
        what = "channel plan" if numbered else "site"
        self.setWindowTitle(f"Edit {len(sites)} {what}s" if multi else f"Edit {what}")
        f = self.fields = _Fields(multi)
        first = sites[0]

        def same(attr):
            return _shared([getattr(x, attr) for x in sites])
        self.system = QLineEdit(same("system") or "")
        self.system.setMaxLength(64)
        f.add("system", "System name", self.system)
        sid = same("sysid")
        self.sysid = QLineEdit("" if sid is None else f"{sid:03X}")
        self.sysid.setPlaceholderText("hex, e.g. 2A5 (optional)")
        f.add("sysid", "System ID", self.sysid)
        if not numbered:
            rf = same("rfss")
            self.rfss = QLineEdit("" if rf is None else str(rf))
            self.rfss.setPlaceholderText("optional")
            f.add("rfss", "RFSS", self.rfss)
        if not multi:
            self.site_no = QLineEdit(str(first.site))
            f.add("site", "Site", self.site_no)
            self.name = QLineEdit(first.name)
            self.name.setMaxLength(64)
            f.add("name", "Name", self.name)
        self.county = QLineEdit(same("county") or "")
        self.county.setMaxLength(64)
        f.add("county", "County", self.county)
        if not multi:
            self.freqs = QPlainTextEdit()
            self.freqs.setFixedHeight(90)
            if numbered:
                self.freqs.setPlainText(channel_plan_text(first))
                self.freqs.setToolTip("number=MHz, a 'c' after a control channel; or frequencies in channel order")
                f.add("plan", "Channels", self.freqs)
            else:
                ctl = set(first.control)
                self.freqs.setPlainText(" ".join(f"{_mhz(x)}{'c' if x in ctl else ''}" for x in first.freqs))
                self.freqs.setToolTip("MHz; a 'c' after a control channel")
                f.add("freqs", "Frequencies", self.freqs)
        lay = QVBoxLayout(self)
        if multi:
            lay.addWidget(_muted("Tick what to change; the rest of each site stays as it is."))
        lay.addWidget(f)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._ok)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)
        self.resize(560, self.sizeHint().height())
        self._parsed: Optional[tuple] = None

    def _ok(self) -> None:
        f = self.fields
        try:
            if f.changing("sysid"):
                _hex(self.sysid.text())
            if not self.numbered and f.changing("rfss"):
                t = self.rfss.text().strip()
                if t and not (t.isdigit() and int(t) <= 255):
                    raise ValueError("the RFSS is a number from 0 to 255")
            if not f.multi:
                t = self.site_no.text().strip()
                if not (t.isdigit() and int(t) <= 9999):
                    raise ValueError("the site is a number from 0 to 9999")
                plan, ctl, bad = parse_channel_plan(self.freqs.toPlainText())
                if bad:
                    raise ValueError("not understood: " + ", ".join(bad[:5]))
                self._parsed = (plan, ctl)
        except ValueError as e:
            QMessageBox.warning(self, self.windowTitle(), str(e)[:1].upper() + str(e)[1:] + ".")
            return
        self.accept()

    def apply(self) -> None:
        f = self.fields
        sysid = _hex(self.sysid.text()) if f.changing("sysid") else None
        rfss = None
        if not self.numbered and f.changing("rfss"):
            t = self.rfss.text().strip()
            rfss = int(t) if t else None
        for x in self.sites:
            if f.changing("system"):
                x.system = self.system.text().strip()[:64]
            if f.changing("sysid"):
                x.sysid = sysid
            if not self.numbered and f.changing("rfss"):
                x.rfss = rfss
            if f.changing("county"):
                x.county = self.county.text().strip()[:64]
            if not f.multi:
                x.site = int(self.site_no.text().strip())
                x.name = self.name.text().strip()[:64]
                plan, ctl = self._parsed or ([], [])
                x.freqs = [hz for _, hz in plan]
                x.control = ctl[:16]
                x.plan = plan if self.numbered else []


# ============================================================================ the tabs

class TalkgroupPage(QWidget):
    """A talkgroup list: names, priority, recording, lock-outs..."""

    def __init__(self, edit: TrunkEdit, hub: _Hub, parent=None):
        super().__init__(parent)
        self.edit = edit
        self.bar = ListBar(edit, hub, "talkgroups", "talkgroup list")
        self.bar.changed.connect(self._fill)
        self.table = QTableWidget(0, len(TG_COLS))
        self.table.setHorizontalHeaderLabels(TG_COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed)
        self.table.cellDoubleClicked.connect(self._double_clicked)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._menu)
        self.table.itemSelectionChanged.connect(self._sync)
        self.only_unknown = QCheckBox("Only unknown (heard, not in your list)")
        self.only_unknown.toggled.connect(self._fill)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Filter")
        self.search.textChanged.connect(self._fill)
        self.count = QLabel()
        b = {}
        for key, text, tip, fn in (
                ("paste", "Paste from RadioReference…", "Copy the talkgroup table from a RadioReference system page "
                 "and paste it", self.paste),
                ("import", "Import CSV…", "RadioReference talkgroup export (Decimal, Hex, Alpha Tag, Mode, "
                 "Description, Tag...), a list exported here, or a simple talkgroup,name list", self.import_csv),
                ("export", "Export CSV…", "Save the talkgroups shown (all of the list unless it is filtered) as a "
                 "CSV file", self.export_csv),
                ("edit", "Edit selected…", "Change the settings of the selected talkgroups (select several with "
                 "Ctrl or Shift)", self.edit_selected),
                ("lock_enc", "Lock out encrypted", "Lock out every talkgroup RadioReference lists as encrypted "
                 "(mode DE, TE...)", self.lock_encrypted),
                ("add", "Add", "", self.add),
                ("remove", "Remove selected", "", self.remove)):
            btn = QPushButton(text)
            btn.setToolTip(tip)
            btn.clicked.connect(lambda _=False, fn=fn: fn())
            b[key] = btn
        self.buttons = b
        top = QHBoxLayout()
        top.addWidget(self.search, 1)
        top.addWidget(self.only_unknown)
        top.addWidget(self.count)
        row = QHBoxLayout()
        for k in ("paste", "import", "export"):
            row.addWidget(b[k])
        row.addStretch(1)
        row2 = QHBoxLayout()
        for k in ("edit", "lock_enc"):
            row2.addWidget(b[k])
        row2.addStretch(1)
        row2.addWidget(b["add"])
        row2.addWidget(b["remove"])
        lay = QVBoxLayout(self)
        lay.addWidget(self.bar)
        lay.addLayout(row)
        lay.addLayout(top)
        lay.addLayout(row2)
        lay.addWidget(self.table, 1)
        lay.addWidget(_muted("Edit names, tags and priorities in the table, or select several talkgroups and press "
                             "Edit selected to change them together. Locked-out talkgroups are not followed. "
                             "Receiver: 'any', or the number of the only receiver that may follow it."))
        self._shown: Optional[TalkgroupDB] = None
        self._rows: list[int] = []
        self._fill()

    # ------------------------------------------------------------ table
    def groups(self) -> Optional[TalkgroupDB]:
        x = self.bar.current()
        return x.groups if x is not None else None

    def _fill(self) -> None:
        self.commit()
        db = self.groups()
        self._shown = db
        flt = self.search.text().strip().lower()
        rows = []
        for t in sorted(db.by_tg.values(), key=lambda t: t.tg) if db is not None else []:
            if self.only_unknown.isChecked() and not t.unknown:
                continue
            if flt and flt not in f"{t.tg} {t.name} {t.tag} {t.category}".lower():
                continue
            rows.append(t)
        total = len(rows)
        rows = rows[:MAX_SHOWN]
        tbl = self.table
        tbl.setUpdatesEnabled(False)
        tbl.clearContents()
        tbl.setRowCount(len(rows))
        self._rows = [t.tg for t in rows]
        for i, t in enumerate(rows):
            tbl.setItem(i, C_TG, _item(str(t.tg)))
            tbl.setItem(i, C_NAME, _item(t.name, True))
            tbl.setItem(i, C_TAG, _item(t.tag, True))
            tbl.setItem(i, C_CAT, _item(t.category, True))
            tbl.setItem(i, C_PRIO, _item(str(t.priority), True))
            for col, val in ((C_REC, t.record), (C_ALERT, t.alert), (C_LOCK, t.lockout), (C_ENC, t.encrypted)):
                tbl.setItem(i, col, _check(val))
            tbl.setItem(i, C_RX, _item(str(t.receiver) if t.receiver else "any", True))
            tbl.setItem(i, C_DEV, _item(t.audio_device, True))
            tbl.setItem(i, C_HEARD, _item(str(t.count) if t.count else ""))
            tbl.setItem(i, C_LAST, _item(datetime.fromtimestamp(t.last_seen).strftime("%Y-%m-%d %H:%M")
                                         if t.last_seen else ""))
        _fit_columns(tbl)
        tbl.setUpdatesEnabled(True)
        n = len(db.by_tg) if db is not None else 0
        self.count.setText(f"{total} of {n}" + (f" (first {MAX_SHOWN} shown)" if total > MAX_SHOWN else ""))
        self._sync()

    def _sync(self) -> None:
        has = self.groups() is not None
        sel = bool(self.selected())
        for k in ("export", "lock_enc", "add"):
            self.buttons[k].setEnabled(has)
        for k in ("edit", "remove"):
            self.buttons[k].setEnabled(sel)

    def commit(self) -> None:
        """Copy what was typed in the table into the list shown."""
        db = getattr(self, "_shown", None)
        if db is None:
            return
        tbl = self.table
        for i, tg in enumerate(self._rows):
            t = db.by_tg.get(tg)
            if t is None or tbl.item(i, C_NAME) is None:
                continue
            name = tbl.item(i, C_NAME).text().strip()[:64]
            if name != t.name:
                t.name, t.unknown = name, False
            t.tag = tbl.item(i, C_TAG).text().strip()[:32]
            t.category = tbl.item(i, C_CAT).text().strip()[:64]
            try:
                t.priority = min(10, max(1, int(tbl.item(i, C_PRIO).text())))
            except ValueError:
                pass
            t.record = tbl.item(i, C_REC).checkState() == Qt.Checked
            t.alert = tbl.item(i, C_ALERT).checkState() == Qt.Checked
            t.lockout = tbl.item(i, C_LOCK).checkState() == Qt.Checked
            t.encrypted = tbl.item(i, C_ENC).checkState() == Qt.Checked
            rv = tbl.item(i, C_RX).text().strip().lower()
            t.receiver = int(rv) if rv.isdigit() and 1 <= int(rv) <= MAX_RECEIVERS else 0
            t.audio_device = tbl.item(i, C_DEV).text().strip()[:256]

    def selected(self) -> list[int]:
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        return [self._rows[r] for r in rows if r < len(self._rows)]

    def select(self, tgs: list[int]) -> None:
        want = set(tgs)
        self.table.clearSelection()
        mode = self.table.selectionMode()
        self.table.setSelectionMode(QAbstractItemView.MultiSelection)
        for i, tg in enumerate(self._rows):
            if tg in want:
                self.table.selectRow(i)
        self.table.setSelectionMode(mode)

    def _double_clicked(self, row: int, col: int) -> None:
        if col in (C_TG, C_HEARD, C_LAST):
            self.edit_selected()

    def _menu(self, pos) -> None:
        if not self.selected():
            return
        m = QMenu(self)
        m.addAction("Edit…", self.edit_selected)
        m.addSeparator()
        for attr, on, text in (("lockout", True, "Lock out"), ("lockout", False, "Don't lock out"),
                               ("record", True, "Record"), ("record", False, "Don't record"),
                               ("alert", True, "Alert"), ("alert", False, "Don't alert")):
            m.addAction(text, lambda a=attr, v=on: self.set_selected(a, v))
        m.addSeparator()
        m.addAction("Remove", self.remove)
        self._last_menu = m
        m.setAttribute(Qt.WA_DeleteOnClose)
        m.popup(self.table.viewport().mapToGlobal(pos))

    def set_selected(self, attr: str, value) -> None:
        self.commit()
        db, chosen = self.groups(), self.selected()
        if db is None:
            return
        for tg in chosen:
            if tg in db.by_tg:
                setattr(db.by_tg[tg], attr, value)
        self._shown = None                       # changed here: don't copy the old table back over it
        self._fill()
        self.select(chosen)

    # ------------------------------------------------------------ actions
    def edit_selected(self, run: bool = True) -> Optional[TalkgroupEditDialog]:
        self.commit()
        db, chosen = self.groups(), self.selected()
        if db is None or not chosen:
            return None
        groups = [db.by_tg[tg] for tg in chosen if tg in db.by_tg]
        dlg = TalkgroupEditDialog(groups, self, taken=lambda n: n in db.by_tg)
        if run and dlg.exec() == QDialog.Accepted:
            self.apply_edit(dlg)
        return dlg

    def apply_edit(self, dlg: TalkgroupEditDialog) -> None:
        db = self.groups()
        dlg.apply()
        chosen = [t.tg for t in dlg.groups]
        if dlg.new_number is not None and db is not None:
            t = dlg.groups[0]
            db.by_tg.pop(t.tg, None)
            t.tg = dlg.new_number
            db.by_tg[t.tg] = t
            chosen = [t.tg]
        self._shown = None                       # the dialog changed them: don't copy the old table back
        self._fill()
        self.select(chosen)

    def _merge(self, text: str, title: str) -> None:
        self.commit()
        lst = self.bar.ensure(f"{self.edit.protocol} talkgroups")
        if lst is None:
            return
        n, problems = lst.groups.import_csv(text)
        self._shown = None
        self._fill()
        _report(self, title, f"Imported {n} talkgroup(s) into '{lst.name}'.", problems)

    def import_csv(self, path: Optional[str] = None) -> None:
        if path is None:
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

    def paste(self, text: Optional[str] = None) -> None:
        if text is None:
            dlg = PasteDialog("Talkgroups from RadioReference",
                              "On RadioReference, open the system's page, select the talkgroup table including its "
                              "header row (DEC, HEX, Mode, Alpha Tag, Description, Tag) and copy it. Category "
                              "headings are kept. Mode DE / TE marks encrypted talkgroups. They go into the "
                              "talkgroup list shown (a new one if there is none).", self)
            if not dlg.exec():
                return
            text = dlg.text.toPlainText()
        if text.strip():
            self._merge(text, "Talkgroups from RadioReference")

    def export_csv(self, path: Optional[str] = None) -> Optional[str]:
        self.commit()
        lst, db = self.bar.current(), self.groups()
        if lst is None or db is None:
            return None
        rows = [db.by_tg[tg] for tg in self._rows if tg in db.by_tg]
        shown = len(rows) == len(db.by_tg) or self.search.text().strip() or self.only_unknown.isChecked()
        if not shown:                                     # the table shows only the first rows
            rows = sorted(db.by_tg.values(), key=lambda t: t.tg)
        return _save_text(self, "Export talkgroups", lst.name, TalkgroupDB.export_csv(rows), path)

    def lock_encrypted(self) -> int:
        self.commit()
        db = self.groups()
        n = 0
        for t in db.by_tg.values() if db is not None else []:
            if t.encrypted and not t.lockout:
                t.lockout = True
                n += 1
        self._shown = None
        self._fill()
        return n

    def add(self) -> None:
        self.commit()
        db = self.groups()
        if db is None or len(db.by_tg) >= MAX_TALKGROUPS:
            return
        tg = max(db.by_tg, default=0) + 1
        db.by_tg[tg] = Talkgroup(tg, name="New talkgroup")
        self.search.clear()
        self._fill()
        self.select([tg])

    def remove(self) -> None:
        self.commit()
        db = self.groups()
        for tg in self.selected():
            if db is not None:
                db.by_tg.pop(tg, None)
        self._fill()


class SitePage(QWidget):
    """A site list (P25) or a list of channel plans (NXDN: each site's numbered channels)."""

    def __init__(self, edit: TrunkEdit, hub: _Hub, numbered: bool, parent=None):
        super().__init__(parent)
        self.edit, self.numbered = edit, numbered
        noun = "channel plan list" if numbered else "site list"
        self.bar = ListBar(edit, hub, "sites", noun)
        self.bar.changed.connect(self._fill)
        cols = PLAN_COLS if numbered else SITE_COLS
        self.table = QTableWidget(0, len(cols))
        self.table.setHorizontalHeaderLabels(cols)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.cellDoubleClicked.connect(lambda *_: self.edit_selected())
        self.table.itemSelectionChanged.connect(self._sync)
        b = {}
        for key, text, tip, fn in (
                ("paste", "Paste from RadioReference…",
                 "Paste a site's frequencies, or the site table, copied from RadioReference (or load a CSV "
                 "exported here)" if numbered else
                 "Paste the site table copied from a RadioReference system page (or load a CSV exported here)",
                 self.paste),
                ("export", "Export CSV…", "Save the list as a CSV file", self.export_csv),
                ("edit", "Edit selected…", "Change the selected " + ("channel plans" if numbered else "sites") +
                 " (select several with Ctrl or Shift)", self.edit_selected),
                ("control", "Add control channels",
                 f"Add a channel for each control channel of the selected rows, decoded by the {edit.protocol} "
                 "plugin", self.add_control),
                ("add", "Add", "", self.add),
                ("remove", "Remove selected", "", self.remove)):
            btn = QPushButton(text)
            btn.setToolTip(tip)
            btn.clicked.connect(lambda _=False, fn=fn: fn())
            b[key] = btn
        self.buttons = b
        row = QHBoxLayout()
        for k in ("paste", "export"):
            row.addWidget(b[k])
        row.addStretch(1)
        row2 = QHBoxLayout()
        for k in ("edit", "control"):
            row2.addWidget(b[k])
        row2.addStretch(1)
        row2.addWidget(b["add"])
        row2.addWidget(b["remove"])
        lay = QVBoxLayout(self)
        lay.addWidget(self.bar)
        if numbered:
            lay.addWidget(_muted(
                f"{edit.protocol} control channels send channel numbers, so each site needs its channel plan: "
                "which frequency each channel number is. On RadioReference, open the system and copy a site's "
                "frequencies (e.g. 453.400c 452.4375 453.125 ...), or the whole site table, and paste it: the "
                "frequencies are numbered 1, 2, 3... in the order given, and 'c' marks the control channel. "
                + NUMBERS_NOTE + " Double-click a site to change its numbers. The plugin uses the plan of the "
                "site whose control channel it is decoding."))
        else:
            lay.addWidget(_muted(
                "Sites name the site a control channel belongs to in the call log, and give you its control "
                "channels. On RadioReference, open the system (e.g. TACN), select the site table (RFSS, Site, "
                "Name, County, Freqs) and copy it; control channels are marked 'c'."))
        lay.addLayout(row)
        lay.addLayout(row2)
        lay.addWidget(self.table, 1)
        self._fill()

    def sites(self) -> Optional[SiteDB]:
        x = self.bar.current()
        return x.sites if x is not None else None

    def _fill(self) -> None:
        db = self.sites()
        rows = db.sites if db is not None else []
        t = self.table
        t.clearContents()
        t.setRowCount(len(rows))
        for i, x in enumerate(rows):
            if self.numbered:
                ctl = x.control or [f for _, f in x.plan[:1]]
                vals = (x.system, str(x.site), x.name, x.county, ", ".join(_mhz(f) for f in ctl),
                        channel_plan_text(x))
            else:
                vals = (x.system, "" if x.sysid is None else f"{x.sysid:03X}",
                        "" if x.rfss is None else str(x.rfss), str(x.site), x.name, x.county,
                        ", ".join(_mhz(f) for f in x.control), ", ".join(_mhz(f) for f in x.freqs))
            for c, v in enumerate(vals):
                it = _item(v)
                if len(v) > 40:
                    it.setToolTip(v)                     # the whole channel plan / frequency list
                t.setItem(i, c, it)
        _fit_columns(t)
        self._sync()

    def _sync(self) -> None:
        has = self.sites() is not None
        sel = bool(self.selected_rows())
        self.buttons["export"].setEnabled(has)
        self.buttons["add"].setEnabled(has)
        for k in ("edit", "control", "remove"):
            self.buttons[k].setEnabled(sel)

    def commit(self) -> None:
        pass                                        # sites change only through their dialogs

    def selected_rows(self) -> list[int]:
        db = self.sites()
        n = len(db.sites) if db is not None else 0
        return [r for r in sorted({i.row() for i in self.table.selectedIndexes()}) if r < n]

    def select_rows(self, rows: list[int]) -> None:
        self.table.clearSelection()
        mode = self.table.selectionMode()
        self.table.setSelectionMode(QAbstractItemView.MultiSelection)
        for r in rows:
            self.table.selectRow(r)
        self.table.setSelectionMode(mode)

    def edit_selected(self, run: bool = True) -> Optional[SiteEditDialog]:
        db, rows = self.sites(), self.selected_rows()
        if db is None or not rows:
            return None
        dlg = SiteEditDialog([db.sites[r] for r in rows], self.numbered, self)
        if run and dlg.exec() == QDialog.Accepted:
            self.apply_edit(dlg, rows)
        return dlg

    def apply_edit(self, dlg: SiteEditDialog, rows: list[int]) -> None:
        dlg.apply()
        self._fill()
        self.select_rows(rows)

    def paste(self, text: Optional[str] = None, system: str = "", sysid: Optional[int] = None, name: str = "",
              site: Optional[int] = None, first: int = 1) -> None:
        if text is None:
            if self.numbered:
                dlg = PasteDialog("Channel plan from RadioReference",
                                  "On RadioReference, open the system and copy one site's frequencies (e.g. "
                                  "453.400c 452.4375 453.125 ...: 'c' marks the control channel), or the whole site "
                                  "table (Site, Name, County, Freqs). The frequencies are numbered in the order "
                                  "given. " + NUMBERS_NOTE + " You can also type numbered channels, e.g. "
                                  "1=451.0125, 2=451.0250, or a range, 1-40=451.0125/6.25 (every 6.25 kHz). A site "
                                  "with the same system name and number is replaced.", self, site_fields=True)
            else:
                dlg = PasteDialog("Sites from RadioReference",
                                  "On RadioReference, open the system's page and copy the site table (RFSS, Site, "
                                  "Name, County, Freqs). Frequencies ending in 'c' (or 'a', alternate) are control "
                                  "channels. Sites of the same system name are replaced.", self, system_fields=True)
            if not dlg.exec():
                return
            text, system, sysid = dlg.text.toPlainText(), dlg.system.text().strip(), dlg.sysid_value()
            name, site, first = dlg.site_name.text().strip(), dlg.site_value(), dlg.first.value()
        if not text.strip():
            return
        lst = self.bar.ensure(system or ("Channel plans" if self.numbered else "Sites"))
        if lst is None:
            return
        n, problems = lst.sites.import_any(text, system, sysid, numbered=self.numbered, first=first, name=name,
                                           site=site)
        self._fill()
        what = "channel plan(s)" if self.numbered else "site(s)"
        _report(self, "From RadioReference", f"Imported {n} {what} into '{lst.name}'.", problems)

    def export_csv(self, path: Optional[str] = None) -> Optional[str]:
        lst = self.bar.current()
        if lst is None:
            return None
        return _save_text(self, "Export channel plans" if self.numbered else "Export sites", lst.name,
                          SiteDB.export_csv(lst.sites.sites, numbered=self.numbered), path)

    def add(self) -> None:
        db = self.sites()
        if db is None or len(db.sites) >= MAX_SITES:
            return
        db.sites.append(Site(max((x.site for x in db.sites), default=0) + 1, name="New site"))
        self._fill()
        self.select_rows([len(db.sites) - 1])

    def remove(self) -> None:
        db, rows = self.sites(), set(self.selected_rows())
        if db is None:
            return
        db.sites = [x for i, x in enumerate(db.sites) if i not in rows]
        self._fill()

    def add_control(self, quiet: bool = False) -> int:
        db, rows = self.sites(), self.selected_rows()
        if db is None:
            return 0
        n = 0
        have = self.edit.new_channels
        for r in rows:
            x = db.sites[r]
            for k, f in enumerate(x.control or (x.freqs or [hz for _, hz in x.plan])[:1]):
                name = f"{x.system + ' ' if x.system else ''}{x.name or x.site} CC" + (f" {k + 1}" if k else "")
                if all(abs(f - g) > 1 for _, g in have):
                    have.append((name[:64], float(f)))
                    n += 1
        if not quiet:
            QMessageBox.information(self, "Control channels",
                                    f"{n} control channel(s) will be added as channels (decoded by the "
                                    f"{self.edit.protocol} plugin) when you press OK.")
        return n


class SystemsPage(QWidget):
    """System configurations: which talkgroup list and site list (channel plans) go together."""

    def __init__(self, edit: TrunkEdit, hub: _Hub, talkgroups: bool, sites: str, parent=None):
        super().__init__(parent)
        self.edit, self.hub = edit, hub
        self.use_tg, self.site_kind = talkgroups, sites
        cols = ["On", "System"] + (["Talkgroup list"] if talkgroups else []) + \
            (["Channel plans" if sites == "channel_plans" else "Site list"] if sites else [])
        self.table = QTableWidget(0, len(cols))
        self.table.setHorizontalHeaderLabels(cols)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.table.itemChanged.connect(self._item_changed)
        b = {}
        for key, text, fn in (("new", "New system…", self.new), ("dup", "Duplicate", self.duplicate),
                              ("up", "Move up", lambda: self.move(-1)), ("down", "Move down", lambda: self.move(1)),
                              ("remove", "Remove", self.remove)):
            btn = QPushButton(text)
            btn.clicked.connect(lambda _=False, fn=fn: fn())
            b[key] = btn
        self.buttons = b
        row = QHBoxLayout()
        row.addWidget(b["new"])
        row.addWidget(b["dup"])
        row.addStretch(1)
        row.addWidget(b["up"])
        row.addWidget(b["down"])
        row.addWidget(b["remove"])
        lay = QVBoxLayout(self)
        what = "channel plans" if sites == "channel_plans" else "sites"
        lay.addWidget(_muted(
            f"A system configuration is one {edit.protocol} system: the talkgroup list and the {what} to use "
            f"with it. Make one for each system you listen to, and tick the ones in use. Each control channel "
            f"belongs to the ticked configuration whose {what} have its frequency" +
            (" or system ID" if sites == "sites" else "") + " (or else the first one ticked): its talkgroups' "
            "names, priorities and lock-outs come from that configuration's list, and new talkgroups heard on "
            "it are added there."))
        lay.addLayout(row)
        lay.addWidget(self.table, 1)
        hub.listsChanged.connect(self._fill)
        self.table.itemSelectionChanged.connect(self._sync)
        self._fill()

    def systems(self) -> list:
        return self.edit.library.systems_of(self.edit.plugin)

    def _fill(self) -> None:
        keep = self.current_row()
        t = self.table
        t.blockSignals(True)
        t.clearContents()
        rows = self.systems()
        t.setRowCount(len(rows))
        lib = self.edit.library
        for i, s in enumerate(rows):
            on = _check(s.enabled)
            t.setItem(i, 0, on)
            t.setItem(i, 1, _item(s.name, True))
            col = 2
            if self.use_tg:
                t.setCellWidget(i, col, self._combo(lib.talkgroup_lists_of(self.edit.plugin), s.talkgroups,
                                                    lambda lid, s=s: setattr(s, "talkgroups", lid)))
                col += 1
            if self.site_kind:
                t.setCellWidget(i, col, self._combo(lib.site_lists_of(self.edit.plugin), s.sites,
                                                    lambda lid, s=s: setattr(s, "sites", lid)))
        t.blockSignals(False)
        if 0 <= keep < len(rows):
            t.selectRow(keep)
        self._sync()

    def _combo(self, lists: list, current: str, store: Callable[[str], None]) -> QComboBox:
        c = QComboBox()
        c.addItem("(none)", "")
        for x in lists:
            c.addItem(x.name, x.id)
        c.setCurrentIndex(max(0, c.findData(current)))
        c.currentIndexChanged.connect(lambda _i: store(c.currentData() or ""))
        return c

    def _item_changed(self, it: QTableWidgetItem) -> None:
        rows = self.systems()
        if not 0 <= it.row() < len(rows):
            return
        s = rows[it.row()]
        if it.column() == 0:
            s.enabled = it.checkState() == Qt.Checked
        elif it.column() == 1:
            name = it.text().strip()[:64]
            if name and name != s.name:
                s.name = self.edit.library.unique_name([x for x in rows if x is not s], name, self.edit.plugin)
            self.table.blockSignals(True)
            it.setText(s.name)
            self.table.blockSignals(False)

    def current_row(self) -> int:
        rows = {i.row() for i in self.table.selectedIndexes()} if hasattr(self, "table") else set()
        return min(rows) if rows else -1

    def _sync(self) -> None:
        r, n = self.current_row(), len(self.systems())
        self.buttons["dup"].setEnabled(r >= 0)
        self.buttons["remove"].setEnabled(r >= 0)
        self.buttons["up"].setEnabled(r > 0)
        self.buttons["down"].setEnabled(0 <= r < n - 1)

    def new(self, name: Optional[str] = None):
        lib = self.edit.library
        if name is None:
            name, ok = QInputDialog.getText(self, "New system", "Name of the system (e.g. TACN):")
            name = name.strip()[:64]
            if not ok or not name:
                return None
        if len(lib.systems) >= MAX_LISTS:
            QMessageBox.information(self, "New system", f"At most {MAX_LISTS} system configurations.")
            return None
        # A list no configuration uses yet, or else its own new (empty) one named after it; pick shared ones in the
        # table instead if you like.
        used_tg = {x.talkgroups for x in lib.systems}
        used_sites = {x.sites for x in lib.systems}
        tl = sl = None
        if self.use_tg:
            tl = next((x for x in lib.talkgroup_lists_of(self.edit.plugin) if x.id not in used_tg), None) or \
                (lib.add_talkgroup_list(name, self.edit.plugin) if len(lib.talkgroup_lists) < MAX_LISTS else None)
        if self.site_kind:
            sl = next((x for x in lib.site_lists_of(self.edit.plugin) if x.id not in used_sites), None) or \
                (lib.add_site_list(name, self.edit.plugin) if len(lib.site_lists) < MAX_LISTS else None)
        s = lib.add_system(name, self.edit.plugin, tl.id if tl else "", sl.id if sl else "")
        self.hub.listsChanged.emit()
        self.table.selectRow(len(self.systems()) - 1)
        return s

    def duplicate(self) -> None:
        r, rows = self.current_row(), self.systems()
        if not 0 <= r < len(rows) or len(self.edit.library.systems) >= MAX_LISTS:
            return
        s = rows[r]
        self.edit.library.add_system(f"{s.name} copy", s.plugin, s.talkgroups, s.sites)
        self._fill()
        self.table.selectRow(len(self.systems()) - 1)

    def remove(self) -> None:
        r, rows = self.current_row(), self.systems()
        if 0 <= r < len(rows):
            self.edit.library.systems.remove(rows[r])
            self._fill()

    def move(self, step: int) -> None:
        r, rows = self.current_row(), self.systems()
        if not 0 <= r < len(rows) or not 0 <= r + step < len(rows):
            return
        lib = self.edit.library
        a, b = lib.systems.index(rows[r]), lib.systems.index(rows[r + step])
        lib.systems[a], lib.systems[b] = lib.systems[b], lib.systems[a]
        self._fill()
        self.table.selectRow(r + step)

    def commit(self) -> None:
        pass


class FollowingPage(QWidget):
    """How followed calls are received (TrunkSettings, shared by every trunking plugin)."""

    def __init__(self, edit: TrunkEdit, parent=None):
        super().__init__(parent)
        self.edit = edit
        s = edit.settings
        self.follow = QCheckBox("Follow voice grants (the trunking plugins' own Follow setting must be on too)")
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
        f = QFormLayout()
        f.addRow("", self.follow)
        f.addRow("Squelch of followed calls", self.sq)
        f.addRow("Calls followed at once (per receiver)", self.maxf)
        f.addRow("End a call after", self.hold)
        f.addRow("", self.log_unknown)
        f.addRow("", self.follow_unknown)
        f.addRow("", self.rec_unknown)
        lay = QVBoxLayout(self)
        lay.addLayout(f)
        lay.addWidget(_muted("These settings are shared by every trunking plugin (P25, NXDN, DMR Tier III). A call "
                             "is received on a receiver that covers its frequency, or on an extra receiver set to "
                             "follow trunked voice calls (Radio > Extra receivers)."))
        lay.addStretch(1)

    def commit(self) -> None:
        self.edit.settings = TrunkSettings(
            follow=self.follow.isChecked(), follow_squelch_db=self.sq.value(), max_follows=self.maxf.value(),
            hold_s=self.hold.value(), log_unknown=self.log_unknown.isChecked(),
            follow_unknown=self.follow_unknown.isChecked(), record_unknown=self.rec_unknown.isChecked())


class TrunkTabs:
    """The trunking tabs of one plugin's settings dialog."""

    def __init__(self, edit: TrunkEdit, pages: tuple):
        self.edit = edit
        self.hub = _Hub()
        self.pages: list[tuple[str, QWidget]] = []
        tg = "talkgroups" in pages
        sites = "channel_plans" if "channel_plans" in pages else ("sites" if "sites" in pages else "")
        self.systems = self.talkgroups = self.sites = self.following = None
        if tg or sites:
            self.systems = SystemsPage(edit, self.hub, tg, sites)
            self.pages.append(("Systems", self.systems))
        if tg:
            self.talkgroups = TalkgroupPage(edit, self.hub)
            self.pages.append(("Talkgroups", self.talkgroups))
        if sites:
            self.sites = SitePage(edit, self.hub, sites == "channel_plans")
            self.pages.append(("Channel plans" if sites == "channel_plans" else "Sites", self.sites))
        if "following" in pages:
            self.following = FollowingPage(edit)
            self.pages.append(("Following", self.following))

    def commit(self) -> TrunkEdit:
        for _title, page in self.pages:
            page.commit()
        return self.edit


def apply_trunk_edit(live: TrunkLibrary, edit: TrunkEdit) -> TrunkLibrary:
    """The live library with one plugin's lists and configurations replaced by the edited ones (other plugins'
    stay as they are now), keeping the calls counted while the dialog was open."""
    out = TrunkLibrary([x for x in live.talkgroup_lists if x.plugin != edit.plugin],
                       [x for x in live.site_lists if x.plugin != edit.plugin],
                       [x for x in live.systems if x.plugin != edit.plugin])
    mine = edit.library
    out.talkgroup_lists += [x for x in mine.talkgroup_lists if x.plugin == edit.plugin]
    out.site_lists += [x for x in mine.site_lists if x.plugin == edit.plugin]
    out.systems += [dataclasses.replace(x) for x in mine.systems if x.plugin == edit.plugin]
    out.keep_counts(live)
    return out
