"""Trunking (#18-#22): talkgroup and site lists, system configurations, following voice grants.

Trunking decoder plugins (P25, NXDN, DMR Tier III) ask to follow a voice grant with
`host.follow(..., talkgroup=..., system=...)`. The `FollowRouter` (run by the GUI or
headless mode on its own thread) decides what happens using the talkgroup list of
the call's system configuration (see TrunkLibrary; the user edits them in the
plugin's settings):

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
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any, Callable, Iterable, Optional

MAX_TALKGROUPS = 20_000            # in one talkgroup list
MAX_TOTAL_TALKGROUPS = 100_000     # in all of them
MAX_LISTS = 100                    # talkgroup lists, site lists and system configurations (each)
MAX_CSV_BYTES = 8 * 1024 * 1024
MAX_PLAN = 1024                    # channels in a site's channel plan
MAX_CHANNEL_NUMBER = 4095
_FORMULA = ("=", "+", "-", "@", "\t", "\r")


def _text(v, n: int = 64) -> str:
    return "".join(c for c in str(v if v is not None else "") if c.isprintable())[:n].strip()


def _cell(v: Any) -> str:
    """Text for a CSV cell that a spreadsheet won't run as a formula (numbers stay as they are)."""
    s = "" if v is None else str(v)
    if s.startswith(_FORMULA):
        try:
            float(s)
        except ValueError:
            return "'" + s
    return s


def _uncell(v: str) -> str:
    """Undo _cell: a quote put before a formula character on export."""
    return v[1:] if v.startswith("'") and v[1:2] in _FORMULA else v


def _new_id() -> str:
    return uuid.uuid4().hex[:10]


new_id = _new_id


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
            return _uncell(row[i].strip()) if i is not None and i < len(row) else ""

        def yes(v: str) -> bool:
            return v.strip().lower() in ("1", "y", "yes", "true", "x", "on")
        c_enc = col("encrypted") if has_head else None
        c_rx = col("receiver") if has_head else None
        c_dev = col("output device", "audio device") if has_head else None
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
            if c_enc is not None:
                t.encrypted = yes(cell(row, c_enc))
            if c_rx is not None:
                rv = cell(row, c_rx).lower()
                t.receiver = int(rv) if rv.isdigit() and 1 <= int(rv) <= 8 else 0
            if c_dev is not None:
                t.audio_device = _text(cell(row, c_dev), 256)
            if c_cat is not None and cell(row, c_cat):
                t.category = _text(cell(row, c_cat))
            elif category:
                t.category = category
            t.unknown = False
            self.by_tg[tg] = t
            n += 1
        return n, problems[:50]

    @staticmethod
    def export_csv(groups: Iterable[Talkgroup]) -> str:
        """Talkgroups as CSV, in the columns import_csv reads back."""
        out = io.StringIO()
        w = csv.writer(out, lineterminator="\n")
        w.writerow(TALKGROUP_CSV)

        def when(t: float) -> str:
            return datetime.fromtimestamp(t).isoformat(sep=" ", timespec="seconds") if t else ""
        for t in groups:
            w.writerow([t.tg, f"{t.tg:X}", _cell(t.name), _cell(t.tag), _cell(t.category), t.priority,
                        "yes" if t.record else "", "yes" if t.alert else "", "yes" if t.lockout else "",
                        "yes" if t.encrypted else "", t.receiver or "", _cell(t.audio_device),
                        t.count or "", when(t.first_seen), when(t.last_seen)])
        return out.getvalue()


TALKGROUP_CSV = ("Decimal", "Hex", "Alpha Tag", "Tag", "Category", "Priority", "Record", "Alert", "Lockout",
                 "Encrypted", "Receiver", "Output device", "Heard", "First heard", "Last heard")


def head_cells(head: list[str]) -> list[str]:
    return [h for h in head if h]


# ---------------------------------------------------------------------------- sites (RadioReference)

