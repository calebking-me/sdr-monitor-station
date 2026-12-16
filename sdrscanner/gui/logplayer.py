"""The Activity log's player: plays the log's recordings inside the program, one after another."""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QCheckBox, QComboBox, QHBoxLayout, QLabel, QPushButton, QTableWidget, QWidget

from ..playback import RecordingPlayer

PATH_ROLE = Qt.UserRole                  # column 0 of a log row: the recording's path ("" if none)
CHANNEL_ROLE = Qt.UserRole + 1           # column 0 of a log row: the channel's id
OLDEST_FIRST, NEWEST_FIRST = "oldest", "newest"


def _clock(seconds: float) -> str:
    s = max(0, int(seconds))
    return f"{s // 60}:{s % 60:02d}"


class LogPlayer(QWidget):
    """Play, pause, stop, previous / next and 'one after another' for the recordings in the Activity log.

    The log lists the newest transmission first; "Oldest first" plays towards the top of the list (and keeps
    up with new transmissions as they arrive), "Newest first" towards the bottom.
    """

    def __init__(self, table: QTableWidget, player=None, live_gain: Optional[Callable[[], object]] = None,
                 device_of: Optional[Callable[[str], str]] = None, volume: Optional[Callable[[], float]] = None,
                 parent=None):
        super().__init__(parent)
        self.table = table
        self.player = player if player is not None else RecordingPlayer()
        self._live_gain = live_gain or (lambda: None)
        self._device_of = device_of or (lambda cid: "")
        self._volume = volume or (lambda: 1.0)
        self._item = None                 # column-0 item of the row playing
        self._length = 0.0
        self._ducked = False
        self._timer = QTimer(self)
        self._timer.setInterval(100)
        self._timer.timeout.connect(self._tick)

        self.play_b = QPushButton("▶ Play")
        self.play_b.setToolTip("Play the selected recording (double-click a row to play it)")
        self.play_b.clicked.connect(lambda: self.play())
        self.pause_b = QPushButton("⏸ Pause")
        self.pause_b.setCheckable(True)
        self.pause_b.toggled.connect(self.set_paused)
        self.stop_b = QPushButton("⏹ Stop")
        self.stop_b.clicked.connect(lambda: self.stop())
        self.prev_b = QPushButton("⏮")
        self.prev_b.setToolTip("Previous recording")
        self.prev_b.clicked.connect(lambda: self.skip(-1))
        self.next_b = QPushButton("⏭")
        self.next_b.setToolTip("Next recording")
        self.next_b.clicked.connect(lambda: self.skip(1))
        for b in (self.prev_b, self.next_b):
            b.setMaximumWidth(40)
        self.auto = QCheckBox("One after another")
        self.auto.setChecked(True)
        self.auto.setToolTip("When a recording ends, play the next one in the log")
        self.order = QComboBox()
        self.order.addItem("Oldest first", OLDEST_FIRST)
        self.order.addItem("Newest first", NEWEST_FIRST)
        self.order.setToolTip("Which way 'next' goes through the log")
        self.mute_live = QCheckBox("Mute live audio")
        self.mute_live.setChecked(True)
        self.mute_live.setToolTip("Silence the receivers at the speakers while a recording plays "
                                  "(recordings and streams of live audio carry on)")
        self.mute_live.toggled.connect(lambda _on: self._apply_duck())
        self.status = QLabel("")
        self.status.setTextFormat(Qt.PlainText)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        for w in (self.play_b, self.pause_b, self.stop_b, self.prev_b, self.next_b, self.auto, self.order,
                  self.mute_live):
            lay.addWidget(w)
        lay.addWidget(self.status, 1)
        self._update_buttons()

    # ---------------------------------------------------------------- finding rows
    def _step(self) -> int:
        """Row step towards 'next': the log has the newest row at the top."""
        return -1 if self.order.currentData() == OLDEST_FIRST else 1

    @staticmethod
    def _playable(item) -> bool:
        path = item.data(PATH_ROLE) if item is not None else ""
        return bool(path) and Path(path).is_file()

    def _find(self, row: int, step: int):
        """The first row from `row` (inclusive) going `step` that has a recording on disk, or None."""
        while 0 <= row < self.table.rowCount():
            item = self.table.item(row, 0)
            if self._playable(item):
                return item
            row += step
        return None

    def _row_of(self, item) -> int:
        try:
            return self.table.row(item) if item is not None else -1
        except RuntimeError:              # the row was removed (log cleared or trimmed)
            return -1

    # ---------------------------------------------------------------- control
    @property
    def playing(self) -> bool:
        return self._item is not None

    def play(self, row: Optional[int] = None) -> bool:
        """Play the recording of `row` (default: the selected row; with none selected, the first one in
        playing order), or the nearest one after it that has a recording. Returns False if there is none."""
        if row is None:
            rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
            if rows:
                row = rows[0].row()
            else:
                row = self.table.rowCount() - 1 if self._step() < 0 else 0
        item = self._find(row, self._step())
        if item is None:
            self.stop()
            self.status.setText("No recording to play" if self.table.rowCount() else "The log is empty")
            return False
        return self._start(item)

    def _start(self, item, tries: int = 20) -> bool:
        path = item.data(PATH_ROLE)
        try:
            self.player.volume = max(0.0, float(self._volume()))
            self._length = float(self.player.play(path, self._device_of(item.data(CHANNEL_ROLE) or "")))
        except (OSError, ValueError, RuntimeError) as e:
            self.status.setText(f"Cannot play {Path(path).name}: {e}")
            nxt = self._find(self._row_of(item) + self._step(), self._step()) if self.auto.isChecked() else None
            if nxt is not None and tries > 0:
                return self._start(nxt, tries - 1)
            self._finish()
            return False
        self._item = item
        self.pause_b.blockSignals(True)
        self.pause_b.setChecked(False)
        self.pause_b.blockSignals(False)
        row = self._row_of(item)
        self.table.selectRow(row)
        self.table.scrollToItem(item)
        self._apply_duck()
        self._timer.start()
        self._update_buttons()
        self._tick()
        return True

    def skip(self, direction: int) -> bool:
        """Next (+1) or previous (-1) recording in playing order."""
        if self._item is None:
            return self.play()
        step = self._step() * (1 if direction > 0 else -1)
        nxt = self._find(self._row_of(self._item) + step, step)
        if nxt is None:
            self.status.setText("No more recordings that way")
            return False
        return self._start(nxt)

    def set_paused(self, on: bool) -> None:
        if self._item is None:
            self.pause_b.blockSignals(True)
            self.pause_b.setChecked(False)
            self.pause_b.blockSignals(False)
            return
        self.player.set_paused(on)
        self._apply_duck()
        self._tick()

    def stop(self, text: str = "") -> None:
        self.player.stop()
        self._finish(text)

    def _finish(self, text: str = "") -> None:
        self._timer.stop()
        self._item = None
        self.pause_b.blockSignals(True)
        self.pause_b.setChecked(False)
        self.pause_b.blockSignals(False)
        self._apply_duck()
        if text or not self.status.text().startswith("Cannot play"):
            self.status.setText(text)
        self._update_buttons()

    def close_player(self) -> None:
        self.stop()
        close = getattr(self.player, "close", None)
        if callable(close):
            close()

    # ---------------------------------------------------------------- state
    def _apply_duck(self) -> None:
        """Live audio is silent while a recording plays (not paused) and 'Mute live audio' is on."""
        want = self._item is not None and self.mute_live.isChecked() and not self.pause_b.isChecked()
        g = self._live_gain()
        if g is not None and (want or self._ducked):
            g.gain = 0.0 if want else 1.0
        self._ducked = want

    def _update_buttons(self) -> None:
        on = self._item is not None
        self.pause_b.setEnabled(on)
        self.stop_b.setEnabled(on)

    def _tick(self) -> None:
        item = self._item
        if item is None:
            return
        row = self._row_of(item)
        if row < 0:
            self.stop("Stopped: the recording left the log")
            return
        if self.player.done() and not self.pause_b.isChecked():
            if self.auto.isChecked():
                step = self._step()
                nxt = self._find(row + step, step)
                if nxt is not None:
                    self._start(nxt)
                    return
                self.stop("Played to the end of the log")
            else:
                self.stop()
            return
        self.player.volume = max(0.0, float(self._volume()))
        name = self.table.item(row, 1).text() if self.table.item(row, 1) is not None else ""
        state = "Paused" if self.pause_b.isChecked() else "Playing"
        self.status.setText(f"{state}: {name} ({item.text()})  {_clock(self.player.position())} / "
                            f"{_clock(self._length)}")
