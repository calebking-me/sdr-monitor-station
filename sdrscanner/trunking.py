"""Trunking (#18-#22): talkgroup list, routing of voice grants to follow channels, unknown talkgroups.

Decoder plugins (DMR Tier III today) ask to follow a voice grant with
`host.follow(..., talkgroup=...)`. The `FollowRouter` (run by the GUI or
headless mode on its own thread) decides what happens using the talkgroup list:

* locked-out talkgroups are not followed;
* names, recording, output device and priority come from the list;
* a talkgroup can be restricted to one receiver (multiple dongles, #11/#21);
* when too many calls run at once the lowest-priority one makes way;
* talkgroups not in the list are added as "unknown" with first/last seen and a
  count (#22), and can be recorded automatically.
"""

from __future__ import annotations

import csv
import io
import math
import time
from dataclasses import asdict, dataclass
from typing import Any, Callable, Optional

MAX_TALKGROUPS = 20_000
MAX_CSV_BYTES = 8 * 1024 * 1024


def _text(v, n: int = 64) -> str:
    return "".join(c for c in str(v if v is not None else "") if c.isprintable())[:n].strip()


@dataclass
class Talkgroup:
    tg: int
    name: str = ""
    tag: str = ""                 # category (Fire, Law, Public works...)
    priority: int = 5             # 1 (highest) .. 10 (lowest)
    record: bool = False
    alert: bool = False
    lockout: bool = False
    audio_device: str = ""        # "" = default output
    receiver: int = 0             # 0 = any receiver, n = only receiver n (1 = the main one)
    unknown: bool = False         # added automatically when first heard
    first_seen: float = 0.0
    last_seen: float = 0.0
    count: int = 0

    @classmethod
    def from_dict(cls, d: Any) -> Optional["Talkgroup"]:
        if not isinstance(d, dict):
            return None
        try:
            tg = int(d.get("tg"))
        except (TypeError, ValueError):
            return None
        if not 0 <= tg < 2 ** 32:
            return None
        t = cls(tg)
        t.name = _text(d.get("name", ""))
        t.tag = _text(d.get("tag", ""), 32)
        t.priority = _int(d.get("priority", 5), 5, 1, 10)
        for k in ("record", "alert", "lockout", "unknown"):
            setattr(t, k, d.get(k) is True)
        t.audio_device = _text(d.get("audio_device", ""), 256)
        t.receiver = _int(d.get("receiver", 0), 0, 0, 8)
        t.first_seen = _float(d.get("first_seen", 0.0))
        t.last_seen = _float(d.get("last_seen", 0.0))
        t.count = _int(d.get("count", 0), 0, 0, 2 ** 31)
        return t

    def label(self) -> str:
        return self.name or f"TG {self.tg}"


def _int(v, default: int, lo: int, hi: int) -> int:
    if isinstance(v, bool):
        return default
    try:
        v = int(v)
    except (TypeError, ValueError):
        return default
    return min(hi, max(lo, v))


def _float(v) -> float:
    try:
        v = float(v)
        return v if math.isfinite(v) and v >= 0 else 0.0
    except (TypeError, ValueError):
        return 0.0


@dataclass
class TrunkSettings:
    follow: bool = True               # follow voice grants at all
    follow_squelch_db: float = -60.0  # squelch of follow channels
    max_follows: int = 4              # calls followed at once (per receiver)
    hold_s: float = 2.0               # end a followed call this long after its carrier goes
    log_unknown: bool = True          # add unknown talkgroups to the list
    follow_unknown: bool = True
    record_unknown: bool = False

    @classmethod
    def from_dict(cls, d: Any) -> "TrunkSettings":
        s = cls()
        if not isinstance(d, dict):
            return s
        for k in ("follow", "log_unknown", "follow_unknown", "record_unknown"):
            if isinstance(d.get(k), bool):
                setattr(s, k, d[k])
        try:
            v = float(d.get("follow_squelch_db", s.follow_squelch_db))
            s.follow_squelch_db = min(0.0, max(-120.0, v)) if math.isfinite(v) else -60.0
        except (TypeError, ValueError):
            pass
        s.max_follows = _int(d.get("max_follows", 4), 4, 1, 16)
        s.hold_s = min(30.0, max(0.2, _float(d.get("hold_s", 2.0)) or 2.0))
        return s

    def to_dict(self) -> dict:
        return asdict(self)


