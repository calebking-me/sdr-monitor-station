"""Speech models: Vosk's list, downloading and unpacking one (from a server on this computer), and finding
the model to use."""

from __future__ import annotations

import io
import json
import threading
import zipfile
from pathlib import Path

import pytest

from sdrscanner.plugins.testing import FakeHost, feed
from transcribe import TranscribePlugin
from transcribe import models as M
from transcribe.plugin import vosk_status


def leftovers(d: Path) -> list[str]:
    return sorted(p.name for p in d.iterdir() if p.name.endswith((M.PART, M.UNPACKING))) if d.is_dir() else []


def test_the_model_list_keeps_speech_models_small_ones_first():
    good = "0123456789abcdef0123456789abcdef"
    data = [
        {"name": "vosk-model-en-us-0.22", "lang": "en-us", "lang_text": "English", "type": "big",
         "obsolete": "false", "size": 1_900_000_000, "md5": good,
         "url": "https://alphacephei.com/vosk/models/vosk-model-en-us-0.22.zip"},
        {"name": "vosk-model-small-en-us-0.15", "lang": "en-us", "lang_text": "English", "type": "small",
         "obsolete": "false", "size": "41205931", "md5": "NOT-A-SUM"},
        {"name": "vosk-model-small-en-us-0.4", "lang": "en-us", "type": "small", "obsolete": "true"},
        {"name": "vosk-model-spk-0.4", "lang": "en", "type": "spk", "obsolete": "false"},
        {"name": "vosk-recasepunc-en-0.22", "lang": "en", "type": "punctuation", "obsolete": "false"},
        {"name": "vosk-model-tts-ru-0.6-multi", "lang": "ru", "type": "tts", "obsolete": "false"},
        {"name": "vosk-model-small-de-0.15", "lang": "de", "lang_text": "German", "type": "small",
         "obsolete": "false", "url": "http://example.com/plain-http.zip"},
        {"name": "../vosk-model-evil", "obsolete": "false"},
        {"name": "vosk-model-small-fr-0.22", "lang": "fr", "lang_text": "French", "type": "small",
         "obsolete": False, "size": -5},
        "junk", None, 42,
    ]
    got = M.parse_model_list(data)
    assert [m.name for m in got] == ["vosk-model-small-en-us-0.15", "vosk-model-en-us-0.22",
                                     "vosk-model-small-fr-0.22"]
    small, big, fr = got
    assert small.small and not big.small and small.size == 41_205_931 and small.md5 == ""
    assert small.url == M.MODEL_BASE + "vosk-model-small-en-us-0.15.zip"       # built from the name
    assert big.md5 == good and M.size_text(big.size) == "1.8 GB" and M.size_text(small.size) == "39 MB"
    assert fr.size == 0 and M.size_text(0) == "?"
    with pytest.raises(ValueError):
        M.parse_model_list({"not": "a list"})


def test_fetching_the_list_and_downloading_a_model(server, dirs):
    plugin_dir, _ = dirs
    url = server.publish([server.add_model()])
    (info,) = M.fetch_model_list(url)
    assert info.name == "vosk-model-small-xx-0.1" and info.language == "Testish"
    seen = []
    folder = M.download_model(info, plugin_dir, progress=lambda *a: seen.append(a))
    assert folder == plugin_dir / info.name and M.is_model_dir(folder)
    assert (folder / "graph" / "words.txt").read_text() == "hello 1\nworld 2\n"
    assert {s for s, _, _ in seen} == {"download", "unpack"} and seen[-1][1] == seen[-1][2]
    assert leftovers(plugin_dir) == []
    # Already there: nothing is downloaded again.
    before = len(server.requests)
    assert M.download_model(info, plugin_dir) == folder and len(server.requests) == before
    assert M.resolve_model("") == folder and M.find_downloaded(info.name) == folder


@pytest.mark.parametrize("problem", ["md5", "short", "missing", "not a model", "not a zip"])
def test_a_bad_download_leaves_nothing_behind(server, dirs, problem):
    plugin_dir, _ = dirs
    name = "vosk-model-small-xx-0.1"
    if problem == "md5":
        entry = server.add_model(md5="0" * 32)
    elif problem == "not a model":
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("something/else.txt", "hello")
        entry = server.add_model(data=buf.getvalue())
    elif problem == "not a zip":
        entry = server.add_model(data=b"<html>a web page, not a zip</html>")
    else:
        entry = server.add_model()
    if problem == "short":
        server.short.add(f"/{name}.zip")
    if problem == "missing":
        del server.files[f"/{name}.zip"]
    (info,) = M.parse_model_list([entry])
    with pytest.raises(Exception) as e:
        M.download_model(info, plugin_dir)
    if problem == "md5":
        assert "MD5" in str(e.value)
    if problem == "short":
        assert "cut short" in str(e.value)
    assert not (plugin_dir / name).exists() and leftovers(plugin_dir) == []


