"""The "Download model" window of the transcription plugin's settings: pick a Vosk speech model from
alphacephei.com's list and download it into the plugin's folder.

The list is fetched when the window opens and the model only when Download is pressed, each on a worker
thread (the window polls it, so no Qt object is touched off the GUI thread).
"""

from __future__ import annotations

import html
import threading
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QLocale, Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QHBoxLayout, QHeaderView, QLabel, QMessageBox,
    QProgressBar, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from . import models as M

LARGE = 500 * 1024 ** 2                        # ask before downloading more than this


class Job:
    """A function run on a worker thread: fn(job) -> result. The window reads its fields while polling."""

    def __init__(self, fn: Callable[["Job"], object]):
        self.cancel = threading.Event()
        self.progress = ("", 0, 0)             # (stage, done, total)
        self.result = None
        self.error: Optional[BaseException] = None
        self.done = False
        self._thread = threading.Thread(target=self._run, args=(fn,), name="transcribe-download", daemon=True)
        self._thread.start()

    def _run(self, fn) -> None:
        try:
            self.result = fn(self)
        except BaseException as e:             # reported by the window
            self.error = e
        finally:
            self.done = True

    def report(self, stage: str, done: int, total: int) -> None:
        self.progress = (stage, done, total)

    def wait(self, timeout: float) -> bool:
        self._thread.join(timeout)
        return self.done


def _error_text(e: BaseException) -> str:
    text = str(e) or type(e).__name__
    reason = getattr(e, "reason", None)         # urllib's URLError: the network problem itself
    if reason is not None and not isinstance(e, ValueError):
        text = str(reason)
    return text


