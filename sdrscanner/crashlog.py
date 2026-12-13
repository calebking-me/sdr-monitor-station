"""Start-up diagnostics for windowed builds, which have no console to show errors on.

`install()` makes Python errors and hard crashes leave a report in crash.txt in
the settings folder (and in a message box when Qt is up), and sends anything
printed to log.txt there instead of nowhere.
"""

from __future__ import annotations

import datetime
import faulthandler
import sys
import traceback
from pathlib import Path

_fault_file = None


def folder() -> Path:
    from .config import user_config_dir
    d = user_config_dir()
    d.mkdir(parents=True, exist_ok=True)
    return d


def write_report(text: str) -> Path | None:
    try:
        from . import __version__
        p = folder() / "crash.txt"
        with open(p, "a", encoding="utf-8") as f:
            f.write(f"\n=== SDR Scanner {__version__} on {sys.platform}, Python {sys.version.split()[0]}, "
                    f"frozen={getattr(sys, 'frozen', False)}, {datetime.datetime.now():%Y-%m-%d %H:%M:%S}\n")
            f.write(text)
        return p
    except OSError:
        return None


def show(text: str, path) -> None:
    """A message box if a Qt application exists (never raises)."""
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox
        if QApplication.instance() is None:
            return
        box = QMessageBox(QMessageBox.Critical, "SDR Scanner",
                          "SDR Scanner hit an error and may not work properly.\n\n"
                          + (f"Details were saved to:\n{path}\n\n" if path else "") + text[-1500:])
        box.exec()
    except Exception:
        pass


def _hook(exc_type, exc, tb) -> None:
    text = "".join(traceback.format_exception(exc_type, exc, tb))
    path = write_report(text)
    if sys.__stderr__ is not None:
        sys.__stderr__.write(text)
    if exc_type is not KeyboardInterrupt:
        show(text, path)


def install() -> None:
    """Only for the built app (or no console): a source checkout shows errors in its terminal."""
    global _fault_file
    if not getattr(sys, "frozen", False) and sys.stdout is not None and sys.stderr is not None:
        return
    try:
        d = folder()
    except OSError:
        return
    if sys.stdout is None or sys.stderr is None:          # windowed build: keep what would be printed
        try:
            log = open(d / "log.txt", "w", encoding="utf-8", buffering=1)
            if sys.stdout is None:
                sys.stdout = log
            if sys.stderr is None:
                sys.stderr = log
        except OSError:
            pass
    try:                                                   # hard crashes (Qt, native libraries)
        _fault_file = open(d / "crash-native.txt", "w", encoding="utf-8")
        faulthandler.enable(_fault_file)
    except (OSError, RuntimeError, ValueError):
        pass
    sys.excepthook = _hook