MAX_SITES = 2000
SITE_CSV = ("System", "System ID", "RFSS", "Site", "Name", "County", "Control channels", "Frequencies")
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
    # Numbered channels [[number, Hz], ...]: systems whose control channel sends channel numbers
    # (NXDN Type-C) need them; P25 sends frequencies and leaves this empty.
    plan: list = None

    def __post_init__(self):
        self.freqs = list(self.freqs or [])
        self.control = list(self.control or [])
        self.plan = [[int(n), float(f)] for n, f in (self.plan or [])]

    @classmethod
    def from_dict(cls, d: Any) -> Optional["Site"]:
        if not isinstance(d, dict):
            return None
        site = _int(d.get("site"), -1, -1, 9999)
        if site < 0:
            return None
        rfss = d.get("rfss")
        sysid = d.get("sysid")
        freqs = [float(f) for f in _list(d.get("freqs"))[:MAX_PLAN] if _okfreq(f)]
        control = [float(f) for f in _list(d.get("control"))[:16] if _okfreq(f)]
        plan, seen = [], set()
        for item in _list(d.get("plan"))[:MAX_PLAN]:
            try:
                n, f = item
                n = int(n)
            except (TypeError, ValueError):
                continue
            if 0 <= n <= MAX_CHANNEL_NUMBER and n not in seen and _okfreq(f):
                plan.append([n, float(f)])
                seen.add(n)
        return cls(site, None if rfss is None else _int(rfss, 0, 0, 255), _text(d.get("name", "")),
                   _text(d.get("county", "")), _text(d.get("system", "")),
                   None if sysid is None else _int(sysid, 0, 0, 0xFFF), freqs, control, plan)

    def to_dict(self) -> dict:
        return asdict(self)

    def copy(self) -> "Site":
        return Site(self.site, self.rfss, self.name, self.county, self.system, self.sysid, list(self.freqs),
                    list(self.control), [list(x) for x in self.plan])

    def label(self) -> str:
        num = f"{self.rfss}-{self.site}" if self.rfss is not None else str(self.site)
        return f"{self.system + ' ' if self.system else ''}{num} {self.name}".strip()

    def channels(self) -> dict[int, float]:
        """{channel number: Hz} of the channel plan."""
        return {int(n): float(f) for n, f in self.plan}

    def number_channels(self, first: int = 1) -> None:
        """Number the frequencies in the order they are listed (from `first`; a system's own numbers may differ)."""
        self.plan = [[first + i, f] for i, f in enumerate(self.freqs) if first + i <= MAX_CHANNEL_NUMBER]

    def matches_frequency(self, freq: float, tol: float = 500.0) -> bool:
        return any(abs(f - freq) < tol for f in self.control + self.freqs + [f for _, f in self.plan])


def _list(v) -> list:
    return v if isinstance(v, list) else []


_PLAN_FREQ = re.compile(r"^(\d{2,4}\.\d{1,7})([ca]?)$", re.I)
_PLAN_ITEM = re.compile(r"^(\d{1,4})(?:-(\d{1,4}))?=(\d{2,4}(?:\.\d{1,7})?)([ca]?)(?:/(\d{1,3}(?:\.\d{1,4})?))?$", re.I)


def parse_channel_plan(text: str, first: int = 1) -> tuple[list, list, list[str]]:
    """A channel plan typed or pasted: ([[number, Hz], ...], control channels in Hz, parts not understood).

    Takes the frequencies RadioReference lists for a site, copied as they are (tab, space, comma or line
    separated, e.g. "453.400c 452.4375 453.125"): they are numbered in the order given from `first`, and
    a "c" (or "a", alternate) marks a control channel. Also takes numbered channels, "5=451.0125", and
    ranges, "1-40=451.0125/6.25" (channel 1 at 451.0125 MHz, each next one 6.25 kHz higher).
    """
    plan: dict[int, float] = {}
    control: list[float] = []
    bad: list[str] = []
    n = first
    tokens = [t for t in re.split(r"[\s,;]+", re.sub(r"\s*([=/-])\s*", r"\1", str(text or ""))) if t]
    for tok in tokens:
        m = _PLAN_FREQ.match(tok)
        if m:
            hz = round(float(m.group(1)) * 1e6)
            if not _okfreq(hz) or n > MAX_CHANNEL_NUMBER:
                bad.append(tok)
                continue
            while n in plan and n < MAX_CHANNEL_NUMBER:
                n += 1
            plan[n] = float(hz)
            if m.group(2):
                control.append(float(hz))
            n += 1
            continue
        m = _PLAN_ITEM.match(tok)
        if not m:
            bad.append(tok)
            continue
        a, b = int(m.group(1)), int(m.group(2) or m.group(1))
        f0, step = float(m.group(3)) * 1e6, float(m.group(5) or 0) * 1e3
        if b < a or b > MAX_CHANNEL_NUMBER or not _okfreq(f0) or (b > a and step <= 0) or b - a >= MAX_PLAN:
            bad.append(tok)
            continue
        for ch in range(a, b + 1):
            plan[ch] = float(round(f0 + (ch - a) * step))
        if m.group(4) and a == b:
            control.append(float(round(f0)))
    items = sorted(plan.items())[:MAX_PLAN]
    return [[k, v] for k, v in items], control, bad