@pytest.mark.parametrize("bad", ["../escape.txt", "/etc/escape.txt", "C:/escape.txt", "link"])
def test_unsafe_zips_are_refused(tmp_path, bad):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("vosk-model-x/am/final.mdl", b"model")
        if bad == "link":
            info = zipfile.ZipInfo("vosk-model-x/conf")
            info.external_attr = (0o120777 << 16)
            z.writestr(info, "/etc")
        else:
            z.writestr(bad, b"should never be written")
    (tmp_path / "dl.zip").write_bytes(buf.getvalue())
    dest = tmp_path / "models"
    dest.mkdir()
    with pytest.raises(ValueError):
        M.unpack_model(tmp_path / "dl.zip", dest, "vosk-model-x")
    assert sorted(p.name for p in dest.iterdir()) == [] and not (tmp_path / "escape.txt").exists()


def test_cancelling_a_download(server, dirs):
    plugin_dir, _ = dirs
    (info,) = M.parse_model_list([server.add_model()])
    stop = threading.Event()

    def progress(stage, done, total):
        stop.set()                                     # as if Cancel was pressed after the first block
    with pytest.raises(M.Cancelled):
        M.download_model(info, plugin_dir, progress=progress, cancel=stop)
    assert not (plugin_dir / info.name).exists() and leftovers(plugin_dir) == []


def test_a_folder_in_the_way_is_not_overwritten(server, dirs):
    plugin_dir, _ = dirs
    (info,) = M.parse_model_list([server.add_model()])
    mine = plugin_dir / info.name
    mine.mkdir(parents=True)
    (mine / "notes.txt").write_text("my own file")
    with pytest.raises(OSError):
        M.download_model(info, plugin_dir)
    assert (mine / "notes.txt").read_text() == "my own file" and server.requests == []


def test_where_downloads_go(dirs, monkeypatch, tmp_path):
    plugin_dir, user_dir = dirs
    assert M.download_dir() == plugin_dir and plugin_dir.is_dir()
    monkeypatch.setattr(M, "_writable", lambda d: False)              # e.g. installed read-only
    assert M.download_dir() == user_dir
    monkeypatch.undo()
    meipass = Path(M.tempfile.gettempdir()) / "_MEI12345"                 # a one-file build's own copy
    monkeypatch.setattr(M.sys, "_MEIPASS", str(meipass), raising=False)
    monkeypatch.setattr(M, "PLUGIN_MODELS", meipass / "plugins" / "transcribe" / "models")
    monkeypatch.setattr(M, "USER_MODELS", user_dir)
    assert M.download_dir() == user_dir


def _fake_model(folder: Path) -> Path:
    (folder / "am").mkdir(parents=True)
    (folder / "am" / "final.mdl").write_bytes(b"x")
    return folder


def test_finding_the_model_to_use(dirs, tmp_path):
    plugin_dir, user_dir = dirs
    with pytest.raises(M.ModelMissing) as e:
        M.resolve_model("")
    assert "Download model" in str(e.value)
    older = _fake_model(user_dir / "vosk-model-small-aa-0.1")
    newer = _fake_model(plugin_dir / "vosk-model-small-bb-0.1")
    import os
    os.utime(older, (1_000_000, 1_000_000))
    assert M.resolve_model("") == newer                                 # blank: the newest download
    own = _fake_model(tmp_path / "elsewhere" / "my-model")
    assert M.resolve_model(f'  "{own}" ') == own                        # a pasted path, quotes and all
    assert M.resolve_model(str(own.parent)) == own                      # the folder an unzip made
    moved = tmp_path / "old-copy-of-the-program" / "models" / "vosk-model-small-aa-0.1"
    assert M.resolve_model(str(moved)) == older                         # downloaded again here
    with pytest.raises(M.ModelMissing):
        M.resolve_model(str(tmp_path / "nothing-here"))
    assert M.path_for_vosk(own) == str(own.resolve())


def test_without_a_model_the_plugin_says_how_to_get_one(dirs):
    if vosk_status():
        pytest.skip("Vosk isn't usable here: " + vosk_status())
    TranscribePlugin.synchronous = True
    try:
        host = FakeHost(TranscribePlugin, engine="vosk")
        p = TranscribePlugin(host)
        x = __import__("numpy").full(48_000 * 2, 0.2, dtype="float32")
        for k in range(2):
            feed(p, __import__("numpy").concatenate((x, 0 * x[:9600])), cid=f"c{k}", squelch=lambda i: i < len(x))
    finally:
        TranscribePlugin.synchronous = False
    assert host.final() == [] and len(host.messages) == 1
    assert "needs a speech model" in host.messages[0] and "Download model" in host.messages[0]


def test_a_downloaded_model_is_handed_to_vosk(dirs, monkeypatch):
    """The real loader with Vosk's classes replaced: it opens the folder the setting names."""
    import sys
    import types
    from transcribe.plugin import _vosk
    plugin_dir, _ = dirs
    model = _fake_model(plugin_dir / "vosk-model-small-xx-0.1")
    opened = []

    class Model:
        def __init__(self, path):
            opened.append(path)

    class KaldiRecognizer:
        def __init__(self, m, rate):
            self.rate = rate

        def AcceptWaveform(self, data):
            return True

        def FinalResult(self):
            return json.dumps({"text": " engine three respond "})
    fake = types.SimpleNamespace(Model=Model, KaldiRecognizer=KaldiRecognizer, SetLogLevel=lambda n: None)
    monkeypatch.setitem(sys.modules, "vosk", fake)
    run = _vosk("", "")
    assert opened == [str(model.resolve())] and run.model_name == model.name
    assert run(__import__("numpy").zeros(16_000, dtype="float32")) == "engine three respond"
