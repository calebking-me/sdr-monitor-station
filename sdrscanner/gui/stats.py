"""Statistics dashboard (#41): busiest hours heat map, per-channel and per-talkgroup tables.

Reads the activity database (datalog.py); refreshes while the tab is visible.
"""

from __future__ import annotations

import time
from datetime import datetime
from typing import Callable, Optional

import numpy as np
import pyqtgraph as pg
from PySide6.QtWidgets import (
    QComboBox, QHBoxLayout, QHeaderView, QLabel, QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)
from PySide6.QtCore import Qt


def _item(v, align_right: bool = False) -> QTableWidgetItem:
    it = QTableWidgetItem(str(v))
    it.setFlags(it.flags() & ~Qt.ItemIsEditable)
    if align_right:
        it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
    return it


class _NumItem(QTableWidgetItem):
    def __init__(self, value: float, text: str):
        super().__init__(text)
        self.value = value
        self.setFlags(self.flags() & ~Qt.ItemIsEditable)
        self.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)

    def __lt__(self, other):
        return self.value < getattr(other, "value", 0)


def fmt_duration(s: float) -> str:
    s = int(s or 0)
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


class StatsPanel(QWidget):
    def __init__(self, datalog: Callable[[], Optional[object]], parent=None):
        super().__init__(parent)
        self.datalog = datalog
        self.days = QComboBox()
        for d, label in ((1, "Today"), (7, "Last 7 days"), (30, "Last 30 days")):
            self.days.addItem(label, d)
        self.days.setCurrentIndex(1)
        self.measure = QComboBox()
        self.measure.addItem("Transmissions", False)
        self.measure.addItem("Airtime", True)
        for c in (self.days, self.measure):
            c.currentIndexChanged.connect(self.refresh)
        self.note = QLabel()
        top = QHBoxLayout()
        top.addWidget(QLabel("Period"))
        top.addWidget(self.days)
        top.addWidget(QLabel("Show"))
        top.addWidget(self.measure)
        top.addStretch(1)
        top.addWidget(self.note)
        self.heat = pg.PlotWidget()
        self.heat.setMinimumHeight(160)
        self.heat.setLabel("bottom", "Hour of day")
        self.img = pg.ImageItem()
        self.img.setColorMap(pg.colormap.get("viridis"))
        self.heat.addItem(self.img)
        self.heat.setMouseEnabled(False, False)
        self.heat.hideButtons()
        self.chan = QTableWidget(0, 5)
        self.chan.setHorizontalHeaderLabels(["Channel", "Transmissions", "Airtime", "Last heard", "Peak dB"])
        self.tg = QTableWidget(0, 4)
        self.tg.setHorizontalHeaderLabels(["Decoder", "Talkgroup / address", "Messages", "Last"])
        for t in (self.chan, self.tg):
            t.setSortingEnabled(True)
            t.verticalHeader().setVisible(False)
            t.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
            t.horizontalHeader().setStretchLastSection(True)
        split = QSplitter(Qt.Vertical)
        split.addWidget(self.heat)
        tables = QSplitter(Qt.Horizontal)
        tables.addWidget(self.chan)
        tables.addWidget(self.tg)
        split.addWidget(tables)
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(split, 1)
        self._last = 0.0

    def refresh(self, *_args, force: bool = True) -> None:
        if not force and time.time() - self._last < 10:
            return
        self._last = time.time()
        db = self.datalog()
        if db is None:
            self.note.setText("The activity database is off (Preferences → Web & data).")
            return
        days = self.days.currentData()
        airtime = self.measure.currentData()
        grid, labels = db.heatmap(days, airtime=airtime)
        self.img.setImage(np.ascontiguousarray(grid.T[:, ::-1]) if grid.size else np.zeros((24, 1)), autoLevels=True)
        self.img.setRect(0, 0, 24, days)
        ax = self.heat.getAxis("left")
        ax.setTicks([[(days - i - 0.5, labels[i]) for i in range(days)][:: max(1, days // 10)]])
        self.heat.setRange(xRange=(0, 24), yRange=(0, days), padding=0)
        total = grid.sum()
        self.note.setText(f"{fmt_duration(total) + ' airtime' if airtime else f'{int(total)} transmissions'}")
        since = time.time() - days * 86400
        rows = db.per_channel(since)
        self.chan.setSortingEnabled(False)
        self.chan.setRowCount(len(rows))
        for i, r in enumerate(rows):
            self.chan.setItem(i, 0, _item(r["name"] or r["channel_id"]))
            self.chan.setItem(i, 1, _NumItem(r["count"], str(r["count"])))
            self.chan.setItem(i, 2, _NumItem(r["airtime"], fmt_duration(r["airtime"])))
            last = r["last"] or 0
            self.chan.setItem(i, 3, _NumItem(last, datetime.fromtimestamp(last).strftime("%m-%d %H:%M")
                                             if last else ""))
            pk = r["peak_db"]
            self.chan.setItem(i, 4, _NumItem(pk if pk is not None else -999, f"{pk:.0f}" if pk is not None else ""))
        self.chan.setSortingEnabled(True)
        tgs = db.per_talkgroup(since)
        self.tg.setSortingEnabled(False)
        self.tg.setRowCount(len(tgs))
        for i, r in enumerate(tgs):
            self.tg.setItem(i, 0, _item(r["plugin"]))
            self.tg.setItem(i, 1, _item(r["talkgroup"]))
            self.tg.setItem(i, 2, _NumItem(r["count"], str(r["count"])))
            last = r["last"] or 0
            self.tg.setItem(i, 3, _NumItem(last, datetime.fromtimestamp(last).strftime("%m-%d %H:%M")
                                           if last else ""))
        self.tg.setSortingEnabled(True)