def channel_plan_text(site: "Site") -> str:
    """The channel plan as text parse_channel_plan reads back: '1=453.40000c, 2=452.43750'."""
    ctl = set(site.control)
    return ", ".join(f"{n}={f / 1e6:.5f}{'c' if f in ctl else ''}" for n, f in site.plan)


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
        """The site with this control channel, or else the first with this frequency."""
        for s in self.sites:
            if any(abs(f - freq) < 500 for f in s.control):
                return s
        for s in self.sites:
            if s.matches_frequency(freq):
                return s
        return None

    def copy(self) -> "SiteDB":
        return SiteDB([s.copy() for s in self.sites])

    @staticmethod
    def export_csv(sites: Iterable[Site], numbered: bool = False) -> str:
        """Sites as CSV, in the columns import_csv reads back (numbered: with the channel plan)."""
        out = io.StringIO()
        w = csv.writer(out, lineterminator="\n")
        w.writerow(SITE_CSV + (("Channel plan",) if numbered else ()))
        for x in sites:
            ctl = set(x.control)
            row = [_cell(x.system), "" if x.sysid is None else f"{x.sysid:03X}", "" if x.rfss is None else x.rfss,
                   x.site, _cell(x.name), _cell(x.county), " ".join(f"{f / 1e6:.5f}" for f in x.control),
                   " ".join(f"{f / 1e6:.5f}{'c' if f in ctl else ''}" for f in x.freqs)]
            if numbered:
                row.append(channel_plan_text(x))
            w.writerow(row)
        return out.getvalue()

    def import_csv(self, text: str) -> tuple[int, list[str]]:
        """Sites from a CSV written by export_csv (a header row naming the columns). Returns (count, problems)."""
        if len(text) > MAX_CSV_BYTES:
            return 0, ["text too large"]
        rows = [r for r in csv.reader(io.StringIO(text)) if any(c.strip() for c in r)]
        if not rows:
            return 0, ["empty file"]
        head = [h.strip().lower() for h in rows[0]]

        def col(name: str) -> Optional[int]:
            return head.index(name) if name in head else None
        cols = {k: col(k) for k in ("system", "system id", "rfss", "site", "name", "county", "control channels",
                                    "frequencies", "channel plan")}
        if cols["site"] is None:
            return 0, ["no Site column"]
        problems: list[str] = []
        n = 0
        for lineno, row in enumerate(rows[1:], start=2):
            def cell(k: str) -> str:
                i = cols[k]
                return _uncell(row[i].strip()) if i is not None and i < len(row) else ""
            try:
                site = int(cell("site"))
                rfss = int(cell("rfss")) if cell("rfss") else None
                sysid = int(cell("system id"), 16) if cell("system id") else None
                if not 0 <= site <= 9999 or (rfss is not None and not 0 <= rfss <= 255) or \
                        (sysid is not None and not 0 <= sysid <= 0xFFF):
                    raise ValueError
            except ValueError:
                problems.append(f"line {lineno}: no site number")
                continue
            freqs, ctl = [], []
            for tok in cell("frequencies").replace(",", " ").split():
                m = _PLAN_FREQ.match(tok)
                if m and _okfreq(float(m.group(1)) * 1e6):
                    hz = float(round(float(m.group(1)) * 1e6))
                    freqs.append(hz)
                    if m.group(2):
                        ctl.append(hz)
            for tok in cell("control channels").replace(",", " ").split():
                m = _PLAN_FREQ.match(tok)
                if m and _okfreq(float(m.group(1)) * 1e6):
                    hz = float(round(float(m.group(1)) * 1e6))
                    if hz not in ctl:
                        ctl.append(hz)
            plan, pctl, _bad = parse_channel_plan(cell("channel plan"))
            ctl += [f for f in pctl if f not in ctl]
            x = Site(site, rfss, _text(cell("name")), _text(cell("county")), _text(cell("system")), sysid,
                     freqs[:MAX_PLAN], ctl[:16], plan)
            if not x.freqs:
                x.freqs = [f for _, f in plan]
            if len(self.sites) >= MAX_SITES:
                problems.append(f"more than {MAX_SITES} sites; the rest were skipped")
                break
            self.sites = [s for s in self.sites if not (s.system == x.system and s.rfss == x.rfss
                                                         and s.site == x.site)]
            self.sites.append(x)
            n += 1
        return n, problems[:50]

    def import_any(self, text: str, system: str = "", sysid: Optional[int] = None, numbered: bool = False,
                   first: int = 1, name: str = "", site: Optional[int] = None) -> tuple[int, list[str]]:
        """Pasted or loaded text: a CSV this program wrote, a RadioReference site table, or (numbered) just
        a site's frequencies or channel plan, which becomes one site called `name`."""
        lines = [ln for ln in str(text or "").splitlines() if ln.strip()]
        if lines and {"site", "name"} <= {h.strip().lower() for h in next(csv.reader([lines[0]]))}:
            return self.import_csv(text)
        trial = SiteDB()
        n, problems = trial.import_text(text, system, sysid, replace=False)
        if n and not (numbered and "=" in text):
            if numbered:
                for x in trial.sites:
                    x.number_channels(first)
            if system:
                self.sites = [s for s in self.sites if s.system != _text(system)]
            for x in trial.sites:
                self._put(x)
            return n, problems
        if not numbered:
            return n, problems
        plan, ctl, bad = parse_channel_plan(text, first)
        if not plan:
            return 0, [f"not a frequency: {b}" for b in bad[:20]] or ["no frequencies found"]
        x = Site(site if site is not None else 0, None, _text(name), "", _text(system), sysid,
                 [f for _, f in plan], ctl[:16], plan)
        self._put(x)
        return 1, [f"not understood: {b}" for b in bad[:50]]

    def _put(self, x: Site) -> None:
        """Add a site, replacing the one of the same system and number (unnamed number-0 sites by name)."""
        def same(s: Site) -> bool:
            if s.system != x.system or s.rfss != x.rfss or s.site != x.site:
                return False
            return x.site != 0 or s.name == x.name
        self.sites = [s for s in self.sites if not same(s)]
        if len(self.sites) < MAX_SITES:
            self.sites.append(x)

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


