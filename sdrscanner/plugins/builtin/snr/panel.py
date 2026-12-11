"""The live gauge widget for the Signal / SNR plugin (GUI thread only)."""

from __future__ import annotations

import time

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPalette, QPen
from PySide6.QtWidgets import QScrollArea, QWidget

ROW_H = 46
TOP = 8
BAR_H = 14
PEAK_HOLD_S = 2.0            # how long a peak marker is held before it starts sliding back
PEAK_FALL = 18.0            # dB per second the held peak slides back
STALE_S = 6.0               # a channel's gauge is removed this long after its last update


def _bar_color(snr: float, active: bool) -> QColor:
    if not active:
        return QColor(140, 140, 140)
    if snr < 10:
        return QColor(0xE5, 0x53, 0x4B)
    if snr < 20:
        return QColor(0xD9, 0xA4, 0x41)
    return QColor(0x3F, 0xB9, 0x50)


class _Canvas(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows: dict[str, dict] = {}
        self._order: list[str] = []
        self.setMinimumWidth(240)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._decay)
        self._timer.start(100)

    # -- data in -------------------------------------------------------------
    def add_records(self, records) -> None:
        now = time.monotonic()
        for r in records:
            cid = r.get("_key")
            if not cid or r.get("_gone"):
                continue
            row = self._rows.get(cid)
            if row is None:
                row = self._rows[cid] = {"peak": 0.0, "peak_t": now}
                self._order.append(cid)
            snr = float(r.get("snr", 0.0))
            row.update(name=str(r.get("channel", "")), rssi=float(r.get("rssi", -120.0)),
                       noise=float(r.get("noise", -120.0)), snr=snr, active=bool(r.get("active")),
                       scale=max(10.0, float(r.get("_scale", 40))), peak_on=bool(r.get("_peak", True)),
                       t=now)
            if snr >= row["peak"]:
                row["peak"], row["peak_t"] = snr, now
        self._relayout()
        self.update()

    def _decay(self) -> None:
        now = time.monotonic()
        changed = False
        stale = [cid for cid, row in self._rows.items() if now - row.get("t", now) > STALE_S]
        for cid in stale:
            self._rows.pop(cid, None)
            self._order = [c for c in self._order if c != cid]
            changed = True
        if stale:
            self._relayout()
        for row in self._rows.values():
            if row.get("peak_on") and row["peak"] > row.get("snr", 0.0):
                dt = now - row["peak_t"]
                if dt > PEAK_HOLD_S:
                    new = max(row.get("snr", 0.0), row["peak"] - PEAK_FALL * (dt - PEAK_HOLD_S) * 0.1)
                    if new != row["peak"]:
                        row["peak"] = new
                        changed = True
        if changed:
            self.update()

    def _relayout(self) -> None:
        self.setMinimumHeight(TOP * 2 + max(1, len(self._order)) * ROW_H)

    # -- painting ------------------------------------------------------------
    def paintEvent(self, _ev) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        fg = self.palette().color(QPalette.WindowText)
        muted = QColor(fg)
        muted.setAlpha(120)
        track = QColor(fg)
        track.setAlpha(28)
        w = self.width()
        name_w = 120
        right_w = 118
        bar_x = name_w + 8
        bar_w = max(40, w - bar_x - right_w - 8)
        big = QFont(self.font())
        big.setPointSizeF(big.pointSizeF() + 1)
        big.setBold(True)
        small = QFont(self.font())
        small.setPointSizeF(max(7.0, small.pointSizeF() - 1))
        fm_small = QFontMetrics(small)

        if not self._order:
            p.setFont(self.font())
            p.setPen(QPen(muted))
            p.drawText(QRectF(0, 0, w, 60), Qt.AlignCenter,
                       "No channels are being decoded.\nAttach the Signal / SNR decoder to a channel.")
            p.end()
            return

        y = TOP
        for cid in self._order:
            row = self._rows.get(cid)
            if row is None:
                continue
            scale = row["scale"]
            snr = row["snr"]
            active = row["active"]
            color = _bar_color(snr, active)
            # Channel name (elided).
            p.setFont(self.font())
            p.setPen(QPen(fg))
            name = QFontMetrics(self.font()).elidedText(row["name"], Qt.ElideRight, name_w)
            p.drawText(QRectF(0, y, name_w, ROW_H), Qt.AlignLeft | Qt.AlignVCenter, name)
            # Track + fill.
            bar_y = y + (ROW_H - BAR_H) / 2
            p.setPen(Qt.NoPen)
            p.setBrush(track)
            p.drawRoundedRect(QRectF(bar_x, bar_y, bar_w, BAR_H), 3, 3)
            frac = max(0.0, min(1.0, snr / scale))
            p.setBrush(color)
            if frac > 0:
                p.drawRoundedRect(QRectF(bar_x, bar_y, bar_w * frac, BAR_H), 3, 3)
            # Peak marker.
            if row.get("peak_on") and row["peak"] > snr:
                pf = max(0.0, min(1.0, row["peak"] / scale))
                px = bar_x + bar_w * pf
                p.setPen(QPen(fg, 1.5))
                p.drawLine(int(px), int(bar_y) - 1, int(px), int(bar_y + BAR_H) + 1)
            # Numbers on the right.
            p.setFont(big)
            p.setPen(QPen(fg if active else muted))
            p.drawText(QRectF(w - right_w, y, right_w - 6, ROW_H / 2 + 2),
                       Qt.AlignRight | Qt.AlignBottom, f"{snr:.0f} dB")
            p.setFont(small)
            p.setPen(QPen(muted))
            p.drawText(QRectF(w - right_w, y + ROW_H / 2, right_w - 6, ROW_H / 2),
                       Qt.AlignRight | Qt.AlignTop, f"{row['rssi']:.0f} dBFS")
            # Tick labels under the bar (0 and full scale).
            p.setPen(QPen(muted))
            p.drawText(QRectF(bar_x, bar_y + BAR_H, 30, fm_small.height() + 2), Qt.AlignLeft, "0")
            p.drawText(QRectF(bar_x + bar_w - 40, bar_y + BAR_H, 40, fm_small.height() + 2),
                       Qt.AlignRight, f"{scale:.0f}")
            y += ROW_H
        p.end()


class GaugePanel(QScrollArea):
    """Scrolling container so many channels stay usable; delegates to the canvas."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._canvas = _Canvas(self)
        self.setWidget(self._canvas)
        self.setWidgetResizable(True)
        self.setFrameShape(QScrollArea.NoFrame)

    def add_records(self, records) -> None:
        self._canvas.add_records(records)
