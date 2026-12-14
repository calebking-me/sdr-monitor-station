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
import re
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
    encrypted: bool = False       # RadioReference mode "E" (DE, TE...): usually encrypted
    category: str = ""            # RadioReference category heading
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
        t.category = _text(d.get("category", ""))
        for k in ("record", "alert", "lockout", "unknown", "encrypted"):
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
        first = next((ln for ln in text.splitlines() if ln.strip()), "")
        delim = "\t" if "\t" in first else ","          # text copied from a RadioReference page is tab-separated
        rows = list(csv.reader(io.StringIO(text), delimiter=delim))
        rows = [r for r in rows if any(c.strip() for c in r)]
        if not rows:
            return 0, ["empty file"]
        head = [h.strip().lower() for h in rows[0]]

        def col(*names) -> Optional[int]:
            for n in names:
                if n in head:
                    return head.index(n)
            return None
        c_tg = col("decimal", "dec", "tgid", "talkgroup", "tg", "id")
        c_hex = col("hex")
        has_head = c_tg is not None or c_hex is not None
        c_mode = c_cat = None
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
            c_mode = col("mode")
            c_cat = col("category")
            body = rows[1:]

        def cell(row, i):
            return row[i].strip() if i is not None and i < len(row) else ""

        def yes(v: str) -> bool:
            return v.strip().lower() in ("1", "y", "yes", "true", "x", "on")
        n = 0
        category = ""
        for lineno, row in enumerate(body, start=2 if has_head else 1):
            if not row or not "".join(row).strip():
                continue
            try:
                if c_tg is not None and cell(row, c_tg):
                    tg = int(cell(row, c_tg))
                else:
                    tg = int(cell(row, c_hex), 16)
                if not 0 <= tg < 2 ** 32:
                    raise ValueError
            except ValueError:
                cells = [c.strip() for c in row if c.strip()]
                if len(cells) == 1 and not cells[0][:1].isdigit():
                    category = _text(cells[0])        # a RadioReference category heading
                    continue
                if [c.lower() for c in cells] == head_cells(head):
                    continue                           # the header repeated (pasted twice)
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
            if c_mode is not None:
                t.encrypted = "E" in cell(row, c_mode)     # RadioReference: DE, TE = encrypted
            if c_cat is not None and cell(row, c_cat):
                t.category = _text(cell(row, c_cat))
            elif category:
                t.category = category
            t.unknown = False
            self.by_tg[tg] = t
            n += 1
        return n, problems[:50]


def head_cells(head: list[str]) -> list[str]:
    return [h for h in head if h]


# ---------------------------------------------------------------------------- sites (RadioReference)

MAX_SITES = 2000
_FREQ_RE = re.compile(r"^(\d{2,4}\.\d{2,6})([ca]?)$", re.I)
_NUM_RE = re.compile(r"^(\d{1,4})(?:\s*\(([0-9a-f]{1,3})\))?$", re.I)
_ID_RE = re.compile(r"^(\d{1,3})-(\d{1,4})$")


@dataclass
class Site:
    site: int
    rfss: Optional[int] = None
    name: str = ""
    county: str = ""
    system: str = ""               # the system's name, e.g. "TACN"
    sysid: Optional[int] = None    # P25 system ID (hex on RadioReference)
    freqs: list = None             # Hz
    control: list = None           # Hz: control channels (RadioReference marks them "c", alternates "a")

    def __post_init__(self):
        self.freqs = list(self.freqs or [])
        self.control = list(self.control or [])

    @classmethod
    def from_dict(cls, d: Any) -> Optional["Site"]:
        if not isinstance(d, dict):
            return None
        site = _int(d.get("site"), -1, -1, 9999)
        if site < 0:
            return None
        rfss = d.get("rfss")
        sysid = d.get("sysid")
        freqs = [float(f) for f in (d.get("freqs") or [])[:64] if _okfreq(f)]
        control = [float(f) for f in (d.get("control") or [])[:16] if _okfreq(f)]
        return cls(site, None if rfss is None else _int(rfss, 0, 0, 255), _text(d.get("name", "")),
                   _text(d.get("county", "")), _text(d.get("system", "")),
                   None if sysid is None else _int(sysid, 0, 0, 0xFFF), freqs, control)

    def to_dict(self) -> dict:
        return asdict(self)

    def label(self) -> str:
        num = f"{self.rfss}-{self.site}" if self.rfss is not None else str(self.site)
        return f"{self.system + ' ' if self.system else ''}{num} {self.name}".strip()