class TalkgroupDB:
    def __init__(self, groups: Optional[list[Talkgroup]] = None):
        self.by_tg: dict[int, Talkgroup] = {t.tg: t for t in (groups or [])}

    @classmethod
    def from_list(cls, raw: Any, warn: Callable[[str], None] = lambda s: None) -> "TalkgroupDB":
        items = raw if isinstance(raw, list) else []
        if len(items) > MAX_TALKGROUPS:
            warn(f"{len(items)} talkgroups; only the first {MAX_TALKGROUPS} were loaded")
            items = items[:MAX_TALKGROUPS]
        return cls([t for t in (Talkgroup.from_dict(x) for x in items) if t is not None])

    def to_list(self) -> list[dict]:
        return [asdict(t) for t in sorted(self.by_tg.values(), key=lambda t: t.tg)]

    def get(self, tg: Optional[int]) -> Optional[Talkgroup]:
        return self.by_tg.get(tg) if tg is not None else None

    def seen(self, tg: int, log_unknown: bool, now: Optional[float] = None) -> Optional[Talkgroup]:
        now = now or time.time()
        t = self.by_tg.get(tg)
        if t is None and log_unknown and len(self.by_tg) < MAX_TALKGROUPS:
            t = Talkgroup(tg, unknown=True, first_seen=now)
            self.by_tg[tg] = t
        if t is not None:
            t.last_seen, t.count = now, t.count + 1
            if not t.first_seen:
                t.first_seen = now
        return t

    def import_csv(self, text: str, replace_names: bool = True) -> tuple[int, list[str]]:
        """Import a CSV (RadioReference export or a simple tg,name list). Returns (count, problems)."""
        if len(text) > MAX_CSV_BYTES:
            return 0, ["file too large"]
        problems: list[str] = []
        rows = list(csv.reader(io.StringIO(text)))
        if not rows:
            return 0, ["empty file"]
        head = [h.strip().lower() for h in rows[0]]

        def col(*names) -> Optional[int]:
            for n in names:
                if n in head:
                    return head.index(n)
            return None
        c_tg = col("decimal", "dec", "tgid", "talkgroup", "tg", "id")
        has_head = c_tg is not None
        if not has_head:
            c_tg, c_name, c_desc, c_tag, c_prio = 0, 1, None, None, None
            c_rec = c_lock = c_alert = None
            body = rows
        else:
            c_name = col("alpha tag", "alpha", "name", "alias")
            c_desc = col("description", "desc")
            c_tag = col("tag", "category", "group")
            c_prio = col("priority", "prio")
            c_rec = col("record")
            c_lock = col("lockout", "skip")
            c_alert = col("alert")
            body = rows[1:]

        def cell(row, i):
            return row[i].strip() if i is not None and i < len(row) else ""

        def yes(v: str) -> bool:
            return v.strip().lower() in ("1", "y", "yes", "true", "x", "on")
        n = 0
        for lineno, row in enumerate(body, start=2 if has_head else 1):
            if not row or not "".join(row).strip():
                continue
            try:
                tg = int(cell(row, c_tg))
                if not 0 <= tg < 2 ** 32:
                    raise ValueError
            except ValueError:
                problems.append(f"line {lineno}: no talkgroup number")
                continue
            if len(self.by_tg) >= MAX_TALKGROUPS and tg not in self.by_tg:
                problems.append(f"more than {MAX_TALKGROUPS} talkgroups; the rest were skipped")
                break
            t = self.by_tg.get(tg) or Talkgroup(tg)
            name = _text(cell(row, c_name) or cell(row, c_desc))
            if name and (replace_names or not t.name):
                t.name = name
            if c_tag is not None:
                t.tag = _text(cell(row, c_tag), 32)
            if cell(row, c_prio):
                t.priority = _int(cell(row, c_prio), 5, 1, 10)
            if c_rec is not None:
                t.record = yes(cell(row, c_rec))
            if c_lock is not None:
                t.lockout = yes(cell(row, c_lock))
            if c_alert is not None:
                t.alert = yes(cell(row, c_alert))
            t.unknown = False
            self.by_tg[tg] = t
            n += 1
        return n, problems[:50]


