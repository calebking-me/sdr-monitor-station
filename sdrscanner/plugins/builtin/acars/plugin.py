"""ACARS decoder plugin.

Decodes ACARS (Aircraft Communications Addressing and Reporting System, ARINC
618): the short text messages between airliners and ground stations on the VHF
airband (e.g. 131.550, 131.725, 130.025, 129.125 MHz), sent as 2400 bit/s MSK
on an AM carrier. Each block's BCS (CRC-16) is checked, and up to two bit
errors are corrected.

It uses only the public plugin API, so it can be distributed on its own.
"""

from __future__ import annotations

import csv
import fnmatch
import io
import re
import uuid
from datetime import datetime
from pathlib import Path

import numpy as np

from sdrscanner.plugins.api import (
    INPUT_AUDIO, MARKS, ChannelBlock, Plugin, Setting, csv_safe, spans, word_wrap_setting,
)

from . import framer, modem
from .code import label_text

MAX_BUFFER_S = 3.0          # decode what has accumulated at least this often
TAIL_S = 1.2                # kept after a time-triggered decode: longer than the longest block
MIN_BURST_S = 0.1
NEWLINE = " ⏎ "


def _list(text) -> list[str]:
    return [p.strip() for p in re.split(r"[,;]", str(text or "")) if p.strip()]


def display_text(text: str, doubtful=()) -> tuple[str, list[bool]]:
    """Text for a table cell (line breaks shown as ⏎, other control characters as ·) and, per
    displayed character, whether it is doubtful."""
    out: list[str] = []
    flags: list[bool] = []
    doubt = set(doubtful)
    i = 0
    while i < len(text):
        ch = text[i]
        bad = i in doubt
        if ch in "\r\n":
            if ch == "\r" and i + 1 < len(text) and text[i + 1] == "\n":
                bad = bad or (i + 1) in doubt
                i += 1
            out.append(NEWLINE)
            flags += [bad] * len(NEWLINE)
        else:
            shown = ch if ch.isprintable() else (" " if ch == "\t" else "·")
            out.append(shown)
            flags.append(bad)
        i += 1
    return "".join(out), flags