def _okfreq(f) -> bool:
    try:
        return 25e6 <= float(f) <= 6e9
    except (TypeError, ValueError):
        return False


class SiteDB:
    def __init__(self, sites: Optional[list[Site]] = None):
        self.sites: list[Site] = list(sites or [])

    @classmethod
    def from_list(cls, raw: Any) -> "SiteDB":
        items = raw if isinstance(raw, list) else []
        return cls([s for s in (Site.from_dict(x) for x in items[:MAX_SITES]) if s is not None])

    def to_list(self) -> list[dict]:
        return [s.to_dict() for s in self.sites]

    def lookup(self, sysid: Optional[int], rfss: Optional[int], site: int) -> Optional[Site]:
        best = None
        for s in self.sites:
            if s.site != site or (s.rfss is not None and rfss is not None and s.rfss != rfss):
                continue
            if s.sysid is not None and sysid is not None and s.sysid != sysid:
                continue
            if best is None or (s.sysid is not None and best.sysid is None):
                best = s
        return best

    def by_frequency(self, freq: float) -> Optional[Site]:
        for s in self.sites:
            if any(abs(f - freq) < 500 for f in s.control + s.freqs):
                return s
        return None

    def import_text(self, text: str, system: str = "", sysid: Optional[int] = None,
                    replace: bool = True) -> tuple[int, list[str]]:
        """Sites from a RadioReference system page (copied table text or CSV). Returns (count, problems).

        Each site row: RFSS, site number (decimal, optionally "(hex)"), name, county, then its
        frequencies; control channels end in "c" (alternates in "a"). Rows holding only
        frequencies continue the previous site.
        """
        if len(text) > MAX_CSV_BYTES:
            return 0, ["text too large"]
        system = _text(system)
        found: list[Site] = []
        problems: list[str] = []
        cur: Optional[Site] = None
        for lineno, line in enumerate(text.splitlines(), 1):
            if not line.strip():
                continue
            if "\t" in line:
                cells = line.split("\t")
            elif "," in line:
                cells = next(csv.reader([line]))
            else:
                cells = re.split(r"\s{2,}", line)
            cells = [c.strip() for c in cells if c.strip()]
            # Frequencies may share a cell, separated by spaces.
            toks: list[str] = []
            for c in cells:
                parts = c.split()
                if parts and all(_FREQ_RE.match(p) for p in parts):
                    toks += parts
                else:
                    toks.append(c)
            freqs, ctl, words, nums = [], [], [], []
            for t in toks:
                m = _FREQ_RE.match(t)
                if m:
                    hz = round(float(m.group(1)) * 1e6)
                    if _okfreq(hz):
                        freqs.append(hz)
                        if m.group(2):
                            ctl.append(hz)
                        continue
                m = _NUM_RE.match(t)
                if m and not freqs:
                    nums.append(int(m.group(1)))
                    continue
                m = _ID_RE.match(t)
                if m and not freqs:
                    nums += [int(m.group(1)), int(m.group(2))]
                    continue
                if not freqs:
                    words.append(t)
            if not freqs:
                continue                                  # a header or a note
            if not nums:
                if cur is None:
                    problems.append(f"line {lineno}: frequencies without a site")
                    continue
                cur.freqs += [f for f in freqs if f not in cur.freqs]
                cur.control += [f for f in ctl if f not in cur.control]
                continue
            rfss, site = (nums[0], nums[1]) if len(nums) >= 2 else (None, nums[0])
            cur = Site(site, rfss, _text(words[0]) if words else "", _text(words[1]) if len(words) > 1 else "",
                       system, sysid, freqs, ctl)
            found.append(cur)
        if replace and system:
            self.sites = [s for s in self.sites if s.system != system]
        for s in found:
            if len(self.sites) >= MAX_SITES:
                problems.append(f"more than {MAX_SITES} sites; the rest were skipped")
                break
            self.sites = [x for x in self.sites if not (x.system == s.system and x.rfss == s.rfss
                                                         and x.site == s.site)]
            self.sites.append(s)
        return len(found), problems[:50]


