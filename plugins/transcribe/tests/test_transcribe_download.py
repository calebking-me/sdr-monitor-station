"""The Download model window, and the Download model button of the plugin's settings."""

from __future__ import annotations

import os
import time

import pytest

pytest.importorskip("PySide6.QtWidgets", reason="Qt libraries not available")

from PySide6.QtWidgets import QApplication, QDialog, QMessageBox  # noqa: E402

from transcribe import TranscribePlugin  # noqa: E402
from transcribe import download as D  # noqa: E402
from transcribe import models as M  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def english(monkeypatch):
    class Locale:                                   # the computer's language, whatever runs the tests
        @staticmethod
        def system():
            return type("L", (), {"name": staticmethod(lambda: "en_GB")})()
    monkeypatch.setattr(D, "QLocale", Locale)


def wait_for(app, cond, timeout=15.0) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return False


def models_list(server):
    small = server.add_model("vosk-model-small-en-us-0.15", lang="en-us", lang_text="English")
    big = server.add_model("vosk-model-en-us-0.22", lang="en-us", lang_text="English", type="big")
    big["size"] = 1_900_000_000                     # what the list says: asks before downloading
    de = server.add_model("vosk-model-small-de-0.15", lang="de", lang_text="German")
    return server.publish([big, small, de])


def rows(dlg) -> list[tuple[str, str]]:
    return [(dlg.table.item(r, 0).text(), dlg.table.item(r, 3).text()) for r in range(dlg.table.rowCount())]


def test_choosing_and_downloading_a_model(app, server, dirs, monkeypatch):
    plugin_dir, _ = dirs
    dlg = D.ModelDownloadDialog(None, list_url=models_list(server))
    assert wait_for(app, lambda: dlg.models)
    assert dlg.language.currentText() == "English" and dlg.where.text() == f"Saved in: {plugin_dir}"
    assert rows(dlg) == [("vosk-model-small-en-us-0.15", "Small")]       # large ones hidden at first
    dlg.show_large.setChecked(True)
    assert rows(dlg) == [("vosk-model-small-en-us-0.15", "Small"), ("vosk-model-en-us-0.22", "Large")]
    dlg.table.selectRow(1)
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: asked.append(a[2]) or QMessageBox.No)
    dlg.download()
    assert asked and "1.8 GB" in asked[0] and dlg._job is None                # said no: nothing fetched
    dlg.table.selectRow(0)
    dlg.download()
    assert wait_for(app, lambda: dlg.result() == QDialog.Accepted)
    assert dlg.chosen == plugin_dir / "vosk-model-small-en-us-0.15" and M.is_model_dir(dlg.chosen)
    assert "/vosk-model-en-us-0.22.zip" not in server.requests
    # Next time it is marked, and choosing it downloads nothing.
    before = len(server.requests)
    again = D.ModelDownloadDialog(None, list_url=server.url + "/model-list.json")
    assert wait_for(app, lambda: again.models)
    assert rows(again)[0] == ("vosk-model-small-en-us-0.15", "Downloaded")
    assert again.download_button.text() == "Use this model"
    again.download()
    assert again.result() == QDialog.Accepted and again.chosen == dlg.chosen
    assert len(server.requests) == before + 1                                  # only the list


def test_no_list_then_try_again(app, server, dirs):
    dlg = D.ModelDownloadDialog(None, list_url=server.url + "/model-list.json")
    assert wait_for(app, lambda: dlg.retry_button.isVisible() or not dlg.isVisible() and dlg._job is None)
    assert dlg._job is None and "Couldn't get the list of models" in dlg.status.text()
    assert not dlg.download_button.isEnabled()
    models_list(server)
    dlg.retry_button.click()
    assert wait_for(app, lambda: dlg.models)
    assert dlg.download_button.isEnabled() and dlg.status.text() == ""


def test_cancelling_keeps_the_window_and_cleans_up(app, server, dirs):
    plugin_dir, _ = dirs
    from conftest import model_zip
    big = model_zip("vosk-model-small-en-us-0.15", extra=[("vosk-model-small-en-us-0.15/padding",
                                                           os.urandom(600_000))])
    entry = server.add_model("vosk-model-small-en-us-0.15", data=big, lang="en-us", lang_text="English")
    server.slow.add("/vosk-model-small-en-us-0.15.zip")
    dlg = D.ModelDownloadDialog(None, list_url=server.publish([entry]))
    dlg.show()
    assert wait_for(app, lambda: dlg.models)
    dlg.download()
    assert dlg._job is not None and dlg.close_button.text() == "Cancel download"
    assert wait_for(app, lambda: dlg.progress.value() > 0)
    dlg.reject()                                                    # Cancel download
    assert dlg.isVisible() and dlg.status.text() == "Cancelling…"
    assert wait_for(app, lambda: dlg._job is None)
    assert dlg.status.text() == "Download cancelled." and dlg.close_button.text() == "Close"
    assert list(plugin_dir.iterdir()) == []                         # no part-download, no model
    dlg.reject()                                                    # Close
    assert not dlg.isVisible() and dlg.chosen is None


def test_the_settings_button_fills_in_the_downloaded_model(app, monkeypatch, tmp_path):
    from sdrscanner.gui.plugins import FolderField, PluginSettingsDialog
    dlg = PluginSettingsDialog("Transcription settings", TranscribePlugin.settings, {}, None)
    field = dlg.widgets["vosk_model"]
    assert isinstance(field, FolderField) and field.text() == ""
    assert dlg.buttons["vosk_model"].text() == "Download model…"
    got = []
    monkeypatch.setattr(D, "choose_model", lambda parent, value: got.append((parent, value)) or str(tmp_path))
    dlg.buttons["vosk_model"].click()
    assert got == [(dlg, "")] and dlg.values()["vosk_model"] == str(tmp_path)
    monkeypatch.setattr(D, "choose_model", lambda parent, value: None)     # closed without downloading
    dlg.buttons["vosk_model"].click()
    assert dlg.values()["vosk_model"] == str(tmp_path)
