"""Translation scaffolding (#48).

Texts in the program are plain English strings today. Qt translations (.qm)
placed in sdrscanner/i18n/ are installed at start-up for the chosen language
(View > Language) or the system's. To add a language: extract strings with
pyside6-lupdate into sdrscanner_<lang>.ts, translate it in Qt Linguist, compile
with pyside6-lrelease and put the .qm file in that folder. Qt's own dialogs
(file pickers, standard buttons) are translated from Qt's bundled catalogues.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QLibraryInfo, QLocale, QTranslator

FOLDER = Path(__file__).resolve().parent.parent / "i18n"
_installed: list = []


def available() -> list[str]:
    """Languages with a translation file, e.g. ['de', 'nl']."""
    try:
        return sorted(p.stem.split("_", 1)[1] for p in FOLDER.glob("sdrscanner_*.qm"))
    except OSError:
        return []


def install(app, language: str = "") -> str:
    """Install translators for `language` ("" = the system's). Returns the language used ("" if none)."""
    for t in _installed:
        app.removeTranslator(t)
    _installed.clear()
    locale = QLocale(language) if language else QLocale.system()
    used = ""
    qt = QTranslator(app)
    if qt.load(locale, "qtbase", "_", QLibraryInfo.path(QLibraryInfo.TranslationsPath)):
        app.installTranslator(qt)
        _installed.append(qt)
    own = QTranslator(app)
    if own.load(locale, "sdrscanner", "_", str(FOLDER)):
        app.installTranslator(own)
        _installed.append(own)
        used = locale.name()
    return used