class AcarsPlugin(Plugin):
    id = "acars"
    name = "ACARS"
    description = ("Decodes ACARS aircraft data-link messages (ARINC 618: 2400 bit/s MSK on AM, e.g. 131.550 "
                   "and 131.725 MHz): aircraft registration, flight, label and text, checked with the block's "
                   "CRC and corrected for up to two bit errors.")
    version = "1.0"
    author = "SDR Scanner"
    api_version = 2
    input = INPUT_AUDIO
    modes = ("AM",)
    columns = (("time", "Time"), ("channel", "Channel"), ("dir", "Dir"), ("aircraft", "Aircraft"),
               ("flight", "Flight"), ("label", "Label"), ("block", "Block"), ("msg_no", "Msg no"),
               ("message", "Message"), ("quality", "Quality"))
    settings = (
        Setting("damaged", "Blocks that fail the CRC", "choice", "hide",
                choices=(("hide", "Hide"), ("show", "Show (characters with bad parity underlined)")),
                help="A block whose CRC is wrong even after correcting two bit errors"),
        Setting("hide_empty", "Hide blocks without text", "bool", False,
                help="Acknowledgements, link tests and other blocks that carry no message text"),
        Setting("hide_labels", "Hide these labels", "text", "",
                help="Comma-separated labels, e.g. SQ, _d (squitters and general responses)"),
        Setting("only", "Only these aircraft / flights", "text", "",
                help="Comma-separated registrations or flight ids, * as a wildcard (e.g. N123*, BA*); "
                     "blank shows all"),
        Setting("repeats", "Collapse repeats within (s)", "int", 30, minimum=0, maximum=600,
                help="The same block heard again within this time (a retransmission) updates its row"),
        Setting("alert_aircraft", "Alert on aircraft / flights", "text", "",
                help="Comma-separated registrations or flight ids, * as a wildcard"),
        Setting("alert_keywords", "Alert on words in the text", "text", "",
                help="Comma-separated words or phrases (not case-sensitive)"),
        Setting("csv", "Log to CSV", "bool", False),
        Setting("csv_folder", "CSV folder (blank: the plugin's data folder)", "text", ""),
        word_wrap_setting(True),
    )

    def __init__(self, host):
        super().__init__(host)
        self._ch: dict[str, dict] = {}
        self._recent: dict[tuple, dict] = {}
        self._reading = None                 # the line-code reading that decoded the last block
        self._read_settings()

    def _read_settings(self) -> None:
        self._damaged = self.host.setting("damaged") == "show"
        self._hide_empty = bool(self.host.setting("hide_empty"))
        self._hide_labels = {("_\x7f" if s.lower() == "_d" else s.upper()) for s in
                             _list(self.host.setting("hide_labels"))}
        self._only = [s.upper() for s in _list(self.host.setting("only"))]
        self._repeats = int(self.host.setting("repeats"))
        self._alert_ids = [s.upper() for s in _list(self.host.setting("alert_aircraft"))]
        self._alert_words = [s.lower() for s in _list(self.host.setting("alert_keywords"))]
        self._csv = bool(self.host.setting("csv"))
        self._csv_folder = str(self.host.setting("csv_folder")).strip()

    def settings_changed(self) -> None:
        self._read_settings()

    # ------------------------------------------------------------------ data in
    def process(self, block: ChannelBlock) -> None:
        st = self._ch.get(block.channel_id)
        if st is not None and block.start != st["next"]:
            self._decode(st, block.rate, keep_tail=False)    # samples were lost: finish what we have
        if st is None or block.start != st["next"]:
            done = st["done"] if st is not None else 0
            st = self._ch[block.channel_id] = {"buf": [], "n": 0, "pos0": block.start, "next": block.start,
                                               "t0": block.time, "carrier": False, "done": done,
                                               "name": block.channel_name, "freq": block.frequency}
        st["name"], st["freq"] = block.channel_name, block.frequency
        if not st["buf"]:
            st["pos0"], st["t0"] = block.start, block.time
        st["buf"].append(np.asarray(block.samples, dtype=np.float32))
        st["n"] += len(block.samples)
        st["next"] = block.start + len(block.samples)
        falling = st["carrier"] and not block.carrier
        st["carrier"] = bool(block.carrier)
        if falling:
            self._decode(st, block.rate, keep_tail=False)
        elif st["n"] >= MAX_BUFFER_S * block.rate:
            self._decode(st, block.rate, keep_tail=True)

    def channel_removed(self, channel_id: str) -> None:
        st = self._ch.pop(channel_id, None)
        if st is not None:
            self._decode(st, 48_000, keep_tail=False)

    def _decode(self, st: dict, rate: int, keep_tail: bool) -> None:
        if not st["buf"]:
            return
        x = np.concatenate(st["buf"])
        pos0, t0 = st["pos0"], st["t0"]
        if keep_tail:
            tail = int(TAIL_S * rate)
            cut = max(0, len(x) - tail)
            st["buf"] = [x[cut:]]
            st["n"] = len(x) - cut
            st["pos0"], st["t0"] = pos0 + cut, t0 + cut / rate
        else:
            st["buf"], st["n"] = [], 0
        if len(x) < MIN_BURST_S * rate:
            return
        bits, _rels, pos = modem.demodulate(x, rate)
        if len(bits) == 0:
            return
        for blk in framer.find_blocks(bits, prefer=self._reading, damaged=self._damaged):
            first = pos0 + int(pos[min(blk.start_bit, len(pos) - 1)])
            if first < st["done"]:
                continue                       # already decoded from the overlapping tail
            st["done"] = pos0 + int(pos[min(blk.end_bit, len(pos) - 1)])
            if blk.corrected >= 0:
                self._reading = blk.reading
            self._emit(blk, st, t0 + (first - pos0) / rate)

    # ------------------------------------------------------------------ data out
    def _wanted(self, blk) -> bool:
        if blk.corrected < 0 and not self._damaged:
            return False
        if self._hide_empty and not blk.body.strip():
            return False
        if blk.label.upper() in self._hide_labels or blk.label in self._hide_labels:
            return False
        if self._only:
            names = [blk.address.upper(), blk.flight.upper()]
            if not any(fnmatch.fnmatchcase(n, p) for p in self._only for n in names if n):
                return False
        return True

    def _emit(self, blk, st: dict, t: float) -> None:
        if not self._wanted(blk):
            return
        key_id = (blk.address, blk.label, blk.block_id, blk.text)
        prev = self._recent.get(key_id)
        if prev is not None and self._repeats and t - prev["time"] <= self._repeats:
            key, count = prev["key"], prev["count"] + 1
        else:
            key, count = f"{uuid.uuid4().hex[:8]}-{len(self._recent)}", 1
        self._recent[key_id] = {"key": key, "time": t, "count": count}
        if len(self._recent) > 2000:                         # forget old blocks
            for k in sorted(self._recent, key=lambda k: self._recent[k]["time"])[:500]:
                self._recent.pop(k, None)
        when = datetime.fromtimestamp(t)
        doubt = [i - blk.body_offset for i in blk.doubtful_text if i >= blk.body_offset]
        message, flags = display_text(blk.body, doubt)
        quality = ("CRC failed" if blk.corrected < 0 else "ok" if blk.corrected == 0
                   else f"{blk.corrected} bit{'s' if blk.corrected > 1 else ''} corrected")
        alert = self._alert(blk)
        record = {
            "_key": key,
            "time": when.strftime("%Y-%m-%d %H:%M:%S") + (f"  (×{count})" if count > 1 else ""),
            "channel": st["name"], "dir": "Down" if blk.downlink else "Up", "aircraft": blk.address,
            "flight": blk.flight, "label": label_text(blk.label),
            "block": blk.block_id + (" +" if blk.more else ""), "msg_no": blk.msg_no,
            "message": message, "quality": quality, "alert": alert,
        }
        if any(flags):
            record[MARKS] = {"message": spans(flags)}
        self.host.publish(record)
        if alert and count == 1:
            who = blk.flight or blk.address or "?"
            self.host.alert(f"ACARS {who} ({blk.address}) on {st['name']}: {message[:80]}")
        if self._csv and count == 1:
            self._log_csv(when, st, blk, quality)

    def _alert(self, blk) -> bool:
        if blk.corrected < 0:
            return False
        names = [blk.address.upper(), blk.flight.upper()]
        if any(fnmatch.fnmatchcase(n, p) for p in self._alert_ids for n in names if n):
            return True
        text = blk.body.lower()
        return any(w in text for w in self._alert_words)

    def _log_csv(self, when: datetime, st: dict, blk, quality: str) -> None:
        folder = Path(self._csv_folder) if self._csv_folder else self.host.data_dir()
        try:
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / f"acars-{when:%Y-%m-%d}.csv"
            new = not path.exists()
            buf = io.StringIO()
            w = csv.writer(buf)
            if new:
                w.writerow(["date", "time", "channel", "frequency_hz", "direction", "mode", "aircraft", "flight",
                            "label", "block_id", "msg_no", "more", "text", "quality"])
            w.writerow([when.strftime("%Y-%m-%d"), when.strftime("%H:%M:%S"), csv_safe(st["name"]),
                        f"{st['freq']:.0f}", "down" if blk.downlink else "up", csv_safe(blk.mode),
                        csv_safe(blk.address), csv_safe(blk.flight), csv_safe(blk.label.replace("\x7f", "d")),
                        csv_safe(blk.block_id), csv_safe(blk.msg_no), "yes" if blk.more else "",
                        csv_safe(blk.body), quality])
            with open(path, "a", encoding="utf-8", newline="") as f:
                f.write(buf.getvalue())
        except OSError:
            pass

    @classmethod
    def self_test(cls, run):
        from .code import bits_lsb_first, build_block, transmitted_bytes
        down = build_block("2", ".N123AB", "H1", "3", "M01AUA0123POS N47.1 W122.3 FL350")
        up = build_block("2", ".N123AB", "SQ", "A", "02XAKSEA")
        x = modem.msk_audio(bits_lsb_first(transmitted_bytes([down])))
        y = modem.msk_audio(bits_lsb_first(transmitted_bytes([up])))
        noise = np.random.default_rng(4).standard_normal(len(x) + len(y)).astype(np.float32) * 0.02
        rows = run(np.concatenate((x, y)) + noise, mode="AM")
        got = {(r.get("aircraft"), r.get("flight"), r.get("label")) for r in rows}
        want = {("N123AB", "UA0123", "H1 Message to/from terminal"), ("N123AB", "", "SQ Squitter (ground station)")}
        if not want <= got:
            raise RuntimeError(f"decoded {sorted(got)}")
        if not any("FL350" in str(r.get("message")) for r in rows):
            raise RuntimeError("downlink text missing")
        return "downlink and uplink blocks decoded"

