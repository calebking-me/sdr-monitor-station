"""SQLite activity and decode log (#42), the data behind the statistics dashboard (#41).

A thread subscribed to the event bus writes transmissions, decodes, alerts and
positions to `sdrscanner.sqlite` in the recordings folder (WAL mode, so readers
- the dashboard, the web API, your own queries - never block it). Queries
used by the dashboard and the API are here too, all parameterised.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS activity (
    id INTEGER PRIMARY KEY, start REAL NOT NULL, end REAL NOT NULL, channel_id TEXT, name TEXT,
    frequency REAL, mode TEXT, duration REAL, peak_db REAL, tone REAL, dcs TEXT, recording TEXT);
CREATE INDEX IF NOT EXISTS activity_start ON activity(start);
CREATE INDEX IF NOT EXISTS activity_channel ON activity(channel_id, start);
CREATE TABLE IF NOT EXISTS decodes (
    id INTEGER PRIMARY KEY, time REAL NOT NULL, plugin TEXT, channel TEXT, talkgroup TEXT, record TEXT);
CREATE INDEX IF NOT EXISTS decodes_time ON decodes(time);
CREATE INDEX IF NOT EXISTS decodes_plugin ON decodes(plugin, time);
CREATE TABLE IF NOT EXISTS alerts (id INTEGER PRIMARY KEY, time REAL NOT NULL, source TEXT, text TEXT);
CREATE TABLE IF NOT EXISTS positions (
    id INTEGER PRIMARY KEY, time REAL NOT NULL, plugin TEXT, ident TEXT, lat REAL, lon REAL, alt_m REAL,
    label TEXT, kind TEXT);
CREATE INDEX IF NOT EXISTS positions_ident ON positions(plugin, ident, time);
"""
MAX_TEXT = 4000


def _tg(record: dict) -> Optional[str]:
    """A talkgroup / destination in a decoder record, for per-talkgroup statistics."""
    for key in ("talkgroup", "to", "tg"):
        v = record.get(key)
        if v not in (None, ""):
            return str(v)[:32]
    return None


