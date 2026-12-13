"""Schedule dialog (#17): time-of-day rules."""

from __future__ import annotations

from PySide6.QtCore import QTime
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QPushButton, QTableWidget, QTimeEdit,
    QVBoxLayout, QWidget,
)

from ..schedule import ACTIONS, DAY_NAMES, MAX_RULES, Rule

ACTION_LABELS = {"receive": "Receive", "list": "Monitor list", "scan": "Scan"}


class ScheduleDialog(QDialog):
    def __init__(self, rules: list[Rule], list_names: list[str], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Schedule")
        self.list_names = list_names
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["On", "Action", "List", "From", "To", "Days"])
        self.table.horizontalHeader().setStretchLastSection(True)
        self._rows: list[tuple] = []
        for r in rules:
            self._add_row(r)
        add = QPushButton("Add rule")
        add.clicked.connect(lambda: self._add_row(Rule()))
        remove = QPushButton("Remove")
        remove.clicked.connect(self._remove)
        note = QLabel("Rules act when their time window starts and ends; in between you can change "
                      "things by hand. When a rule ends, what it changed goes back to how it was. A window "
                      "ending before it starts (e.g. 22:00-06:00) runs over midnight.")
        note.setWordWrap(True)
        row = QHBoxLayout()
        row.addWidget(add)
        row.addWidget(remove)
        row.addStretch(1)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(self.table)
        lay.addLayout(row)
        lay.addWidget(note)
        lay.addWidget(buttons)
        self.resize(760, 360)

    def _add_row(self, rule: Rule) -> None:
        if self.table.rowCount() >= MAX_RULES:
            return
        r = self.table.rowCount()
        self.table.insertRow(r)
        on = QCheckBox()
        on.setChecked(rule.enabled)
        action = QComboBox()
        for a in ACTIONS:
            action.addItem(ACTION_LABELS[a], a)
        action.setCurrentIndex(max(0, action.findData(rule.action)))
        lst = QComboBox()
        lst.addItem("(all channels)", "")
        for name in self.list_names:
            lst.addItem(name, name)
        i = lst.findData(rule.value)
        lst.setCurrentIndex(max(0, i))
        start, end = QTimeEdit(), QTimeEdit()
        start.setDisplayFormat("HH:mm")
        end.setDisplayFormat("HH:mm")
        start.setTime(QTime.fromString(rule.start, "HH:mm"))
        end.setTime(QTime.fromString(rule.end, "HH:mm"))
        days = QWidget()
        drow = QHBoxLayout(days)
        drow.setContentsMargins(2, 0, 2, 0)
        boxes = []
        for d, name in enumerate(DAY_NAMES):
            cb = QCheckBox(name)
            cb.setChecked(d in rule.days)
            drow.addWidget(cb)
            boxes.append(cb)
        lst.setEnabled(rule.action == "list")
        action.currentIndexChanged.connect(lambda _i, a=action, w=lst: w.setEnabled(a.currentData() == "list"))
        for col, w in enumerate((on, action, lst, start, end, days)):
            self.table.setCellWidget(r, col, w)
        self._rows.append((on, action, lst, start, end, boxes))
        self.table.resizeColumnsToContents()

    def _remove(self) -> None:
        r = self.table.currentRow()
        if 0 <= r < len(self._rows):
            self.table.removeRow(r)
            del self._rows[r]

    def rules(self) -> list[Rule]:
        out = []
        for on, action, lst, start, end, boxes in self._rows:
            out.append(Rule(action=action.currentData(), start=start.time().toString("HH:mm"),
                            end=end.time().toString("HH:mm"), days=[d for d, b in enumerate(boxes) if b.isChecked()],
                            value=lst.currentData() or "", enabled=on.isChecked()))
        return out