class FollowRouter:
    """Takes plugins' follow requests and starts them on the right receiver (host thread)."""

    def __init__(self, plugins, engines: Callable[[], list], config_fn: Callable, report: Callable[[str], None]):
        self.plugins = plugins
        self.engines = engines            # () -> [main engine, extra receivers...]
        self.config_fn = config_fn        # () -> AppConfig (talkgroups, trunking)
        self.report = report
        self.active: dict[str, dict] = {}     # follow id -> {"engine": i, "priority": p, "tg": ...}
        self.refused = 0

    def tick(self) -> None:
        pm = self.plugins
        if pm is None:
            return
        engines = self.engines()
        for i, eng in enumerate(engines):
            while eng.follow_ended:
                fid, why = eng.follow_ended.popleft()
                if self.active.pop(fid, None) is not None:
                    pm.follow_ended(fid)
                    if why == "out_of_band":
                        self.report(f"Could not follow {fid}: its frequency is outside what receiver {i + 1} "
                                    "covers now")
        for kind, req in pm.take_follow_requests():
            if kind == "end":
                info = self.active.pop(req, None)
                if info is not None:
                    engines[info["engine"]].follow_end(req)
                continue
            self._start(req, engines)

    def _start(self, req: dict, engines: list) -> None:
        from .config import ChannelConfig
        cfg = self.config_fn()
        ts: TrunkSettings = cfg.trunking
        db: TalkgroupDB = cfg.talkgroups
        fid = req["id"]
        tg = db.seen(req["talkgroup"], ts.log_unknown) if req.get("talkgroup") is not None else None

        def refuse(why: str) -> None:
            self.refused += 1
            self.plugins.follow_ended(fid)
            if why:
                self.report(why)
        if not ts.follow:
            return refuse("")
        if tg is not None and tg.lockout:
            return refuse("")
        if tg is not None and tg.unknown and not ts.follow_unknown:
            return refuse("")
        freq = req["frequency"]
        cands = []
        for i, eng in enumerate(engines):
            if not eng.running or eng.sample_rate <= 0:
                continue
            if tg is not None and tg.receiver and tg.receiver != i + 1:
                continue
            if abs(freq - eng.center) <= eng.sample_rate * 0.45:
                cands.append(i)
        if not cands:
            return refuse(f"Not following {req['label']} at {freq / 1e6:.4f} MHz: no receiver covers it now")
        prio = tg.priority if tg is not None else 5
        idx = cands[0]
        busy = [(f, a) for f, a in self.active.items() if a["engine"] == idx]
        if len(busy) >= ts.max_follows:
            worst_id, worst = max(busy, key=lambda fa: (fa[1]["priority"], -fa[1]["start"]))
            if worst["priority"] <= prio:
                return refuse("")                    # everything running matters as much or more
            self.active.pop(worst_id, None)
            engines[idx].follow_end(worst_id)
            self.plugins.follow_ended(worst_id)
        name = tg.label() if tg is not None else req["label"]
        record = req.get("record") or (tg is not None and (tg.record or (tg.unknown and ts.record_unknown)))
        ch = ChannelConfig(name=name[:64], frequency=freq, mode=req["mode"], bandwidth=req["bandwidth"],
                           squelch_db=ts.follow_squelch_db, hang_time=0.3, hold_time=0.0, record=bool(record),
                           audio_device=(tg.audio_device if tg is not None and tg.audio_device
                                         else req.get("audio_device", "")),
                           alert=bool(tg is not None and tg.alert), decoders=list(req.get("decoders", ())),
                           deemphasis_us=0.0 if "dmr" in req.get("decoders", ()) else 750.0)
        engines[idx].follow_start(fid, ch, max(req.get("hold", ts.hold_s), ts.hold_s))
        self.active[fid] = {"engine": idx, "priority": prio, "start": time.time(),
                            "tg": req.get("talkgroup")}