# ---------------------------------------------------------------------------- system configurations

PROTOCOL_NAMES = {"p25": "P25", "nxdn": "NXDN", "dmr": "DMR"}


@dataclass
class TalkgroupList:
    """A named list of talkgroups, e.g. one system's talkgroups from RadioReference."""

    name: str
    plugin: str                                   # the plugin whose settings show it (p25, nxdn, dmr)
    groups: TalkgroupDB = field(default_factory=TalkgroupDB)
    id: str = field(default_factory=_new_id)

    def copy(self) -> "TalkgroupList":
        from dataclasses import replace
        return TalkgroupList(self.name, self.plugin,
                             TalkgroupDB([replace(t) for t in self.groups.by_tg.values()]), self.id)


@dataclass
class SiteList:
    """A named list of sites (P25) or of sites' channel plans (NXDN)."""

    name: str
    plugin: str
    sites: SiteDB = field(default_factory=SiteDB)
    id: str = field(default_factory=_new_id)

    def copy(self) -> "SiteList":
        return SiteList(self.name, self.plugin, self.sites.copy(), self.id)


@dataclass
class TrunkSystem:
    """A system configuration: the talkgroup list and site list (channel plans) used for one system."""

    name: str
    plugin: str
    talkgroups: str = ""                          # TalkgroupList.id ("" none)
    sites: str = ""                               # SiteList.id ("" none)
    enabled: bool = True
    id: str = field(default_factory=_new_id)


def _ident(v: Any) -> str:
    t = str(v or "")
    return t if re.fullmatch(r"[0-9a-zA-Z_-]{1,32}", t) else _new_id()


