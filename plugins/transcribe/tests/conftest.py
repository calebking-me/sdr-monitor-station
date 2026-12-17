"""Test set-up for this plugin: it is importable as `transcribe` whatever its folder is called.

The program (sdrscanner) must be importable: run the tests from the program's folder (with this plugin in its
plugins/ folder), or install the program into the environment you test in.

The model download tests use a small web server on this computer (`server`) and empty model folders (`dirs`).
"""

import hashlib
import http.server
import io
import json
import threading
import time
import zipfile
from pathlib import Path

import pytest

from sdrscanner.plugins.testing import import_plugin_folder, setup_test_environment

setup_test_environment()
import_plugin_folder(Path(__file__).resolve().parents[1], "transcribe")

from transcribe import models as M  # noqa: E402


def model_zip(name="vosk-model-small-xx-0.1", top=True, extra=()) -> bytes:
    """A zip shaped like a Vosk model download (one top folder holding am/ conf/ graph/)."""
    buf = io.BytesIO()
    root = f"{name}/" if top else ""
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(root + "am/final.mdl", b"\0" * 5000)
        z.writestr(root + "conf/model.conf", "--min-active=200\n")
        z.writestr(root + "graph/words.txt", "hello 1\nworld 2\n")
        z.writestr(root + "README", "test model\n")
        for path, data in extra:
            z.writestr(path, data)
    return buf.getvalue()


class Server:
    """A tiny web server on 127.0.0.1: path -> bytes; `short` paths claim more than they send."""

    def __init__(self):
        self.files: dict[str, bytes] = {}
        self.short: set[str] = set()
        self.slow: set[str] = set()                # sent in small pieces, slowly
        self.requests: list[str] = []
        files, short, slow, log = self.files, self.short, self.slow, self.requests

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                log.append(self.path)
                body = files.get(self.path)
                if body is None:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if self.path in slow:
                    for i in range(0, len(body), 16384):
                        try:
                            self.wfile.write(body[i:i + 16384])
                            self.wfile.flush()
                        except OSError:            # the client gave up (cancelled)
                            return
                        time.sleep(0.02)
                    return
                self.wfile.write(body[: len(body) // 2] if self.path in short else body)

            def log_message(self, *a):
                pass
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def add_model(self, name="vosk-model-small-xx-0.1", data=None, md5=None, **entry) -> dict:
        data = model_zip(name) if data is None else data
        self.files[f"/{name}.zip"] = data
        e = {"name": name, "url": f"{self.url}/{name}.zip", "lang": "xx", "lang_text": "Testish",
             "type": "small", "obsolete": "false", "size": len(data),
             "md5": hashlib.md5(data).hexdigest() if md5 is None else md5, "version": "0.1", **entry}
        return e

    def publish(self, entries: list[dict]) -> str:
        self.files["/model-list.json"] = json.dumps(entries).encode()
        return self.url + "/model-list.json"

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def server():
    s = Server()
    yield s
    s.close()


@pytest.fixture
def dirs(tmp_path, monkeypatch):
    """Model folders of the plugin and of the user, both empty, in tmp_path."""
    plugin_dir, user_dir = tmp_path / "plugin-models", tmp_path / "user-models"
    monkeypatch.setattr(M, "PLUGIN_MODELS", plugin_dir)
    monkeypatch.setattr(M, "USER_MODELS", user_dir)
    return plugin_dir, user_dir
