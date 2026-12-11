"""ATIS decoder plugin.

Decodes ATIS (Automatic Transmitter Identification System, ETSI EN 300 698-1)
self-identification bursts — the 10-digit transmitter identity sent automatically
when a radio is keyed on European inland-waterway and some marine VHF channels.
The data link is maritime DSC (ITU-R M.493): 1200-baud FSK, tones 1300/2100 Hz.

It uses only the public plugin API, so it can be distributed on its own.
"""

from __future__ import annotations

import csv
import io
import time
import uuid
from datetime import datetime
from pathlib import Path

import numpy as np

from sdrscanner.plugins.api import (
    INPUT_DISCRIMINATOR, MARKS, ChannelBlock, Plugin, Setting, csv_safe, in_ranges, parse_ranges, spans,
)

from . import framer, receiver

MAX_BUFFER_S = 2.0            # decode what has accumulated at least this often
TAIL_S = 0.3                  # kept after a time-triggered decode, so a straddling burst survives
MIN_BURST_S = 0.18            # shorter than a telegram: not worth trying


class AtisPlugin(Plugin):
    id = "atis"
    name = "ATIS"
    description = ("Decodes ATIS transmitter-identification bursts (10-digit identity, ITU-R M.493 / "
                  "ETSI EN 300 698-1) on inland-waterway and marine VHF channels.")
    version = "1.0"
    author = "SDR Scanner"
    api_version = 2
    input = INPUT_DISCRIMINATOR
    modes = ("FM",)
    columns = (("time", "Time"), ("channel", "Channel"), ("identity", "ATIS identity"),
               ("mid", "MID"), ("country", "Country"), ("quality", "Quality"))
    settings = (
        Setting("damaged", "Uncertain telegrams", "choice", "show",
                choices=(("show", "Show (digits underlined)"), ("hide", "Hide")),
                help="A telegram whose error check did not match is shown with its doubtful digits underlined"),
        Setting("repeats", "Collapse repeats within (s)", "int", 30, minimum=0, maximum=600,
                help="The same identity heard again within this time updates its row instead of adding one"),
        Setting("only_mids", "Only these MIDs", "text", "",
                help="Comma-separated 3-digit MIDs or ranges (e.g. 211, 244-246); blank shows all"),
        Setting("csv", "Log to CSV", "bool", False),
        Setting("csv_folder", "CSV folder (blank: the plugin's data folder)", "text", ""),
    )

    def __init__(self, host):
        super().__init__(host)
        self._ch: dict[str, dict] = {}
        self._recent: dict[str, dict] = {}       # identity -> {key, time, count}
        self._read_settings()

    def _read_settings(self) -> None:
        self._hide_damaged = self.host.setting("damaged") == "hide"
        self._repeats = int(self.host.setting("repeats"))
        self._only = parse_ranges(self.host.setting("only_mids"))
        self._csv = bool(self.host.setting("csv"))
        self._csv_folder = str(self.host.setting("csv_folder")).strip()

    def settings_changed(self) -> None:
        self._read_settings()

    # ------------------------------------------------------------------ data in
    def process(self, block: ChannelBlock) -> None:
        st = self._ch.get(block.channel_id)
        if st is None:
            st = self._ch[block.channel_id] = {"buf": [], "n": 0, "carrier": False,
                                               "name": block.channel_name, "freq": block.frequency}
        st["name"], st["freq"] = block.channel_name, block.frequency
        st["buf"].append(np.asarray(block.samples, dtype=np.float32))
        st["n"] += len(block.samples)
        falling = st["carrier"] and not block.carrier
        st["carrier"] = bool(block.carrier)
        if falling:
            self._decode(block.channel_id, block.time, keep_tail=False)
        elif st["n"] >= MAX_BUFFER_S * block.rate:
            self._decode(block.channel_id, block.time, keep_tail=True)

    def channel_removed(self, channel_id: str) -> None:
        st = self._ch.get(channel_id)
        if st is not None:
            self._decode(channel_id, time.time(), keep_tail=False)
            self._ch.pop(channel_id, None)

    def _decode(self, cid: str, t: float, keep_tail: bool) -> None:
        st = self._ch.get(cid)
        if st is None or st["n"] == 0:
            return
        rate = 48_000
        x = np.concatenate(st["buf"]) if st["buf"] else np.zeros(0, dtype=np.float32)
        if keep_tail:
            tail = int(TAIL_S * rate)
            st["buf"] = [x[-tail:]] if len(x) > tail else [x]
            st["n"] = len(st["buf"][0])
        else:
            st["buf"], st["n"] = [], 0
        if len(x) < MIN_BURST_S * rate:
            return
        res = framer.decode(*receiver.demodulate(x, rate))
        if res is None:
            return
        if self._only and not in_ranges(_int(res.mid), self._only):
            return
        if self._hide_damaged and not res.certain:
            return
        self._emit(res, st, t)

    def _emit(self, res, st: dict, t: float) -> None:
        now = datetime.fromtimestamp(t)
        quality = "ok" if res.certain else ("error check failed" if not res.ecc_ok else "uncertain digits")
        prev = self._recent.get(res.identity)
        if prev is not None and self._repeats and (t - prev["time"]) <= self._repeats:
            key, count = prev["key"], prev["count"] + 1
        else:
            key, count = f"{uuid.uuid4().hex[:8]}-{res.identity}", 1
        self._recent[res.identity] = {"key": key, "time": t, "count": count}
        country = res.country or f"MID {res.mid}"
        record = {
            "_key": key,
            "time": now.strftime("%Y-%m-%d %H:%M:%S") + (f"  (×{count})" if count > 1 else ""),
            "channel": st["name"], "identity": res.identity, "mid": res.mid,
            "country": country, "quality": quality,
        }
        if res.doubtful:
            flags = [i in res.doubtful for i in range(len(res.identity))]
            record[MARKS] = {"identity": spans(flags)}
        self.host.publish(record)
        if self._csv:
            self._log_csv(now, st, res, quality)

    def _log_csv(self, when: datetime, st: dict, res, quality: str) -> None:
        folder = Path(self._csv_folder) if self._csv_folder else self.host.data_dir()
        try:
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / f"atis-{when:%Y-%m-%d}.csv"
            new = not path.exists()
            buf = io.StringIO()
            w = csv.writer(buf)
            if new:
                w.writerow(["date", "time", "channel", "frequency_hz", "identity", "mid", "country",
                            "quality"])
            w.writerow([when.strftime("%Y-%m-%d"), when.strftime("%H:%M:%S"), csv_safe(st["name"]),
                        f"{st['freq']:.0f}", res.identity, res.mid, csv_safe(res.country or ""), quality])
            with open(path, "a", encoding="utf-8", newline="") as f:
                f.write(buf.getvalue())
        except OSError:
            pass

    @classmethod
    def self_test(cls, run):
        from .signal import atis_signal
        ident = "9244012345"           # 9 + MID 244 (Netherlands) + serial
        rows = run(atis_signal(ident, snr_db=10, seed=3), mode="FM")
        hit = [r for r in rows if r.get("identity") == ident]
        if not hit:
            raise RuntimeError(f"did not decode ATIS {ident}; got {[r.get('identity') for r in rows]}")
        r = hit[0]
        if r.get("mid") != "244" or "Netherlands" not in str(r.get("country")):
            raise RuntimeError(f"wrong identity decode: {r}")
        return f"decoded ATIS {ident} ({r.get('country')})"


def _int(s: str) -> int:
    try:
        return int(s)
    except ValueError:
        return -1
