"""Scheduling (#17): time-of-day rules that start/stop receiving, switch lists or scanning.

A rule is active on its days between `start` and `end` (local time; a window that
ends before it starts runs over midnight). The Scheduler reports *edges* - a rule
starting or ending - so the program acts at those moments only and never fights a
change the user makes by hand in between. When a rule ends, what it changed goes
back to how it was before it started.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from typing import Optional

ACTIONS = ("receive", "list", "scan")
DAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
MAX_RULES = 50
_TIME_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


@dataclass
class Rule:
    action: str = "receive"          # receive | list | scan
    start: str = "08:00"             # HH:MM local time
    end: str = "17:00"
    days: list[int] = field(default_factory=lambda: list(range(7)))   # 0 = Monday
    value: str = ""                  # list name for action "list"
    enabled: bool = True

    def minutes(self) -> tuple[int, int]:
        def m(t: str) -> int:
            h, mi = t.split(":")
            return int(h) * 60 + int(mi)
        return m(self.start), m(self.end)

    def active(self, now: datetime) -> bool:
        if not self.enabled:
            return False
        s, e = self.minutes()
        t = now.hour * 60 + now.minute
        if s == e:
            return False
        if s < e:
            return now.weekday() in self.days and s <= t < e
        # Over midnight: the part after midnight belongs to the previous day's rule.
        if t >= s:
            return now.weekday() in self.days
        return t < e and (now - timedelta(days=1)).weekday() in self.days

    def describe(self) -> str:
        days = "every day" if sorted(self.days) == list(range(7)) else \
            "weekdays" if sorted(self.days) == list(range(5)) else \
            "weekends" if sorted(self.days) == [5, 6] else ", ".join(DAY_NAMES[d] for d in sorted(self.days))
        what = {"receive": "receive", "scan": "scan", "list": f"monitor list '{self.value}'"}[self.action]
        return f"{what}, {self.start}-{self.end}, {days}"


def clean_rules(raw, warn=None) -> list[Rule]:
    out: list[Rule] = []
    if not isinstance(raw, list):
        return out
    for d in raw[:MAX_RULES]:
        if not isinstance(d, dict):
            continue
        r = Rule()
        action = str(d.get("action", "receive"))
        start, end = str(d.get("start", "")), str(d.get("end", ""))
        if action not in ACTIONS or not _TIME_RE.match(start) or not _TIME_RE.match(end):
            if warn:
                warn(f"invalid schedule rule {d!r} skipped")
            continue
        r.action, r.start, r.end = action, start, end
        days = d.get("days", list(range(7)))
        r.days = sorted({int(x) for x in days if isinstance(x, (int, float)) and not isinstance(x, bool)
                         and 0 <= int(x) <= 6}) if isinstance(days, list) else list(range(7))
        r.value = str(d.get("value", ""))[:64]
        r.enabled = bool(d.get("enabled", True))
        out.append(r)
    return out


class Scheduler:
    def __init__(self):
        self._active: set[int] = set()        # indexes of rules active at the last tick

    def tick(self, rules: list[Rule], now: Optional[datetime] = None) -> list[tuple[str, Rule]]:
        """[("start" | "end", rule), ...] since the last tick (ends first)."""
        now = now or datetime.now()
        active = {i for i, r in enumerate(rules) if r.active(now)}
        ends = [("end", rules[i]) for i in sorted(self._active - active) if i < len(rules)]
        starts = [("start", rules[i]) for i in sorted(active - self._active)]
        self._active = active
        return ends + starts

    def reset(self) -> None:
        self._active = set()


class ScheduleApplier:
    """Carries out scheduler edges against an application (GUI or headless) and undoes them."""

    def __init__(self, app):
        self.app = app                        # needs: running, start(), stop(), active_list(),
        self._saved: dict[str, object] = {}   # set_list(name), scanning(), set_scan(bool), message(text)

    def apply(self, edges: list[tuple[str, Rule]]) -> None:
        for edge, r in edges:
            key = r.action
            if edge == "start":
                if key == "receive":
                    self._saved.setdefault(key, self.app.running)
                    if not self.app.running:
                        self.app.start()
                elif key == "list":
                    self._saved.setdefault(key, self.app.active_list())
                    self.app.set_list(r.value)
                elif key == "scan":
                    self._saved.setdefault(key, self.app.scanning())
                    self.app.set_scan(True)
                self.app.message(f"Schedule: {r.describe()} - started")
            else:
                if key not in self._saved:
                    continue
                before = self._saved.pop(key)
                if key == "receive" and not before and self.app.running:
                    self.app.stop()
                elif key == "list":
                    self.app.set_list(str(before))
                elif key == "scan":
                    self.app.set_scan(bool(before))
                self.app.message(f"Schedule: {r.describe()} - ended")


def rules_to_dicts(rules: list[Rule]) -> list[dict]:
    return [asdict(r) for r in rules]
