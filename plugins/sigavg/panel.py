"""Big readout for the Signal average plugin (GUI thread only)."""

from __future__ import annotations

from collections import deque

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPalette, QPen
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

HISTORY = 300


class _Readout(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.rec: dict = {}
        self.history: deque = deque(maxlen=HISTORY)
        self.setMinimumHeight(220)
        self.setAccessibleName("Signal average readout")

    def set_record(self, r: dict) -> None:
        self.rec = r
        self.history.append(float(r.get("avg", -150)))
        self.setAccessibleDescription(f"Average {r.get('avg')} dBFS, peak {r.get('peak')}, "
                                      f"minimum {r.get('min')}, best {r.get('best')}")
        self.update()

    def paintEvent(self, ev) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        pal = self.palette()
        fg = pal.color(QPalette.WindowText)
        r = self.rec
        w, h = self.width(), self.height()
        if not r:
            p.setPen(fg)
            p.drawText(self.rect(), Qt.AlignCenter, "Attach 'Signal average' to a channel\n(right-click it > Decoders)")
            return
        big = QFont(self.font())
        big.setPointSizeF(max(24.0, h / 5))
        big.setBold(True)
        p.setFont(big)
        p.setPen(fg if r.get("_full") else QColor(150, 150, 150))
        p.drawText(QRectF(0, 0, w, h * 0.42), Qt.AlignCenter, f"{r['avg']:.1f} dBFS")
        small = QFont(self.font())
        small.setPointSizeF(max(10.0, h / 22))
        p.setFont(small)
        p.setPen(fg)
        line = (f"{r['channel']}   peak {r['peak']:.1f}   min {r['min']:.1f}   spread {r['spread']:.1f} dB   "
                f"over {r['period']:.0f} s")
        p.drawText(QRectF(0, h * 0.42, w, h * 0.1), Qt.AlignCenter, line)
        extra = []
        if r.get("delta") != "":
            d = float(r["delta"])
            extra.append(("▲" if d > 0.2 else "▼" if d < -0.2 else "＝") + f" {d:+.1f} dB")
        if r.get("best") != "":
            extra.append(f"best {float(r['best']):.1f} dBFS")
        p.drawText(QRectF(0, h * 0.52, w, h * 0.1), Qt.AlignCenter, "    ".join(extra))
        # Bar: the short-term level between the tone's low and high levels.
        lo, hi = float(r.get("_lo", -100)), float(r.get("_hi", -40))
        frac = min(1.0, max(0.0, (float(r.get("_now", lo)) - lo) / max(1.0, hi - lo)))
        bar = QRectF(16, h * 0.64, w - 32, h * 0.07)
        p.setPen(QPen(fg, 1))
        p.drawRect(bar)
        p.fillRect(QRectF(bar.x(), bar.y(), bar.width() * frac, bar.height()), QColor(0x3F, 0xB9, 0x50))
        # History of the average.
        hist = list(self.history)
        if len(hist) > 1:
            top, bottom = h * 0.75, h - 8
            vmin, vmax = min(hist), max(hist)
            span = max(3.0, vmax - vmin)
            pts = []
            for i, v in enumerate(hist):
                x = 16 + (w - 32) * i / (HISTORY - 1)
                y = bottom - (v - vmin) / span * (bottom - top)
                pts.append((x, y))
            p.setPen(QPen(QColor(0x3F, 0xA7, 0xFF), 2))
            for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
                p.drawLine(int(x0), int(y0), int(x1), int(y1))


class AveragePanel(QWidget):
    def __init__(self, plugin, parent=None):
        super().__init__(parent)
        self.plugin = plugin
        self.channel = QComboBox()
        self.channel.setAccessibleName("Channel")
        self.readout = _Readout()
        reset = QPushButton("Reset best && history")
        reset.clicked.connect(self._reset)
        top = QHBoxLayout()
        top.addWidget(QLabel("Channel"))
        top.addWidget(self.channel, 1)
        top.addWidget(reset)
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(self.readout, 1)
        self._last: dict[str, dict] = {}

    def add_records(self, records) -> None:
        for r in records:
            cid = r.get("_key")
            if not cid:
                continue
            if cid not in self._last:
                self.channel.addItem(str(r.get("channel", cid)), cid)
            self._last[cid] = r
        cur = self.channel.currentData()
        if cur in self._last:
            self.readout.set_record(self._last[cur])

    def _reset(self) -> None:
        self.plugin.reset()
        self.readout.history.clear()
        self.readout.update()
