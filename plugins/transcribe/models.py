"""Vosk speech models: the list offered for download, downloading one into the plugin's folder, and finding
the model to use.

Nothing here touches the network unless the user asks: the list is fetched when the download window opens,
and a model is downloaded only when they press Download. Models come from alphacephei.com (the makers of
Vosk) over HTTPS, are checked against the list's MD5 sum, and are unpacked only inside the models folder:
the plugin's own folder (models/), or a per-user folder when that can't be written.

No Qt here (download.py is the window), so this works on any thread and in tests.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

MODEL_BASE = "https://alphacephei.com/vosk/models/"
MODEL_LIST_URL = MODEL_BASE + "model-list.json"
MODEL_PAGE = "https://alphacephei.com/vosk/models"
USER_AGENT = "SDRScanner-model-download"       # generic: nothing about the user or the machine
TIMEOUT_S = 20.0
MAX_LIST_BYTES = 4 * 1024 * 1024
MAX_UNPACKED = 16 * 1024 ** 3                  # the largest Vosk models unpack to a few GB
MAX_RATIO = 20                                 # unpacked size / download size (models hardly compress)
CHUNK = 256 * 1024
NAME_RE = re.compile(r"^vosk-model-[A-Za-z0-9][A-Za-z0-9._-]{0,120}$")
PART = ".zip.part"                             # a download in progress: models/<name>.zip.part
UNPACKING = ".unpacking"                       # being unpacked: models/<name>.unpacking/

PLUGIN_DIR = Path(__file__).resolve().parent


def _user_models_dir() -> Path:
    if sys.platform.startswith("win"):
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "SDRScanner" / "transcribe-models"


PLUGIN_MODELS = PLUGIN_DIR / "models"          # downloads go here when it can be written
USER_MODELS = _user_models_dir()               # ... else here


class Cancelled(Exception):
    """The user cancelled the download."""


class ModelMissing(RuntimeError):
    """No usable model: the message says what to do."""


@dataclass(frozen=True)
class ModelInfo:
    name: str                                  # e.g. vosk-model-small-en-us-0.15, also its folder's name
    url: str
    lang: str = ""                             # e.g. en-us
    lang_text: str = ""                        # e.g. English
    size: int = 0                              # bytes to download (0: not known)
    md5: str = ""
    kind: str = ""                             # "small", "big"... as the list says
    version: str = ""

    @property
    def small(self) -> bool:
        return self.kind == "small" or "-small-" in self.name

    @property
    def language(self) -> str:
        return self.lang_text or self.lang or "Other"


def size_text(n: int) -> str:
    if n <= 0:
        return "?"
    if n >= 1024 ** 3:
        return f"{n / 1024 ** 3:.1f} GB"
    return f"{max(1, round(n / 1024 ** 2))} MB"


def _allowed_url(url: str) -> bool:
    """HTTPS anywhere; plain HTTP only on this computer (tests, a local mirror)."""
    try:
        u = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    if u.scheme == "https":
        return bool(u.hostname)
    return u.scheme == "http" and u.hostname in ("127.0.0.1", "localhost", "::1")


def parse_model_list(data) -> list[ModelInfo]:
    """The speech-recognition models in Vosk's model list (model-list.json), by language, small ones first.

    Obsolete models and other kinds (speaker identification, punctuation, speech synthesis) are left out,
    and so are entries that don't look right (odd names, links that aren't HTTPS).
    """
    if not isinstance(data, list):
        raise ValueError("not a list of models")
    out, seen = [], set()
    for e in data:
        if not isinstance(e, dict):
            continue
        name = str(e.get("name") or "").strip()
        if not NAME_RE.match(name) or name in seen:
            continue
        kind = str(e.get("type") or "").strip().lower()
        low = name.lower()
        if any(t in low for t in ("-spk-", "-tts-", "punc")) or kind in ("spk", "speaker", "punctuation", "tts"):
            continue
        if str(e.get("obsolete", "false")).strip().lower() in ("true", "1", "yes"):
            continue
        url = str(e.get("url") or "").strip() or MODEL_BASE + name + ".zip"
        if not _allowed_url(url):
            continue
        md5 = str(e.get("md5") or "").strip().lower()
        try:
            size = int(e.get("size") or 0)
        except (TypeError, ValueError):
            size = 0
        out.append(ModelInfo(name=name, url=url, lang=str(e.get("lang") or "").strip()[:20],
                             lang_text=str(e.get("lang_text") or "").strip()[:60],
                             size=size if 0 < size < 1 << 40 else 0,
                             md5=md5 if re.fullmatch(r"[0-9a-f]{32}", md5) else "",
                             kind=kind[:20], version=str(e.get("version") or "").strip()[:20]))
        seen.add(name)
    out.sort(key=lambda m: (m.language.lower(), not m.small, m.size or 1 << 62, m.name))
    return out


def fetch_model_list(url: Optional[str] = None, timeout: float = TIMEOUT_S) -> list[ModelInfo]:
    """Vosk's current list of models (one small HTTPS request with a generic User-Agent)."""
    url = url or MODEL_LIST_URL
    if not _allowed_url(url):
        raise ValueError(f"not an HTTPS address: {url}")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:      # honours HTTPS_PROXY in the environment
        raw = resp.read(MAX_LIST_BYTES + 1)
    if len(raw) > MAX_LIST_BYTES:
        raise ValueError("the list of models is unexpectedly large")
    models = parse_model_list(json.loads(raw.decode("utf-8")))
    if not models:
        raise ValueError("the list of models is empty")
    return models