def make_lookup(config_fn: Callable) -> Callable[[str, Any], Optional[dict]]:
    """The function behind PluginHost.lookup(): the user's talkgroups and sites (any thread)."""
    def lookup(kind: str, key: Any) -> Optional[dict]:
        cfg = config_fn()
        if kind == "talkgroup":
            try:
                t = cfg.talkgroups.get(int(key))
            except (TypeError, ValueError):
                return None
            if t is None or t.unknown:
                return None
            return {"name": t.name, "tag": t.tag, "category": t.category, "priority": t.priority,
                    "lockout": t.lockout, "encrypted": t.encrypted}
        if kind == "site":
            try:
                sysid, rfss, site = key
                found = cfg.sites.lookup(None if sysid is None else int(sysid),
                                         None if rfss is None else int(rfss), int(site))
            except (TypeError, ValueError):
                return None
            if found is None:
                return None
            return {"name": found.name, "county": found.county, "system": found.system}
        return None
    return lookup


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
        prio = tg.priority if tg is not None else 5
        usable = [i for i, eng in enumerate(engines)
                  if eng.running and eng.sample_rate > 0 and not (tg is not None and tg.receiver
                                                                  and tg.receiver != i + 1)]
        cands = [i for i in usable if abs(freq - engines[i].center) <= engines[i].sample_rate * 0.45]
        # Receivers covering it already; those that keep their tuning first.
        cands.sort(key=lambda i: bool(getattr(engines[i], "follow_tune", False)))
        if not cands:
            # A receiver set to follow trunked voice calls retunes: an idle one, or one whose calls all
            # matter less than this one (they end).
            tuners = [i for i in usable if getattr(engines[i], "follow_tune", False)]
            if not tuners:
                return refuse(f"Not following {req['label']} at {freq / 1e6:.4f} MHz: no receiver covers it "
                              "(set an extra receiver to follow trunked voice calls)")
            load = {i: [(f, a) for f, a in self.active.items() if a["engine"] == i] for i in tuners}
            idle = [i for i in tuners if not load[i]]
            if idle:
                idx = idle[0]
            else:
                loser = [i for i in tuners if all(a["priority"] > prio for _, a in load[i])]
                if not loser:
                    return refuse("")                # every voice receiver has a call that matters as much
                idx = max(loser, key=lambda i: min(a["priority"] for _, a in load[i]))
                for f, _ in load[idx]:
                    self.active.pop(f, None)
                    engines[idx].follow_end(f)
                    self.plugins.follow_ended(f)
            return self._go(req, tg, ts, engines, idx, prio)
        idx = cands[0]
        busy = [(f, a) for f, a in self.active.items() if a["engine"] == idx]
        if len(busy) >= ts.max_follows:
            worst_id, worst = max(busy, key=lambda fa: (fa[1]["priority"], -fa[1]["start"]))
            if worst["priority"] <= prio:
                return refuse("")                    # everything running matters as much or more
            self.active.pop(worst_id, None)
            engines[idx].follow_end(worst_id)
            self.plugins.follow_ended(worst_id)
        self._go(req, tg, ts, engines, idx, prio)

    def _go(self, req: dict, tg, ts: "TrunkSettings", engines: list, idx: int, prio: int) -> None:
        from .config import ChannelConfig
        fid, freq = req["id"], req["frequency"]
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