class DataLog:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(self.path), check_same_thread=False, isolation_level=None)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=NORMAL")
        self._db.executescript(SCHEMA)
        self._lock = threading.Lock()
        self._sub = None
        self._thread: Optional[threading.Thread] = None
        self.written = 0

    # ------------------------------------------------------------------ writing
    def attach(self, bus) -> None:
        self._sub = bus.subscribe(["activity", "decode", "alert", "position"], maxlen=10_000)
        self._thread = threading.Thread(target=self._run, name="datalog", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        sub = self._sub
        while sub is not None and not sub.closed:
            ev = sub.get(timeout=0.5)
            if ev is None:
                continue
            batch = [ev] + sub.drain()
            try:
                with self._lock:
                    self._db.execute("BEGIN")
                    for topic, p in batch:
                        self._write(topic, p)
                    self._db.execute("COMMIT")
                self.written += len(batch)
            except sqlite3.Error:
                try:
                    self._db.execute("ROLLBACK")
                except sqlite3.Error:
                    pass

    def _write(self, topic: str, p: dict) -> None:
        if topic == "activity":
            self._db.execute(
                "INSERT INTO activity(start,end,channel_id,name,frequency,mode,duration,peak_db,tone,dcs,recording)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (p.get("start"), p.get("end"), p.get("channel_id"), p.get("name"), p.get("frequency"), p.get("mode"),
                 p.get("duration"), p.get("peak_db"), p.get("tone"), p.get("dcs"), p.get("recording")))
        elif topic == "decode":
            rec = p.get("record") or {}
            text = json.dumps(rec, default=str)[:MAX_TEXT]
            self._db.execute("INSERT INTO decodes(time,plugin,channel,talkgroup,record) VALUES (?,?,?,?,?)",
                             (p.get("time"), p.get("plugin"), str(rec.get("channel", ""))[:64], _tg(rec), text))
        elif topic == "alert":
            self._db.execute("INSERT INTO alerts(time,source,text) VALUES (?,?,?)",
                             (p.get("time"), str(p.get("source", ""))[:64], str(p.get("text", ""))[:MAX_TEXT]))
        elif topic == "position":
            self._db.execute("INSERT INTO positions(time,plugin,ident,lat,lon,alt_m,label,kind) VALUES (?,?,?,?,?,?,?,?)",
                             (p.get("time"), p.get("plugin"), str(p.get("id", ""))[:64], p.get("lat"), p.get("lon"),
                              p.get("alt_m"), str(p.get("label", ""))[:200], str(p.get("kind", ""))[:32]))

    def flush(self, timeout: float = 5.0) -> None:
        """Wait until everything published so far is written (tests)."""
        end = time.time() + timeout
        while time.time() < end and self._sub is not None and self._sub._q:
            time.sleep(0.02)
        time.sleep(0.05)

    def close(self) -> None:
        if self._sub is not None:
            self._sub.close()
            self._sub = None
        if self._thread is not None:
            self._thread.join(timeout=3)
            self._thread = None
        with self._lock:
            self._db.close()

    def prune(self, days: float) -> int:
        """Delete rows older than `days` (0 = keep everything). Returns the number deleted."""
        if days <= 0:
            return 0
        cut = time.time() - days * 86400
        n = 0
        with self._lock:
            for table, col in (("activity", "start"), ("decodes", "time"), ("alerts", "time"),
                               ("positions", "time")):
                n += self._db.execute(f"DELETE FROM {table} WHERE {col} < ?", (cut,)).rowcount
        return n

    # ------------------------------------------------------------------ reading
    def _rows(self, sql: str, args: tuple = ()) -> list[tuple]:
        with self._lock:
            return list(self._db.execute(sql, args))

    def recent_activity(self, limit: int = 100) -> list[dict]:
        rows = self._rows("SELECT start,end,channel_id,name,frequency,mode,duration,peak_db,tone,dcs,recording "
                          "FROM activity ORDER BY start DESC LIMIT ?", (max(1, min(int(limit), 5000)),))
        keys = ("start", "end", "channel_id", "name", "frequency", "mode", "duration", "peak_db", "tone", "dcs",
                "recording")
        return [dict(zip(keys, r)) for r in rows]

    def recent_decodes(self, plugin: Optional[str] = None, limit: int = 100) -> list[dict]:
        limit = max(1, min(int(limit), 5000))
        if plugin:
            rows = self._rows("SELECT time,plugin,record FROM decodes WHERE plugin=? ORDER BY time DESC LIMIT ?",
                              (plugin, limit))
        else:
            rows = self._rows("SELECT time,plugin,record FROM decodes ORDER BY time DESC LIMIT ?", (limit,))
        out = []
        for t, pl, rec in rows:
            try:
                r = json.loads(rec)
            except (TypeError, ValueError):
                r = {}
            out.append({"time": t, "plugin": pl, "record": r})
        return out

    def heatmap(self, days: int = 7, now: Optional[float] = None, airtime: bool = False,
                channel_id: Optional[str] = None):
        """(days x 24) array of transmissions (or airtime seconds) per local day and hour, oldest day first."""
        import numpy as np
        from datetime import datetime, timedelta
        now = now or time.time()
        today = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0)
        first = today - timedelta(days=days - 1)
        sql = "SELECT start, duration FROM activity WHERE start >= ?"
        args: tuple = (first.timestamp(),)
        if channel_id:
            sql += " AND channel_id = ?"
            args += (channel_id,)
        grid = np.zeros((days, 24))
        for start, dur in self._rows(sql, args):
            dt = datetime.fromtimestamp(start)
            d = (dt.date() - first.date()).days
            if 0 <= d < days:
                grid[d, dt.hour] += (dur or 0.0) if airtime else 1
        return grid, [(first + timedelta(days=i)).strftime("%a %d") for i in range(days)]

    def per_channel(self, since: float) -> list[dict]:
        rows = self._rows("SELECT channel_id, name, COUNT(*), SUM(duration), MAX(end), MAX(peak_db) FROM activity "
                          "WHERE start >= ? GROUP BY channel_id ORDER BY COUNT(*) DESC", (since,))
        return [{"channel_id": c, "name": n, "count": k, "airtime": a or 0.0, "last": last, "peak_db": pk}
                for c, n, k, a, last, pk in rows]

    def per_talkgroup(self, since: float, limit: int = 50) -> list[dict]:
        rows = self._rows("SELECT plugin, talkgroup, COUNT(*), MAX(time) FROM decodes WHERE time >= ? AND "
                          "talkgroup IS NOT NULL GROUP BY plugin, talkgroup ORDER BY COUNT(*) DESC LIMIT ?",
                          (since, max(1, min(int(limit), 1000))))
        return [{"plugin": p, "talkgroup": tg, "count": k, "last": last} for p, tg, k, last in rows]
