"""Plugin hub (#49): list plugins from an index and install one, checked against its SHA-256.

The index is a JSON document at an https:// address the user chose (there is no
built-in one):

    {"plugins": [{"id": "weather", "name": "Weather", "version": "1.2", "description": "...",
                  "url": "https://example.org/weather-1.2.py", "sha256": "<64 hex digits>",
                  "permissions": ["network"], "author": "..."}]}

A plugin is a single .py file or a .zip holding one package folder. Installing
it downloads the file (https only, size-limited, no redirects to http), checks
its SHA-256 against the index, unpacks safely (no paths outside the folder, no
links, size limits) and writes it into the user's plugin folder. A plugin is
code that runs with the program's rights, so the GUI asks before installing and
shows where it comes from and what it declares it does.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import shutil
import tempfile
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

MAX_INDEX = 1024 * 1024
MAX_FILE = 5 * 1024 * 1024
MAX_UNPACKED = 20 * 1024 * 1024
MAX_ENTRIES = 200
ID_RE = re.compile(r"[a-z][a-z0-9_]{1,40}")
USER_AGENT = "SDRScanner-plugin-hub"
ALLOWED_SUFFIXES = {".py", ".json", ".txt", ".md", ".csv", ".png", ".svg", ".wav", ".qm", ""}


class HubError(Exception):
    pass


@dataclass
class HubEntry:
    id: str
    name: str
    version: str
    url: str
    sha256: str
    description: str = ""
    author: str = ""
    permissions: list = field(default_factory=list)

    @property
    def kind(self) -> str:
        return "zip" if urlsplit(self.url).path.lower().endswith(".zip") else "py"


def _text(v, n) -> str:
    return "".join(c for c in str(v or "") if c.isprintable())[:n]


def parse_index(data: bytes) -> list[HubEntry]:
    try:
        doc = json.loads(data.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as e:
        raise HubError(f"the index is not valid JSON: {e}") from e
    items = doc.get("plugins") if isinstance(doc, dict) else None
    if not isinstance(items, list):
        raise HubError("the index has no 'plugins' list")
    out = []
    for d in items[:500]:
        if not isinstance(d, dict):
            continue
        pid, url, sha = str(d.get("id", "")), str(d.get("url", "")), str(d.get("sha256", "")).lower()
        if not ID_RE.fullmatch(pid) or urlsplit(url).scheme != "https" or not re.fullmatch(r"[0-9a-f]{64}", sha):
            continue
        if not urlsplit(url).path.lower().endswith((".py", ".zip")):
            continue
        perms = [p for p in d.get("permissions", []) if p in ("network", "files", "process", "listen")] \
            if isinstance(d.get("permissions"), list) else []
        out.append(HubEntry(pid, _text(d.get("name", pid), 60), _text(d.get("version", ""), 20), url, sha,
                            _text(d.get("description", ""), 500), _text(d.get("author", ""), 60), perms))
    return out


class _HttpsOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urlsplit(newurl).scheme != "https":
            raise HubError("refused a redirect away from https")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(url: str, limit: int, opener=None) -> bytes:
    if urlsplit(url).scheme != "https":
        raise HubError("only https:// addresses are allowed")
    op = opener or urllib.request.build_opener(_HttpsOnly())
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with op.open(req, timeout=20) as r:
            data = r.read(limit + 1)
    except HubError:
        raise
    except Exception as e:
        raise HubError(f"download failed: {e}") from e
    if len(data) > limit:
        raise HubError("the file is too large")
    return data


def fetch_index(url: str, opener=None) -> list[HubEntry]:
    return parse_index(fetch(url, MAX_INDEX, opener))


def install(entry: HubEntry, folder: Path, data: Optional[bytes] = None, opener=None,
            builtin_ids: tuple = ()) -> Path:
    """Download (unless `data` is given), verify and install. Returns the installed path."""
    if entry.id in builtin_ids:
        raise HubError(f"'{entry.id}' is the id of a built-in plugin")
    if data is None:
        data = fetch(entry.url, MAX_FILE, opener)
    digest = hashlib.sha256(data).hexdigest()
    if digest != entry.sha256:
        raise HubError(f"checksum mismatch: the file is not the one the index describes ({digest[:12]}...)")
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    if entry.kind == "py":
        try:
            compile(data, f"{entry.id}.py", "exec")
        except (SyntaxError, ValueError) as e:
            raise HubError(f"not a valid Python file: {e}") from e
        target = folder / f"{entry.id}.py"
        tmp = target.with_suffix(".tmp")
        tmp.write_bytes(data)
        tmp.replace(target)
        return target
    return _install_zip(entry, folder, data)


def _install_zip(entry: HubEntry, folder: Path, data: bytes) -> Path:
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise HubError(f"not a zip file: {e}") from e
    infos = zf.infolist()
    if len(infos) > MAX_ENTRIES or sum(i.file_size for i in infos) > MAX_UNPACKED:
        raise HubError("the archive is too large")
    tops = set()
    for i in infos:
        name = i.filename
        parts = Path(name).parts
        if name.startswith(("/", "\\")) or ".." in parts or ":" in name or not parts:
            raise HubError(f"unsafe path in the archive: {name}")
        if (i.external_attr >> 16) & 0o170000 == 0o120000:
            raise HubError(f"links are not allowed: {name}")
        if not i.is_dir() and Path(name).suffix.lower() not in ALLOWED_SUFFIXES:
            raise HubError(f"unexpected file type in the archive: {name}")
        tops.add(parts[0])
    if len(tops) != 1:
        raise HubError("the archive must contain exactly one plugin folder")
    top = tops.pop()
    if not ID_RE.fullmatch(top) or f"{top}/__init__.py" not in {i.filename for i in infos}:
        raise HubError("the archive's folder must be a Python package named like the plugin")
    target = folder / top
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        for i in infos:
            dest = Path(tmp) / i.filename
            if i.is_dir():
                dest.mkdir(parents=True, exist_ok=True)
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(i) as src, open(dest, "wb") as out:
                shutil.copyfileobj(src, out, 65536)
        if target.exists():
            shutil.rmtree(target)
        shutil.move(str(Path(tmp) / top), str(target))
    return target
