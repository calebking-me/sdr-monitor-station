"""AIS (#27): ship positions and names from 161.975 / 162.025 MHz.

GMSK at 9600 baud: the FM discriminator output is sliced with a DPLL bit clock,
NRZI-decoded and deframed as HDLC (CRC-16). Messages 1-5, 18, 19, 21, 24 are
decoded; ships with a position go on the map, named once their static message
has been heard. Use a 25 kHz FM channel. Uses only the public plugin API.
"""

from __future__ import annotations

from datetime import datetime

import numpy as np

from sdrscanner.plugins.api import INPUT_DISCRIMINATOR, ChannelBlock, Plugin, Setting
from sdrscanner.plugins.toolkit import BitClock, HdlcDeframer, nrzi_decode

from .messages import parse

BAUD = 9600.0


class _Chan:
    def __init__(self, rate, on_frame):
        self.clock = BitClock(rate, BAUD, 0.3)
        self.level = 0
        self.hdlc = HdlcDeframer(on_frame, min_len=6, max_len=128)
        self.next = None
        self.dc = 0.0


class AisPlugin(Plugin):
    id = "ais"
    name = "AIS (ships)"
    description = ("Decodes AIS from ships, base stations and navigation aids (161.975 and 162.025 MHz, use 25 kHz "
                   "FM channels): positions, speed, course, names, call signs and destinations. Ships appear on "
                   "the map.")
    version = "1.0"
    author = "SDR Scanner"
    api_version = 3
    input = INPUT_DISCRIMINATOR
    modes = ("FM",)
    columns = (("time", "Time"), ("channel", "Channel"), ("mmsi", "MMSI"), ("name", "Name"), ("type", "Message"),
               ("position", "Position"), ("speed", "Knots"), ("course", "Course"), ("info", "Details"))
    settings = (Setting("ignore_squelch", "Decode while the squelch is closed", "bool", True),)

    def __init__(self, host):
        super().__init__(host)
        self._ch: dict[str, _Chan] = {}
        self._names: dict[str, str] = {}
        self._always = bool(host.setting("ignore_squelch"))

    def settings_changed(self) -> None:
        self._always = bool(self.host.setting("ignore_squelch"))

    def channel_removed(self, channel_id: str) -> None:
        self._ch.pop(channel_id, None)

    def process(self, block: ChannelBlock) -> None:
        if not (block.squelch_open or block.carrier or self._always):
            return
        ch = self._ch.get(block.channel_id)
        if ch is None or (ch.next is not None and block.start != ch.next):
            ch = self._ch[block.channel_id] = _Chan(block.rate, None)
        ch.hdlc.on_frame = lambda f, b=block: self._frame(b, f)
        ch.next = block.start + len(block.samples)
        x = np.asarray(block.samples, dtype=np.float64)
        ch.dc = 0.995 * ch.dc + 0.005 * float(np.mean(x)) if len(x) else ch.dc
        bits = ch.clock.push(x - ch.dc)
        dec, ch.level = nrzi_decode(bits, ch.level)
        ch.hdlc.push(dec)

    def _frame(self, block: ChannelBlock, data: bytes) -> None:
        m = parse(data)
        if m is None:
            return
        mmsi = m["mmsi"]
        if m.get("name"):
            self._names[mmsi] = m["name"]
            if len(self._names) > 20000:
                self._names.pop(next(iter(self._names)))
        name = self._names.get(mmsi, "")
        pos = ""
        if m.get("lat") is not None:
            pos = f"{m['lat']:.5f}, {m['lon']:.5f}"
            kind = "ship" if m["kind"] == "position" else "station"
            self.host.position({"id": mmsi, "lat": m["lat"], "lon": m["lon"], "label": name or mmsi, "kind": kind,
                                "info": m.get("status", "")})
        info = ", ".join(f"{k} {m[k]}" for k in ("status", "callsign", "destination", "utc", "imo")
                         if m.get(k) not in (None, "", 0))
        self.host.publish({"time": datetime.fromtimestamp(block.time).strftime("%H:%M:%S"),
                           "channel": block.channel_name, "mmsi": mmsi, "name": name,
                           "type": f"{m['type']}: {m['kind']}", "position": pos,
                           "speed": "" if m.get("speed") is None else m["speed"],
                           "course": "" if m.get("course") is None else m["course"], "info": info})

    @classmethod
    def self_test(cls, run):
        from sdrscanner.plugins.toolkit import fsk_baseband, hdlc_frame, nrzi_encode
        from .messages import encode_position, encode_static
        bits = []
        for payload in (encode_static(366123456, "TEST VESSEL", "WXY1234", "BOSTON"),
                        encode_position(366123456, 42.35, -71.05, sog=12.3, cog=90.0)):
            bits += [0, 1] * 12 + hdlc_frame(payload)
        x = fsk_baseband(nrzi_encode(bits), 48000, BAUD, bt=0.4) * 0.8
        rows = run(np.concatenate((np.zeros(960, np.float32), x, np.zeros(960, np.float32))))
        pos = [r for r in rows if r["position"]]
        if not pos or pos[0]["name"] != "TEST VESSEL" or not pos[0]["position"].startswith("42.35"):
            raise RuntimeError(f"decoded {rows}")
        return f"{pos[0]['name']} ({pos[0]['mmsi']}) at {pos[0]['position']}"
