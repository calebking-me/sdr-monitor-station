"""Bug reports: the user's own words, a screenshot, the logs and the program's state, saved together.

A report is a folder (and a .zip of it) holding REPORT.md, one Markdown file with everything that matters
in a fixed order (written to be read by a person or pasted into an AI assistant such as Claude),
report.json (the same, for programs), settings.json (the profile, preferences and plugin settings) and
screenshot.png. Passwords, tokens, keys, e-mail addresses and web addresses' paths are hidden, and the home
folder is shown as "~". Nothing is sent anywhere: the user decides what to share.
"""

from __future__ import annotations

import json
import platform
import re
import sys
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

HIDDEN = "<hidden>"
MAX_LOG_LINES = 400
MAX_LOG_BYTES = 80_000
_SECRET_PARTS = {"pass", "password", "passwd", "passphrase", "token", "secret", "key", "apikey", "auth",
                 "authorization", "cookie", "credential", "credentials", "webhook", "pin"}
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
_URL = re.compile(r"\b([a-zA-Z][a-zA-Z0-9+.-]*)://([^/\s?#]+)([^\s]*)")


def reports_dir() -> Path:
    """Where reports are saved: SDRScanner/bug-reports in the home folder (next to the recordings)."""
    return Path.home() / "SDRScanner" / "bug-reports"


def _secret_key(key: str) -> bool:
    parts = [p for p in re.split(r"[^a-z0-9]+", re.sub(r"([a-z])([A-Z])", r"\1_\2", str(key)).lower()) if p]
    return any(p in _SECRET_PARTS for p in parts) or "apikey" in "".join(parts)


def _home_variants() -> list[str]:
    try:
        home = str(Path.home())
    except (RuntimeError, OSError):
        return []
    out = [home]
    if "\\" in home:
        out.append(home.replace("\\", "/"))
    return sorted(set(out), key=len, reverse=True)


def clean_text(text: str) -> str:
    """Text with e-mail addresses and web addresses' user names, paths and queries hidden, and the home
    folder shown as ~."""
    text = str(text)
    for home in _home_variants():
        if len(home) > 3:
            text = text.replace(home, "~")

    def url(m):
        host = m.group(2).rsplit("@", 1)[-1]
        rest = m.group(3)
        return f"{m.group(1)}://{host}" + ("/…" if rest.strip("/") else "")
    return _EMAIL.sub("<e-mail>", _URL.sub(url, text))


def redact(value: Any, key: str = "") -> Any:
    """A copy of settings with secrets hidden (by key name: password, token, key, …) and text cleaned."""
    if key and _secret_key(key) and value not in ("", None, [], {}, 0, False):
        return HIDDEN
    if isinstance(value, dict):
        return {str(k): redact(v, str(k)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(v, key) for v in value]
    if isinstance(value, str):
        return clean_text(value)
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return clean_text(repr(value))


def tail(path: Path, lines: int = MAX_LOG_LINES, max_bytes: int = MAX_LOG_BYTES) -> str:
    """The end of a text file ("" if it doesn't exist)."""
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - max_bytes))
            data = f.read().decode("utf-8", errors="replace")
    except OSError:
        return ""
    out = data.splitlines()[-lines:]
    if size > max_bytes and out:
        out[0] = "…" + out[0]
    return "\n".join(out)


def environment() -> dict:
    """Program, system and library versions."""
    from . import __version__
    info: dict[str, Any] = {
        "program": f"SDR Scanner {__version__}",
        "frozen_build": bool(getattr(sys, "frozen", False)),
        "system": f"{platform.system()} {platform.release()} ({platform.version()})",
        "machine": platform.machine(),
        "python": sys.version.split()[0],
    }
    for name, mod in (("PySide6", "PySide6"), ("numpy", "numpy"), ("scipy", "scipy"),
                      ("pyqtgraph", "pyqtgraph"), ("sounddevice", "sounddevice"), ("soundfile", "soundfile")):
        try:
            m = sys.modules.get(mod) or __import__(mod)
            info[name] = str(getattr(m, "__version__", "?"))
        except Exception as e:             # a missing optional library is worth knowing about
            info[name] = f"not available ({type(e).__name__})"
    try:
        from PySide6.QtCore import qVersion
        info["Qt"] = qVersion()
    except Exception:
        pass
    return info


def _fence(text: str, lang: str = "text") -> str:
    text = text.rstrip("\n") if text else "(empty)"
    ticks = "````" if "```" in text else "```"
    return f"{ticks}{lang}\n{text}\n{ticks}"


