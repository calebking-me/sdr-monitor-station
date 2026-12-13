"""Prometheus-style metrics (#42): counters fed from the event bus plus live gauges.

Served as text by the web API at /metrics (see webapi.py) - so Grafana & co. can
chart channel activity, decoder throughput and receiver health.
"""

from __future__ import annotations

import threading
from collections import defaultdict
from typing import Callable, Optional


def _label(v) -> str:
    s = str(v)[:100]
    return s.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


class Metrics:
    def __init__(self, gauges: Optional[Callable[[], dict]] = None):
        self._lock = threading.Lock()
        self.tx = defaultdict(int)            # (channel id, name) -> transmissions
        self.airtime = defaultdict(float)     # (channel id, name) -> seconds
        self.decodes = defaultdict(int)       # plugin -> records
        self.alerts = 0
        self.positions = 0
        self.gauges = gauges                  # () -> {"running": 1, "dsp_load": 0.3, "channel_rssi": {...}, ...}
        self._sub = None
        self._thread: Optional[threading.Thread] = None

    def attach(self, bus) -> None:
        self._sub = bus.subscribe(["activity", "decode", "alert", "position"], maxlen=10_000)
        self._thread = threading.Thread(target=self._run, name="metrics", daemon=True)
        self._thread.start()

    def close(self) -> None:
        if self._sub is not None:
            self._sub.close()
            self._sub = None

    def _run(self) -> None:
        sub = self._sub
        while sub is not None and not sub.closed:
            ev = sub.get(timeout=0.5)
            if ev is not None:
                self.observe(*ev)

    def observe(self, topic: str, p: dict) -> None:
        with self._lock:
            if topic == "activity":
                key = (str(p.get("channel_id", "")), str(p.get("name", "")))
                self.tx[key] += 1
                self.airtime[key] += float(p.get("duration") or 0.0)
            elif topic == "decode":
                self.decodes[str(p.get("plugin", ""))] += 1
            elif topic == "alert":
                self.alerts += 1
            elif topic == "position":
                self.positions += 1

    def render(self) -> str:
        out: list[str] = []

        def head(name: str, kind: str, text: str) -> None:
            out.append(f"# HELP {name} {text}")
            out.append(f"# TYPE {name} {kind}")

        with self._lock:
            head("sdrscanner_transmissions_total", "counter", "Transmissions heard per channel")
            for (cid, name), n in sorted(self.tx.items()):
                out.append(f'sdrscanner_transmissions_total{{channel="{_label(cid)}",name="{_label(name)}"}} {n}')
            head("sdrscanner_airtime_seconds_total", "counter", "Seconds of activity per channel")
            for (cid, name), s in sorted(self.airtime.items()):
                out.append(f'sdrscanner_airtime_seconds_total{{channel="{_label(cid)}",name="{_label(name)}"}} '
                           f'{s:.2f}')
            head("sdrscanner_decodes_total", "counter", "Decoder records per plugin")
            for pl, n in sorted(self.decodes.items()):
                out.append(f'sdrscanner_decodes_total{{plugin="{_label(pl)}"}} {n}')
            head("sdrscanner_alerts_total", "counter", "Alerts raised")
            out.append(f"sdrscanner_alerts_total {self.alerts}")
            head("sdrscanner_positions_total", "counter", "Position reports")
            out.append(f"sdrscanner_positions_total {self.positions}")
        g = {}
        if self.gauges is not None:
            try:
                g = self.gauges() or {}
            except Exception:
                g = {}
        for key, text in (("running", "1 while receiving"), ("dsp_load", "DSP load, fraction of real time"),
                          ("dropped", "IQ blocks dropped"), ("center_hz", "Tuned centre frequency")):
            if key in g:
                head(f"sdrscanner_{key}", "gauge", text)
                out.append(f"sdrscanner_{key} {float(g[key]):g}")
        for key, text in (("channel_rssi_db", "Channel level, dBFS"), ("channel_open", "1 while the squelch is open")):
            vals = g.get(key) or {}
            if vals:
                head(f"sdrscanner_{key}", "gauge", text)
                for cid, v in sorted(vals.items()):
                    out.append(f'sdrscanner_{key}{{channel="{_label(cid)}"}} {float(v):g}')
        return "\n".join(out) + "\n"
