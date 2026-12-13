"""Per-user preferences that must never come from a (possibly shared) profile.

Anything that sends audio or data somewhere, or deletes files, lives here rather
than in profiles: a profile someone hands you could otherwise stream your audio
to their server or tell the program to delete files. Same rule as plugin settings.
"""

from __future__ import annotations

import json
import math
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Optional

from .config import user_config_dir

RECORD_FORMATS = ("wav", "flac", "ogg", "opus")
STREAM_KINDS = ("udp", "rtp", "icecast")
MAX_STREAMS = 8
MAX_PREFS_BYTES = 256 * 1024


@dataclass
class StreamConfig:
    kind: str = "udp"                    # udp (raw 16-bit PCM) | rtp (RTP L16) | icecast
    enabled: bool = False
    host: str = "127.0.0.1"
    port: int = 7355
    channels: list[str] = field(default_factory=list)    # channel ids mixed in; empty = everything heard
    rate: int = 16_000                   # 8000 / 16000 / 48000
    mount: str = "/scanner.ogg"          # icecast
    user: str = "source"
    password: str = ""
    codec: str = "opus"                  # icecast: opus | vorbis
    name: str = "Stream"


def _num(d: dict, key: str, default: float, lo: float, hi: float) -> float:
    try:
        v = float(d.get(key, default))
        if isinstance(d.get(key, default), bool) or not math.isfinite(v):
            return default
        return min(hi, max(lo, v))
    except (TypeError, ValueError):
        return default


def clean_stream(d: Any) -> Optional[StreamConfig]:
    if not isinstance(d, dict):
        return None
    s = StreamConfig()
    s.kind = d.get("kind") if d.get("kind") in STREAM_KINDS else "udp"
    s.enabled = bool(d.get("enabled", False)) if isinstance(d.get("enabled", False), bool) else False
    s.host = "".join(ch for ch in str(d.get("host", s.host)) if ch.isalnum() or ch in ".-:[]")[:253] or "127.0.0.1"
    s.port = int(_num(d, "port", s.port, 1, 65535))
    ch = d.get("channels", [])
    s.channels = [str(c)[:32] for c in ch if isinstance(c, str)][:256] if isinstance(ch, list) else []
    rate = int(_num(d, "rate", s.rate, 8000, 48000))
    s.rate = rate if rate in (8000, 16000, 48000) else 16000
    mount = str(d.get("mount", s.mount))
    s.mount = "/" + "".join(c for c in mount.lstrip("/") if c.isalnum() or c in "._-/")[:100] or s.mount
    s.user = "".join(c for c in str(d.get("user", s.user)) if c.isprintable())[:64]
    s.password = "".join(c for c in str(d.get("password", "")) if c.isprintable())[:128]
    s.codec = d.get("codec") if d.get("codec") in ("opus", "vorbis") else "opus"
    s.name = "".join(c for c in str(d.get("name", s.name)) if c.isprintable())[:40] or "Stream"
    return s


@dataclass
class UserPrefs:
    record_format: str = "wav"           # wav | flac | ogg (Vorbis) | opus
    retention_days: float = 0.0          # delete recordings older than this; 0 = keep
    retention_gb: float = 0.0            # keep the recordings folder under this size; 0 = no limit
    replay_seconds: float = 60.0         # instant replay buffer per channel (of audio heard); 0 = off
    streams: list[StreamConfig] = field(default_factory=list)
    alerts: dict = field(default_factory=dict)        # outbound alerting (see notify.py)
    api: dict = field(default_factory=dict)           # web API / headless server (see webapi.py)
    lookups_online: bool = False                      # allow online lookups (see lookups.py)
    map_tiles: bool = False                           # fetch OpenStreetMap tiles for the map
    data_log: bool = True                             # activity / decode database (see datalog.py)
    plugin_index: str = ""                            # plugin hub index address (https only)

    @classmethod
    def path(cls) -> Path:
        return user_config_dir() / "prefs.json"

    @classmethod
    def from_dict(cls, d: Any) -> "UserPrefs":
        p = cls()
        if not isinstance(d, dict):
            return p
        p.record_format = d.get("record_format") if d.get("record_format") in RECORD_FORMATS else "wav"
        p.retention_days = _num(d, "retention_days", 0.0, 0.0, 3650.0)
        p.retention_gb = _num(d, "retention_gb", 0.0, 0.0, 100_000.0)
        p.replay_seconds = _num(d, "replay_seconds", 60.0, 0.0, 600.0)
        streams = d.get("streams", [])
        p.streams = [s for s in (clean_stream(x) for x in (streams if isinstance(streams, list) else [])[:MAX_STREAMS])
                     if s is not None]
        p.alerts = d.get("alerts") if isinstance(d.get("alerts"), dict) else {}
        p.api = d.get("api") if isinstance(d.get("api"), dict) else {}
        p.lookups_online = d.get("lookups_online") is True
        p.map_tiles = d.get("map_tiles") is True
        p.data_log = d.get("data_log", True) is not False
        idx = d.get("plugin_index", "")
        p.plugin_index = idx[:500] if isinstance(idx, str) and idx.startswith("https://") and idx.isprintable() \
            and " " not in idx else ""
        return p

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def load(cls, path: Optional[Path] = None) -> "UserPrefs":
        p = path or cls.path()
        try:
            if p.stat().st_size > MAX_PREFS_BYTES:
                return cls()
            return cls.from_dict(json.loads(p.read_text(encoding="utf-8")))
        except (OSError, ValueError, RecursionError):
            return cls()

    def save(self, path: Optional[Path] = None) -> None:
        p = path or self.path()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        try:
            tmp.unlink()
        except OSError:
            pass
        # Created readable by this user only from the start: it may hold stream / alert passwords and
        # the web API token.
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(self.to_dict(), indent=2))
        os.replace(tmp, p)