def _plugin_id(v: Any) -> str:
    t = str(v or "")
    return t if re.fullmatch(r"[a-z0-9_]{1,40}", t) else ""


class TrunkLibrary:
    """Every trunking plugin's talkgroup lists, site lists and system configurations.

    A system configuration picks one talkgroup list and one site list. A plugin uses its enabled
    configurations: each control channel belongs to the one whose sites have its frequency or
    system ID (or else the first), and its talkgroups' names, priorities and lock-outs, and its
    channel plans, come from that configuration's lists.
    """

    def __init__(self, talkgroup_lists: Optional[list] = None, site_lists: Optional[list] = None,
                 systems: Optional[list] = None):
        self.talkgroup_lists: list[TalkgroupList] = list(talkgroup_lists or [])
        self.site_lists: list[SiteList] = list(site_lists or [])
        self.systems: list[TrunkSystem] = list(systems or [])

    # ------------------------------------------------------------ storage
    def to_dict(self) -> dict:
        return {"talkgroup_lists": [{"id": x.id, "name": x.name, "plugin": x.plugin, "talkgroups": x.groups.to_list()}
                                    for x in self.talkgroup_lists],
                "site_lists": [{"id": x.id, "name": x.name, "plugin": x.plugin, "sites": x.sites.to_list()}
                               for x in self.site_lists],
                "systems": [asdict(x) for x in self.systems]}

    @classmethod
    def from_dict(cls, d: Any, warn: Callable[[str], None] = lambda s: None) -> "TrunkLibrary":
        lib = cls()
        if not isinstance(d, dict):
            return lib
        seen: set[str] = set()

        def uid(v) -> str:
            i = _ident(v)
            while i in seen:
                i = _new_id()
            seen.add(i)
            return i
        total = 0
        for x in _list(d.get("talkgroup_lists"))[:MAX_LISTS]:
            if not isinstance(x, dict) or not _plugin_id(x.get("plugin")):
                continue
            db = TalkgroupDB.from_list(x.get("talkgroups"), warn)
            if total + len(db.by_tg) > MAX_TOTAL_TALKGROUPS:
                warn(f"more than {MAX_TOTAL_TALKGROUPS} talkgroups in all; some lists were not loaded")
                break
            total += len(db.by_tg)
            lib.talkgroup_lists.append(TalkgroupList(_text(x.get("name")) or "Talkgroups", _plugin_id(x.get("plugin")),
                                                     db, uid(x.get("id"))))
        for x in _list(d.get("site_lists"))[:MAX_LISTS]:
            if not isinstance(x, dict) or not _plugin_id(x.get("plugin")):
                continue
            lib.site_lists.append(SiteList(_text(x.get("name")) or "Sites", _plugin_id(x.get("plugin")),
                                           SiteDB.from_list(x.get("sites")), uid(x.get("id"))))
        tl = {x.id for x in lib.talkgroup_lists}
        sl = {x.id for x in lib.site_lists}
        for x in _list(d.get("systems"))[:MAX_LISTS]:
            if not isinstance(x, dict) or not _plugin_id(x.get("plugin")):
                continue
            t, st = str(x.get("talkgroups") or ""), str(x.get("sites") or "")
            lib.systems.append(TrunkSystem(_text(x.get("name")) or "System", _plugin_id(x.get("plugin")),
                                           t if t in tl else "", st if st in sl else "",
                                           x.get("enabled") is not False, uid(x.get("id"))))
        return lib

    @classmethod
    def migrate(cls, talkgroups: Any, sites: Any, plugin: str = "p25",
                warn: Callable[[str], None] = lambda s: None) -> "TrunkLibrary":
        """Profiles from before system configurations: one talkgroup list and site list for everything."""
        lib = cls()
        db = TalkgroupDB.from_list(talkgroups, warn)
        sdb = SiteDB.from_list(sites)
        if not db.by_tg and not sdb.sites:
            return lib
        tl = TalkgroupList("Talkgroups", plugin, db)
        lib.talkgroup_lists.append(tl)
        names = list(dict.fromkeys(x.system for x in sdb.sites)) or [""]
        for name in names:
            sl = SiteList(name or "Sites", plugin, SiteDB([x for x in sdb.sites if x.system == name]))
            if sl.sites.sites:
                lib.site_lists.append(sl)
            lib.systems.append(TrunkSystem(name or "My system", plugin, tl.id, sl.id if sl.sites.sites else ""))
        return lib

    @classmethod
    def single(cls, plugin: str, groups: Iterable[Talkgroup] = (), sites: Iterable[Site] = (),
               name: str = "System") -> "TrunkLibrary":
        """One system configuration with one talkgroup list and one site list (scripts and tests)."""
        lib = cls()
        tl = lib.add_talkgroup_list(name, plugin)
        tl.groups.by_tg.update({t.tg: t for t in groups})
        sl = lib.add_site_list(name, plugin)
        sl.sites.sites.extend(sites)
        lib.add_system(name, plugin, tl.id, sl.id)
        return lib

    def copy(self) -> "TrunkLibrary":
        return TrunkLibrary([x.copy() for x in self.talkgroup_lists], [x.copy() for x in self.site_lists],
                            [TrunkSystem(x.name, x.plugin, x.talkgroups, x.sites, x.enabled, x.id)
                             for x in self.systems])

    # ------------------------------------------------------------ finding
    def talkgroup_list(self, lid: str) -> Optional[TalkgroupList]:
        return next((x for x in self.talkgroup_lists if x.id == lid), None)

    def site_list(self, lid: str) -> Optional[SiteList]:
        return next((x for x in self.site_lists if x.id == lid), None)

    def system(self, sid: Any) -> Optional[TrunkSystem]:
        return next((x for x in self.systems if x.id == sid), None) if isinstance(sid, str) and sid else None

    def systems_of(self, plugin: str, enabled_only: bool = False) -> list[TrunkSystem]:
        return [x for x in self.systems if x.plugin == plugin and (x.enabled or not enabled_only)]

    def talkgroup_lists_of(self, plugin: str) -> list[TalkgroupList]:
        return [x for x in self.talkgroup_lists if x.plugin == plugin]

    def site_lists_of(self, plugin: str) -> list[SiteList]:
        return [x for x in self.site_lists if x.plugin == plugin]

    def talkgroups_for(self, sysconf: Optional[TrunkSystem]) -> Optional[TalkgroupDB]:
        x = self.talkgroup_list(sysconf.talkgroups) if sysconf is not None else None
        return x.groups if x is not None else None

    def sites_for(self, sysconf: Optional[TrunkSystem]) -> list[Site]:
        x = self.site_list(sysconf.sites) if sysconf is not None else None
        return x.sites.sites if x is not None else []

    def resolve(self, plugin: str, system: Any = None, frequency: Optional[float] = None,
                sysid: Optional[int] = None, rfss: Optional[int] = None, site: Optional[int] = None,
                ) -> Optional[TrunkSystem]:
        """The plugin's enabled configuration a control channel belongs to: the one named, or the one
        whose sites have its system ID and site or its frequency, or else the first."""
        named = self.system(system)
        if named is not None and named.plugin == plugin and named.enabled:
            return named
        enabled = self.systems_of(plugin, enabled_only=True)
        best, best_score = None, 0
        for conf in enabled:
            for x in self.sites_for(conf):
                score = 0
                if sysid is not None and x.sysid is not None:
                    if x.sysid != sysid:
                        continue
                    score += 4
                    if site is not None and x.site == site and (rfss is None or x.rfss in (None, rfss)):
                        score += 2
                if frequency and x.matches_frequency(frequency):
                    score += 3
                if score > best_score:
                    best, best_score = conf, score
        return best or (enabled[0] if enabled else None)

    def find_talkgroup(self, plugin: str, tg: int, system: Any = None) -> Optional[Talkgroup]:
        """A talkgroup in the named configuration's list, or else in any of the plugin's enabled ones."""
        named = self.system(system)
        if named is not None and named.plugin == plugin and named.enabled:
            db = self.talkgroups_for(named)
            return db.get(tg) if db is not None else None
        for conf in self.systems_of(plugin, enabled_only=True):
            db = self.talkgroups_for(conf)
            t = db.get(tg) if db is not None else None
            if t is not None:
                return t
        return None

    def find_site(self, plugin: str, system: Any = None, frequency: Optional[float] = None,
                  sysid: Optional[int] = None, rfss: Optional[int] = None,
                  site: Optional[int] = None) -> Optional[Site]:
        """A site of the named configuration (or of the plugin's enabled ones): by system ID, RFSS and site
        number, or by frequency (its control channel first)."""
        named = self.system(system)
        confs = [named] if named is not None and named.plugin == plugin and named.enabled else \
            self.systems_of(plugin, enabled_only=True)
        for conf in confs:
            db = SiteDB(self.sites_for(conf))
            hit = db.lookup(sysid, rfss, site) if site is not None else None
            if hit is None and frequency:
                hit = db.by_frequency(frequency)
            if hit is not None:
                return hit
        return None

    # ------------------------------------------------------------ changing
    def unique_name(self, items: Iterable, name: str, plugin: str) -> str:
        names = {x.name for x in items if x.plugin == plugin}
        base = _text(name) or "List"
        if base not in names:
            return base
        k = 2
        while f"{base} {k}" in names:
            k += 1
        return f"{base} {k}"

    def add_talkgroup_list(self, name: str, plugin: str) -> TalkgroupList:
        x = TalkgroupList(self.unique_name(self.talkgroup_lists, name, plugin), plugin)
        self.talkgroup_lists.append(x)
        return x

    def add_site_list(self, name: str, plugin: str) -> SiteList:
        x = SiteList(self.unique_name(self.site_lists, name, plugin), plugin)
        self.site_lists.append(x)
        return x

    def add_system(self, name: str, plugin: str, talkgroups: str = "", sites: str = "") -> TrunkSystem:
        x = TrunkSystem(self.unique_name(self.systems, name, plugin), plugin, talkgroups, sites)
        self.systems.append(x)
        return x

    def remove_talkgroup_list(self, lid: str) -> None:
        self.talkgroup_lists = [x for x in self.talkgroup_lists if x.id != lid]
        for x in self.systems:
            if x.talkgroups == lid:
                x.talkgroups = ""

    def remove_site_list(self, lid: str) -> None:
        self.site_lists = [x for x in self.site_lists if x.id != lid]
        for x in self.systems:
            if x.sites == lid:
                x.sites = ""

    def unknown_target(self, plugin: str, system: Any = None) -> Optional[TalkgroupDB]:
        """The talkgroup list that new (unknown) talkgroups of a call go into. A plugin without any
        configuration yet gets one, so the talkgroups it hears are listed; disabled ones are left alone."""
        conf = self.resolve(plugin, system)
        if conf is None:
            if self.systems_of(plugin) or len(self.systems) >= MAX_LISTS or \
                    len(self.talkgroup_lists) >= MAX_LISTS:
                return None
            name = f"{PROTOCOL_NAMES.get(plugin, plugin)} talkgroups"
            tl = self.add_talkgroup_list(name, plugin)
            conf = self.add_system(f"{PROTOCOL_NAMES.get(plugin, plugin)} system", plugin, tl.id)
        db = self.talkgroups_for(conf)
        if db is None and len(self.talkgroup_lists) < MAX_LISTS:
            tl = self.add_talkgroup_list(conf.name, plugin)
            conf.talkgroups = tl.id
            db = tl.groups
        return db

    def keep_counts(self, live: "TrunkLibrary") -> None:
        """After editing a copy: keep the calls `live` counted meanwhile (heard, last heard)."""
        for x in self.talkgroup_lists:
            other = live.talkgroup_list(x.id)
            if other is None:
                continue
            for tg, t in other.groups.by_tg.items():
                mine = x.groups.by_tg.get(tg)
                if mine is not None:
                    mine.count = max(mine.count, t.count)
                    mine.last_seen = max(mine.last_seen, t.last_seen)
                    mine.first_seen = mine.first_seen or t.first_seen