# ---------------------------------------------------------------------------------------------- folders

def is_model_dir(p: Path) -> bool:
    """A Vosk model's folder (am/final.mdl and conf/, or the older layout with final.mdl at the top)."""
    try:
        p = Path(p)
        return p.is_dir() and ((p / "am" / "final.mdl").is_file() or (p / "conf" / "model.conf").is_file()
                               or (p / "final.mdl").is_file())
    except (OSError, ValueError):
        return False


def _writable(d: Path) -> bool:
    try:
        d.mkdir(parents=True, exist_ok=True)
        probe = d / f".write-test-{os.getpid()}-{threading.get_ident()}"
        probe.write_bytes(b"")
        probe.unlink()
        return True
    except OSError:
        return False


def _inside(p: Path, parent: Path) -> bool:
    try:
        Path(p).resolve().relative_to(Path(parent).resolve())
        return True
    except (ValueError, OSError):
        return False


def _unpacked_each_run(d: Path) -> bool:
    """Part of a one-file build: the program unpacks itself into the temporary folder (PyInstaller's _MEI...
    folder) every time it starts, so anything saved there is gone next time."""
    base = getattr(sys, "_MEIPASS", None)
    return bool(base) and _inside(d, base) and _inside(base, tempfile.gettempdir())


def download_dir() -> Path:
    """Where a downloaded model goes: the plugin's own folder (models/), unless that can't be written (the
    program installed somewhere read-only) or doesn't last (a one-file build): then a per-user folder."""
    d = PLUGIN_MODELS
    if not _unpacked_each_run(d) and _writable(d):
        return d
    return USER_MODELS


def model_dirs() -> list[Path]:
    out = []
    for d in (PLUGIN_MODELS, USER_MODELS):
        if d not in out:
            out.append(d)
    return out


def downloaded_models() -> list[Path]:
    """The models in the models folders, the newest first."""
    found = []
    for d in model_dirs():
        try:
            found += [c for c in d.iterdir() if not c.name.endswith(UNPACKING) and is_model_dir(c)]
        except OSError:
            continue

    def age(p: Path) -> float:
        try:
            return p.stat().st_mtime
        except OSError:
            return 0.0
    return sorted(found, key=age, reverse=True)


