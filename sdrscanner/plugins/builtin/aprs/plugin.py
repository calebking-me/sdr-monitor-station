"""APRS (#30): Bell 202 AFSK 1200 baud, AX.25 UI frames, the common APRS formats.

Stations with a position are shown on the map (host.position). Uses only the
public plugin API and its toolkit.
"""

from __future__ import annotations

import time
from datetime import datetime

import numpy as np

from sdrscanner.plugins.api import INPUT_AUDIO, ChannelBlock, Plugin, Setting
from sdrscanner.plugins.toolkit import AfskDemod, BitClock, HdlcDeframer, nrzi_decode

from .ax25 import parse_frame, parse_info

MARK, SPACE, BAUD = 1200.0, 2200.0, 1200.0


class _Chan:
    def __init__(self, rate: float, on_frame):
        self.demod = AfskDemod(rate, MARK, SPACE, BAUD)
        self.clock = BitClock(rate, BAUD, 0.35)
        self.level = 0
        self.hdlc = HdlcDeframer(on_frame, min_len=15, max_len=330)
        self.next = None


class AprsPlugin(Plugin):
    id = "aprs"
    name = "APRS"
    description = ("Decodes APRS packets (AX.25, 1200 baud AFSK, e.g. 144.390 / 144.800 MHz): positions (also "
                   "compressed and Mic-E), status, messages and objects. Stations with positions appear on "
                   "the map.")
    version = "1.0"
    author = "SDR Scanner"
    api_version = 3
    input = INPUT_AUDIO
    modes = ("FM",)
    columns = (("time", "Time"), ("channel", "Channel"), ("from", "From"), ("to", "To"), ("path", "Path"),
               ("type", "Type"), ("position", "Position"), ("text", "Comment / text"))
    settings = (
        Setting("alert_calls", "Alert on these call signs", "text", "",
                "Comma-separated, e.g. N0CALL-9, a message to or from one of them alerts"),
        Setting("ignore_squelch", "Decode while the squelch is closed", "bool", True),
    )

    def __init__(self, host):
        super().__init__(host)
        self._ch: dict[str, _Chan] = {}
        self._dupes: dict[bytes, float] = {}
        self.settings_changed()

    def settings_changed(self) -> None:
        self._alert = {c.strip().upper() for c in str(self.host.setting("alert_calls")).split(",") if c.strip()}
        self._always = bool(self.host.setting("ignore_squelch"))

    def channel_removed(self, channel_id: str) -> None:
        self._ch.pop(channel_id, None)

    def process(self, block: ChannelBlock) -> None:
        if not (block.squelch_open or self._always):
            return
        cid = block.channel_id
        ch = self._ch.get(cid)
        if ch is None or (ch.next is not None and block.start != ch.next):
            ch = self._ch[cid] = _Chan(block.rate, lambda f, b=block: self._frame(b, f))
        ch.hdlc.on_frame = lambda f, b=block: self._frame(b, f)
        ch.next = block.start + len(block.samples)
        soft = ch.demod.process(block.samples)
        bits = ch.clock.push(soft)
        dec, ch.level = nrzi_decode(bits, ch.level)
        ch.hdlc.push(dec)

    def _frame(self, block: ChannelBlock, data: bytes) -> None:
        now = time.monotonic()
        if now - self._dupes.get(data, -1e9) < 30:
            return                                          # digipeated copies of the same packet
        self._dupes[data] = now
        if len(self._dupes) > 500:
            self._dupes = {k: v for k, v in self._dupes.items() if now - v < 30}
        f = parse_frame(data)
        if f is None:
            return
        info = parse_info(f["to"], f["info"])
        pos = ""
        if "lat" in info:
            pos = f"{info['lat']:.4f}, {info['lon']:.4f}"
            self.host.position({"id": f["from"], "lat": info["lat"], "lon": info["lon"], "label": f["from"],
                                "kind": "station", "info": info.get("comment", "")[:100]})
        text = info.get("comment") or info.get("text", "")
        if info["type"] == "message":
            text = f"to {info['addressee']}: {info['text']}"
        self.host.publish({"time": datetime.fromtimestamp(block.time).strftime("%H:%M:%S"), "channel": block.channel_name,
                           "from": f["from"], "to": f["to"], "path": ",".join(f["path"]), "type": info["type"],
                           "position": pos, "text": text[:300]})
        calls = {f["from"].upper(), info.get("addressee", "").upper()}
        if self._alert & calls:
            self.host.alert(f"APRS {f['from']}: {text[:120]}")

    @classmethod
    def self_test(cls, run):
        from sdrscanner.plugins.toolkit import afsk_modulate, hdlc_frame, nrzi_encode
        from .ax25 import build_frame
        frame = build_frame("N0CALL-9", "APRS", "!4903.50N/07201.75W>Test 123")
        bits = nrzi_encode([0, 1, 1, 1, 1, 1, 1, 0] * 30 + hdlc_frame(frame))
        rows = run(np.concatenate((np.zeros(2400, np.float32), afsk_modulate(bits, 48000, MARK, SPACE, BAUD),
                                   np.zeros(4800, np.float32))))
        if not rows or rows[0]["from"] != "N0CALL-9" or "49.058" not in rows[0]["position"]:
            raise RuntimeError(f"decoded {rows}")
        return f"position packet from {rows[0]['from']} at {rows[0]['position']}"