def _table(rows: list[dict], columns: list[tuple[str, str]]) -> str:
    if not rows:
        return "(none)"
    esc = lambda v: str(v).replace("|", "\\|").replace("\n", " ")      # noqa: E731
    out = ["| " + " | ".join(t for _, t in columns) + " |", "|" + "---|" * len(columns)]
    out += ["| " + " | ".join(esc(r.get(k, "")) for k, _ in columns) + " |" for r in rows]
    return "\n".join(out)


def markdown(report: dict) -> str:
    """REPORT.md: the user's words first, then the state, then the logs."""
    c = report.get("comments", {})
    env = report.get("environment", {})
    st = report.get("state", {})
    lines = ["# SDR Scanner bug report", "",
             f"> Made by {env.get('program', 'SDR Scanner')} on {report.get('created', '')} (local time). "
             "Passwords, tokens, keys, e-mail addresses and the paths of web addresses are hidden; the home "
             "folder is shown as `~`. Files in this folder: " + ", ".join(f"`{f}`" for f in report.get("files", [])),
             "", "## What happened (in the user's words)", "", c.get("what") or "(not filled in)", ""]
    if c.get("expected"):
        lines += ["## What the user expected instead", "", c["expected"], ""]
    if c.get("steps"):
        lines += ["## Steps to make it happen again", "", c["steps"], ""]
    lines += ["## Summary", ""]
    labels = {"program": "Program", "frozen_build": "Ready-made build (not run from source)",
              "system": "System", "machine": "Machine", "python": "Python"}
    lines += [f"- **{labels.get(k, k)}:** {('yes' if v else 'no') if isinstance(v, bool) else v}"
              for k, v in env.items()]
    lines += [f"- **{k}:** {v}" for k, v in st.get("summary", {}).items()]
    if report.get("screenshot"):
        lines.append(f"- **Screenshot:** `{report['screenshot']}` (the program's window when the report was made)")
    lines += ["", "## Receivers", "",
              _table(st.get("receivers", []), [("number", "#"), ("source", "Source"), ("role", "Role"),
                                               ("enabled", "On"), ("running", "Receiving"),
                                               ("sample_rate", "Sample rate"), ("gain", "Gain"),
                                               ("dsp_load", "DSP load"), ("dropped", "Blocks dropped")]),
              "", "## Plugins", "",
              _table(st.get("plugins", []), [("id", "Plugin"), ("version", "Version"), ("enabled", "On"),
                                             ("status", "Status"), ("skipped", "Blocks skipped"),
                                             ("source", "Loaded from")])]
    if st.get("plugin_problems"):
        lines += ["", "Plugin load problems:", ""] + [f"- {p}" for p in st["plugin_problems"]]
    lines += ["", "## Messages (the Messages tab, oldest first)", "", _fence(report.get("messages", "")),
              "", "## Recent activity (newest first)", "", _fence(report.get("activity", "")),
              "", "## Errors (crash.txt in the settings folder, latest at the end)", "",
              _fence(report.get("crash_log", "")),
              "", "## Program output (log.txt in the settings folder; the Windows program's console output)", "",
              _fence(report.get("output_log", "")),
              "", "## Settings", "",
              "The profile (radio, receivers, channels, lists), preferences, view and plugin settings are in "
              "`settings.json` (secrets hidden).", ""]
    return "\n".join(lines)


def write_report(report: dict, settings: dict, screenshot_png: Optional[bytes] = None,
                 folder: Optional[Path] = None, now: Optional[datetime] = None) -> tuple[Path, Path]:
    """Save a report. Returns (its folder, the .zip of that folder)."""
    now = now or datetime.now()
    base = Path(folder) if folder is not None else reports_dir()
    base.mkdir(parents=True, exist_ok=True)
    stem = f"bug-report-{now:%Y%m%d-%H%M%S}"
    out = base / stem
    n = 1
    while out.exists():
        n += 1
        out = base / f"{stem}-{n}"
    out.mkdir()
    comments = dict(report.get("comments", {}))        # the user's own words are kept as written
    report = redact({k: v for k, v in report.items() if k != "comments"})
    report["comments"] = comments
    report["created"] = f"{now:%Y-%m-%d %H:%M:%S}"
    files = ["REPORT.md", "report.json", "settings.json"]
    if screenshot_png:
        (out / "screenshot.png").write_bytes(screenshot_png)
        report["screenshot"] = "screenshot.png"
        files.append("screenshot.png")
    report["files"] = files
    (out / "settings.json").write_text(json.dumps(redact(settings), indent=2, ensure_ascii=False, default=str),
                                       encoding="utf-8")
    (out / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str),
                                     encoding="utf-8")
    (out / "REPORT.md").write_text(markdown(report), encoding="utf-8")
    archive = out.with_suffix(".zip")
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
        for f in files:
            z.write(out / f, f"{out.name}/{f}")
    return out, archive