def find_downloaded(name: str) -> Optional[Path]:
    for d in model_dirs():
        if is_model_dir(d / name):
            return d / name
    return None


def resolve_model(setting: str) -> Path:
    """The model folder to use for the "Vosk model" setting (blank: the newest downloaded model).

    A folder holding a single model folder (an unzipped download) is accepted too. A downloaded model whose
    folder was moved, e.g. the program's folder replaced by a newer download, is found again by its name
    if it has been downloaded again.
    """
    s = str(setting or "").strip().strip('"').strip()
    if not s:
        found = downloaded_models()
        if found:
            return found[0]
        raise ModelMissing("no speech model yet: in Plugins > Plugins..., select Transcription, press "
                           "Settings... and Download model... (or choose the folder of a Vosk model you have)")
    p = Path(s).expanduser()
    if is_model_dir(p):
        return p
    try:
        inner = [c for c in p.iterdir() if is_model_dir(c)] if p.is_dir() else []
    except OSError:
        inner = []
    if len(inner) == 1:
        return inner[0]
    again = find_downloaded(p.name) if p.name else None
    if again is not None:
        return again
    raise ModelMissing(f"no Vosk model in {s}: choose the model's folder (it holds am/ and conf/) or "
                       "Download model... in the plugin's settings")


def path_for_vosk(p: Path) -> str:
    """The path to give Vosk. Its library opens files with the Windows ANSI functions, so a path with
    other characters (an accented user name, say) is passed in its short 8.3 form when there is one."""
    s = str(Path(p).resolve())
    if not sys.platform.startswith("win") or s.isascii():
        return s
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(32768)
        n = ctypes.windll.kernel32.GetShortPathNameW(s, buf, len(buf))
        if 0 < n < len(buf) and buf.value.isascii():
            return buf.value
    except Exception:
        pass
    return s


# --------------------------------------------------------------------------------------------- download

def _remove_leftover(p: Path) -> None:
    """Delete one of this module's own temporary files or folders (name ending .zip.part / .unpacking)."""
    if not (p.name.endswith(PART) or p.name.endswith(UNPACKING)):
        raise ValueError(f"not a temporary download: {p}")
    try:
        if p.is_dir() and not p.is_symlink():
            shutil.rmtree(p, ignore_errors=True)
        elif p.exists() or p.is_symlink():
            p.unlink()
    except OSError:
        pass


def clean_leftovers(d: Path) -> None:
    """Remove what an interrupted download left behind in a models folder (only its own temporary names)."""
    try:
        for c in d.iterdir():
            if c.name.endswith(PART) or c.name.endswith(UNPACKING):
                _remove_leftover(c)
    except OSError:
        pass


def _member_parts(info: zipfile.ZipInfo) -> list[str]:
    """The path of a zip entry as folder names, refusing anything that could land outside the folder it is
    unpacked into (absolute paths, drive letters, "..") and links."""
    name = info.filename.replace("\\", "/")
    if name.startswith("/") or re.match(r"^[A-Za-z]:", name):
        raise ValueError(f"unsafe path in the download: {info.filename!r}")
    parts = [x for x in name.split("/") if x not in ("", ".")]
    if not parts or any(x == ".." or ":" in x or "\0" in x for x in parts):
        raise ValueError(f"unsafe path in the download: {info.filename!r}")
    if (info.external_attr >> 16) & 0o170000 == 0o120000:
        raise ValueError(f"the download contains a link: {info.filename!r}")
    return parts


def _model_root(d: Path) -> Optional[Path]:
    if is_model_dir(d):
        return d
    for c in sorted(d.iterdir()):
        if is_model_dir(c):
            return c
    return None