def _int_or_none(v: Any) -> Optional[int]:
    if v is None or isinstance(v, bool):
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def make_lookup(config_fn: Callable) -> Callable[..., Optional[dict]]:
    """The function behind PluginHost.lookup(): a plugin's talkgroups, sites and system (any thread).

    lookup(kind, key, plugin) with kind:
      "system": key {"frequency", "sysid", "rfss", "site"} -> {"id", "name"} of the configuration a
        control channel belongs to;
      "talkgroup": key = number, or {"tg", "system"} -> {"name", "tag", "category", "priority", "lockout",
        "encrypted"};
      "site": key = (system ID, RFSS, site), or {"system", "frequency", "sysid", "rfss", "site"} ->
        {"name", "county", "system", "site", "rfss", "control", "channels"} (channels: {number: Hz}).
    """
    def lookup(kind: str, key: Any, plugin: str = "p25") -> Optional[dict]:
        lib: TrunkLibrary = config_fn().trunk_systems
        if kind == "system":
            k = key if isinstance(key, dict) else {}
            freq = k.get("frequency")
            try:
                freq = float(freq) if freq is not None else None
            except (TypeError, ValueError):
                freq = None
            conf = lib.resolve(plugin, k.get("system"), freq, _int_or_none(k.get("sysid")),
                               _int_or_none(k.get("rfss")), _int_or_none(k.get("site")))
            return {"id": conf.id, "name": conf.name} if conf is not None else None
        if kind == "talkgroup":
            tg, system = (key.get("tg"), key.get("system")) if isinstance(key, dict) else (key, None)
            tg = _int_or_none(tg)
            if tg is None:
                return None
            t = lib.find_talkgroup(plugin, tg, system)
            if t is None or t.unknown:
                return None
            return {"name": t.name, "tag": t.tag, "category": t.category, "priority": t.priority,
                    "lockout": t.lockout, "encrypted": t.encrypted}
        if kind == "site":
            if isinstance(key, dict):
                freq = key.get("frequency")
                try:
                    freq = float(freq) if freq is not None else None
                except (TypeError, ValueError):
                    freq = None
                found = lib.find_site(plugin, key.get("system"), freq, _int_or_none(key.get("sysid")),
                                      _int_or_none(key.get("rfss")), _int_or_none(key.get("site")))
            else:
                try:
                    sysid, rfss, site = key
                except (TypeError, ValueError):
                    return None
                site = _int_or_none(site)
                if site is None:
                    return None
                found = lib.find_site(plugin, None, None, _int_or_none(sysid), _int_or_none(rfss), site)
            if found is None:
                return None
            return {"name": found.name, "county": found.county, "system": found.system, "site": found.site,
                    "rfss": found.rfss, "control": list(found.control), "channels": found.channels()}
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
        lib: TrunkLibrary = cfg.trunk_systems
        fid = req["id"]
        plugin, system, number = req.get("plugin", ""), req.get("system"), req.get("talkgroup")
        tg = None
        if number is not None:
            # The talkgroup in the list of the call's system configuration; new ones are added to it.
            known = lib.find_talkgroup(plugin, number, system)
            db = None if known is not None else (lib.unknown_target(plugin, system) if ts.log_unknown else None)
            if known is not None:
                tg = known
                tg.last_seen, tg.count = time.time(), tg.count + 1
                tg.first_seen = tg.first_seen or tg.last_seen
            elif db is not None:
                tg = db.seen(number, True)
        unknown = number is not None and (tg is None or tg.unknown)

        def refuse(why: str) -> None:
            self.refused += 1
            self.plugins.follow_ended(fid)
            if why:
                self.report(why)
        if not ts.follow:
            return refuse("")
        if tg is not None and tg.lockout:
            return refuse("")
        if unknown and not ts.follow_unknown:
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
        name = tg.label() if tg is not None and not tg.unknown else req["label"]
        unknown = req.get("talkgroup") is not None and (tg is None or tg.unknown)
        record = req.get("record") or (tg is not None and tg.record) or (unknown and ts.record_unknown)
        ch = ChannelConfig(name=name[:64], frequency=freq, mode=req["mode"], bandwidth=req["bandwidth"],
                           squelch_db=ts.follow_squelch_db, hang_time=0.3, hold_time=0.0, record=bool(record),
                           audio_device=(tg.audio_device if tg is not None and tg.audio_device
                                         else req.get("audio_device", "")),
                           alert=bool(tg is not None and tg.alert), decoders=list(req.get("decoders", ())),
                           deemphasis_us=0.0 if "dmr" in req.get("decoders", ()) else 750.0)
        engines[idx].follow_start(fid, ch, max(req.get("hold", ts.hold_s), ts.hold_s))
        self.active[fid] = {"engine": idx, "priority": prio, "start": time.time(),
                            "tg": req.get("talkgroup")}