class ModelDownloadDialog(QDialog):
    """Choose a model and download it; `chosen` is its folder once the window is accepted."""

    COLUMNS = ("Model", "Language", "Size", "")

    def __init__(self, parent=None, list_url: Optional[str] = None):
        super().__init__(parent)
        self.setWindowTitle("Download a speech model")
        self.chosen: Optional[Path] = None
        self.models: list[M.ModelInfo] = []
        self._list_url = list_url
        self._job: Optional[Job] = None
        self._job_kind = ""
        self.dest = M.download_dir()

        intro = QLabel("Speech models for Vosk, the recogniser that comes with the program, from "
                       f'<a href="{M.MODEL_PAGE}">alphacephei.com</a>. Small models (about 40–80 MB) are quick '
                       "and work on any computer; large ones are more accurate but need several GB of memory "
                       "and a fast computer.")
        intro.setWordWrap(True)
        intro.setOpenExternalLinks(True)
        intro.setTextFormat(Qt.RichText)
        self.language = QComboBox()
        self.language.setMinimumContentsLength(14)
        self.language.currentIndexChanged.connect(self._fill)
        self.show_large = QCheckBox("Show large models")
        self.show_large.toggled.connect(self._fill)
        filters = QHBoxLayout()
        filters.addWidget(QLabel("Language"))
        filters.addWidget(self.language, 1)
        filters.addWidget(self.show_large)

        self.table = QTableWidget(0, len(self.COLUMNS))
        self.table.setHorizontalHeaderLabels(self.COLUMNS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().hide()
        head = self.table.horizontalHeader()
        head.setSectionResizeMode(0, QHeaderView.Stretch)
        for c in range(1, len(self.COLUMNS)):
            head.setSectionResizeMode(c, QHeaderView.ResizeToContents)
        self.table.itemSelectionChanged.connect(self._selection_changed)
        self.table.itemDoubleClicked.connect(lambda _item: self.download())

        self.where = QLabel(f"Saved in: {self.dest}")
        self.where.setWordWrap(True)
        self.where.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.status = QLabel()                     # rich text: anything from outside is escaped
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.RichText)
        self.status.setOpenExternalLinks(True)
        self.progress = QProgressBar()
        self.progress.hide()

        self.retry_button = QPushButton("Try again")
        self.retry_button.clicked.connect(self.fetch_list)
        self.retry_button.hide()
        self.download_button = QPushButton("Download")
        self.download_button.setDefault(True)
        self.download_button.setEnabled(False)
        self.download_button.clicked.connect(self.download)
        self.close_button = QPushButton("Close")
        self.close_button.clicked.connect(self.reject)
        buttons = QHBoxLayout()
        buttons.addWidget(self.retry_button)
        buttons.addStretch(1)
        buttons.addWidget(self.download_button)
        buttons.addWidget(self.close_button)

        lay = QVBoxLayout(self)
        lay.addWidget(intro)
        lay.addLayout(filters)
        lay.addWidget(self.table, 1)
        lay.addWidget(self.where)
        lay.addWidget(self.status)
        lay.addWidget(self.progress)
        lay.addLayout(buttons)
        self.resize(640, 460)

        self._timer = QTimer(self)
        self._timer.setInterval(100)
        self._timer.timeout.connect(self._poll)
        self.fetch_list()

    # ------------------------------------------------------------------ the list
    def fetch_list(self) -> None:
        self.retry_button.hide()
        self.status.setText("Getting the list of models from alphacephei.com…")
        url = self._list_url
        self._start("list", lambda job: M.fetch_model_list(url))

    def _list_ready(self, models: list[M.ModelInfo]) -> None:
        self.models = models
        self.status.setText("")
        langs = sorted({m.language for m in models}, key=str.lower)
        self.language.blockSignals(True)
        self.language.clear()
        self.language.addItem("All languages", "")
        for lang in langs:
            self.language.addItem(lang, lang)
        self.language.setCurrentIndex(max(0, self.language.findData(self._default_language(models))))
        self.language.blockSignals(False)
        self._fill()

    @staticmethod
    def _default_language(models: list[M.ModelInfo]) -> str:
        """The language of the computer's locale (en_US -> en-us, then en), else English."""
        code = QLocale.system().name().lower().replace("_", "-")
        for want in (code, code.split("-")[0], "en-us", "en"):
            for m in models:
                if m.lang.lower() == want:
                    return m.language
        return ""

    def _fill(self) -> None:
        lang = self.language.currentData() or ""
        large = self.show_large.isChecked()
        keep = self.selected()
        rows = [m for m in self.models if (not lang or m.language == lang) and (large or m.small)]
        if not rows and not large:                 # a language with only large models
            rows = [m for m in self.models if not lang or m.language == lang]
        self.table.setRowCount(0)
        for m in rows:
            r = self.table.rowCount()
            self.table.insertRow(r)
            have = M.find_downloaded(m.name) is not None
            note = "Downloaded" if have else ("Small" if m.small else "Large")
            for c, text in enumerate((m.name, m.language, M.size_text(m.size), note)):
                item = QTableWidgetItem(text)
                item.setData(Qt.UserRole, m.name)
                self.table.setItem(r, c, item)
        names = [m.name for m in rows]
        if names:
            self.table.selectRow(names.index(keep.name) if keep is not None and keep.name in names else 0)
        self._selection_changed()

    def selected(self) -> Optional[M.ModelInfo]:
        items = self.table.selectedItems()
        if not items:
            return None
        name = items[0].data(Qt.UserRole)
        return next((m for m in self.models if m.name == name), None)

    def _selection_changed(self) -> None:
        m = self.selected()
        busy = self._job is not None
        self.download_button.setEnabled(m is not None and not busy)
        have = m is not None and M.find_downloaded(m.name) is not None
        self.download_button.setText("Use this model" if have else "Download")

    # ------------------------------------------------------------------ downloading
    def download(self) -> None:
        m = self.selected()
        if m is None or self._job is not None:
            return
        have = M.find_downloaded(m.name)
        if have is not None:
            self.chosen = have
            self.accept()
            return
        if m.size > LARGE and QMessageBox.question(
                self, self.windowTitle(),
                f"{m.name} is {M.size_text(m.size)} to download and needs several GB of memory to run. "
                "Download it?") != QMessageBox.Yes:
            return
        dest = self.dest
        M.clean_leftovers(dest)
        self.status.setText(f"Downloading {html.escape(m.name)}…")
        self._start("download", lambda job: M.download_model(m, dest, progress=job.report, cancel=job.cancel))

    def _start(self, kind: str, fn) -> None:
        self._job_kind = kind
        self._job = Job(fn)
        busy = kind == "download"
        self.table.setEnabled(not busy)
        self.language.setEnabled(not busy)
        self.show_large.setEnabled(not busy)
        self.download_button.setEnabled(False)
        self.close_button.setText("Cancel download" if busy else "Close")
        self.progress.setVisible(busy)
        self.progress.setRange(0, 0)
        self._timer.start()

    def _poll(self) -> None:
        job = self._job
        if job is None:
            return
        stage, done, total = job.progress
        if stage:
            if total > 0:
                self.progress.setRange(0, 1000)
                self.progress.setValue(int(1000 * min(done, total) / total))
            what = "Downloading" if stage == "download" else "Unpacking"
            self.progress.setFormat(f"{what}: {M.size_text(done)} of {M.size_text(total)}" if total
                                    else f"{what}: {M.size_text(done)}")
        if not job.done:
            return
        self._timer.stop()
        self._job, kind = None, self._job_kind
        self.table.setEnabled(True)
        self.language.setEnabled(True)
        self.show_large.setEnabled(True)
        self.close_button.setText("Close")
        self.progress.hide()
        if kind == "list":
            if job.error is not None:
                self.status.setText("Couldn't get the list of models: " + html.escape(_error_text(job.error)) +
                                    ". Check the internet connection and try again, or download a model from "
                                    f'<a href="{M.MODEL_PAGE}">alphacephei.com</a> yourself, unzip it and '
                                    "choose its folder with Browse… in the settings.")
                self.retry_button.show()
            else:
                self._list_ready(job.result)
            self._selection_changed()
            return
        if isinstance(job.error, M.Cancelled):
            self.status.setText("Download cancelled.")
        elif job.error is not None:
            self.status.setText("Couldn't download the model: " + html.escape(_error_text(job.error)))
        else:
            self.chosen = Path(job.result)
            self.status.setText(f"Downloaded {html.escape(self.chosen.name)}.")
            self.accept()
            return
        self._fill()

    def reject(self) -> None:
        job = self._job
        if job is not None and self._job_kind == "download":
            job.cancel.set()                   # stop downloading; the window stays until it has
            self.status.setText("Cancelling…")
            return
        if job is not None:
            job.cancel.set()                   # the list: nothing to clean up, leave it
        self._timer.stop()
        super().reject()


def choose_model(parent, value: str = "") -> Optional[str]:
    """The "Download model…" button of the plugin's settings: the downloaded model's folder, or None."""
    dlg = ModelDownloadDialog(parent)
    if dlg.exec() == QDialog.Accepted and dlg.chosen is not None:
        return str(dlg.chosen)
    return None