def unpack_model(zip_path: Path, dest: Path, name: str, progress: Optional[Callable] = None,
                 cancel: Optional[threading.Event] = None) -> Path:
    """Unpack a downloaded model zip as dest/<name>. Every entry is checked first (no paths leading out, no
    links, a size limit); the zip's own checksums are verified as it is read."""
    final = dest / name
    work = dest / (name + UNPACKING)
    _remove_leftover(work)
    try:
        with zipfile.ZipFile(zip_path) as z:
            infos = z.infolist()
            members = [(i, _member_parts(i)) for i in infos]
            total = sum(i.file_size for i in infos)
            if total > MAX_UNPACKED or total > MAX_RATIO * max(1, Path(zip_path).stat().st_size) + (1 << 20):
                raise ValueError("the download unpacks to an unexpectedly large size")
            if shutil.disk_usage(dest).free < total + (64 << 20):
                raise OSError(f"not enough free space in {dest} to unpack it ({size_text(total)} needed)")
            work.mkdir(parents=True)
            done = 0
            for info, parts in members:
                if cancel is not None and cancel.is_set():
                    raise Cancelled()
                target = work.joinpath(*parts)
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with z.open(info) as src, open(target, "xb") as out:
                    while True:
                        if cancel is not None and cancel.is_set():
                            raise Cancelled()
                        block = src.read(CHUNK)
                        if not block:
                            break
                        out.write(block)
                        done += len(block)
                        if progress is not None:
                            progress("unpack", done, total)
        root = _model_root(work)
        if root is None:
            raise ValueError("the download is not a Vosk model (no am/ or conf/ folder in it)")
        for attempt in range(5):               # a virus scanner may still have a new file open
            try:
                os.replace(root, final)
                break
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.5)
        return final
    finally:
        _remove_leftover(work)


def download_model(info: ModelInfo, dest: Optional[Path] = None, progress: Optional[Callable] = None,
                   cancel: Optional[threading.Event] = None, timeout: float = TIMEOUT_S) -> Path:
    """Download a model and unpack it into dest (default: download_dir()); returns the model's folder.

    progress(stage, done, total) is called on this thread ("download" or "unpack", byte counts; total 0 when
    unknown). Setting `cancel` stops it (Cancelled). What it leaves behind on failure is removed.
    """
    dest = Path(dest) if dest is not None else download_dir()
    if not NAME_RE.match(info.name) or not _allowed_url(info.url):
        raise ValueError(f"refused: {info.name} from {info.url}")
    existing = dest / info.name
    if is_model_dir(existing):
        return existing
    if existing.exists():
        raise OSError(f"{existing} already exists and is not a Vosk model: move or rename it first")
    dest.mkdir(parents=True, exist_ok=True)
    if info.size and shutil.disk_usage(dest).free < 3 * info.size:
        raise OSError(f"not enough free space in {dest}: about {size_text(3 * info.size)} is needed "
                      "(the download and the unpacked model)")
    part = dest / (info.name + PART)
    _remove_leftover(part)
    try:
        digest = hashlib.md5(usedforsecurity=False)
        done = 0
        req = urllib.request.Request(info.url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=timeout) as resp, open(part, "xb") as f:
            length = int(resp.headers.get("Content-Length") or 0)
            total = length or info.size
            limit = max(length, info.size) * 1.05 + (1 << 20) if (length or info.size) else MAX_UNPACKED
            while True:
                if cancel is not None and cancel.is_set():
                    raise Cancelled()
                block = resp.read(CHUNK)
                if not block:
                    break
                f.write(block)
                digest.update(block)
                done += len(block)
                if done > limit:
                    raise ValueError("the server sent more than expected")
                if progress is not None:
                    progress("download", done, total)
        if length and done != length:
            raise ValueError(f"the download was cut short ({size_text(done)} of {size_text(length)}): try again")
        if info.md5 and digest.hexdigest() != info.md5:
            raise ValueError("the download is damaged (its MD5 sum doesn't match the list): try again")
        return unpack_model(part, dest, info.name, progress, cancel)
    finally:
        _remove_leftover(part)
