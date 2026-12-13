"""ADS-B (#28): aircraft identity, position and velocity from 1090 MHz extended squitters.

Needs the whole capture (iq_rate 0) at 2 MS/s or more, tuned so 1090 MHz is
inside it: add a channel at 1090 MHz and attach this decoder. The magnitude is
interpolated to 4 MS/s, preambles are found by their pulse pattern, 112 bits are
sliced by comparing the two halves of each microsecond and kept if the CRC-24 is
right. Positions use global CPR decoding of an even/odd pair. Aircraft appear
on the map. Uses only the public plugin API.
"""

from __future__ import annotations

import time
from datetime import datetime

import numpy as np

from sdrscanner.plugins.api import INPUT_IQ, ChannelBlock, Plugin, Setting

from .modes import cpr_global, parse

FS4 = 4_000_000.0
PRE_HI = np.array([0, 1, 4, 5, 14, 15, 18, 19])
PRE_LO = np.array([2, 3, 6, 7, 8, 9, 10, 11, 12, 13, 16, 17])
MSG_SAMPLES = 32 + 112 * 4
MAX_CANDIDATES = 3000          # preambles tried per block (bounds the CPU spent on noise)


class _Aircraft:
    __slots__ = ("callsign", "even", "odd", "alt", "speed", "track", "vrate", "lat", "lon", "seen", "msgs")

    def __init__(self):
        self.callsign = ""
        self.even = self.odd = None              # (cpr pair, time)
        self.alt = self.speed = self.track = self.vrate = self.lat = self.lon = None
        self.seen = 0.0
        self.msgs = 0


class AdsbPlugin(Plugin):
    id = "adsb"
    name = "ADS-B (aircraft)"
    description = ("Decodes ADS-B on 1090 MHz: aircraft address, flight number, altitude, position, speed, "
                   "heading and climb rate. Needs a sample rate of 2 MS/s or more; add a channel at 1090 MHz. "
                   "Aircraft appear on the map.")
    version = "1.0"
    author = "SDR Scanner"
    api_version = 3
    input = INPUT_IQ
    iq_rate = 0.0
    modes = ("AM", "FM")
    columns = (("icao", "Address"), ("callsign", "Flight"), ("country", "Registered"), ("alt", "Altitude (ft)"),
               ("speed", "Speed (kt)"), ("track", "Track"), ("vrate", "Climb (ft/min)"), ("position", "Position"),
               ("msgs", "Messages"), ("seen", "Last seen"))
    settings = (Setting("threshold", "Detection threshold (preamble ratio)", "float", 2.5, minimum=1.5,
                        maximum=10.0),)

    def __init__(self, host):
        super().__init__(host)
        self._tail: dict[str, tuple] = {}
        self._ac: dict[str, _Aircraft] = {}
        self._warned: set = set()
        self.settings_changed()

    def settings_changed(self) -> None:
        self._thr = float(self.host.setting("threshold"))

    def channel_removed(self, channel_id: str) -> None:
        self._tail.pop(channel_id, None)

    def process(self, block: ChannelBlock) -> None:
        fs = float(block.rate)
        if fs < 1.9e6:
            if block.channel_id not in self._warned:
                self._warned.add(block.channel_id)
                self.host.message(f"ADS-B needs 2 MS/s or more (the capture is {fs / 1e6:.2f} MS/s)")
            return
        mag = np.abs(np.asarray(block.samples)).astype(np.float32)
        tail = self._tail.get(block.channel_id)
        if tail is not None and tail[1] == block.start:
            mag = np.concatenate((tail[0], mag))
            t0 = block.time - len(tail[0]) / fs
        else:
            t0 = block.time
        n4 = int((len(mag) - 1) / fs * FS4)
        m = np.interp(np.arange(n4) * (fs / FS4), np.arange(len(mag)), mag).astype(np.float32)
        keep = int((MSG_SAMPLES + 8) / FS4 * fs) + 2
        self._tail[block.channel_id] = (mag[-keep:], block.start + len(block.samples))
        self._detect(m, t0, block)

    def _detect(self, m: np.ndarray, t0: float, block: ChannelBlock) -> None:
        n = len(m) - MSG_SAMPLES
        if n <= 0:
            return
        hi = sum(m[k:k + n] for k in PRE_HI) / len(PRE_HI)
        lo = sum(m[k:k + n] for k in PRE_LO) / len(PRE_LO)
        cand = np.flatnonzero(hi > self._thr * (lo + 1e-6))
        if len(cand) > MAX_CANDIDATES:                  # a very noisy capture: try the strongest only
            score = (hi - lo)[cand]
            cand = np.sort(cand[np.argsort(score)[-MAX_CANDIDATES:]])
        i_last = -MSG_SAMPLES
        for i in cand:
            if i < i_last + 4:
                continue
            # The best alignment within the next sample or two.
            best = max(range(i, min(i + 3, n)), key=lambda k: hi[k] - lo[k])
            d = m[best + 32: best + MSG_SAMPLES].reshape(112, 4)
            bits = (d[:, 0] + d[:, 1] > d[:, 2] + d[:, 3]).astype(int).tolist()
            msg = parse(bits)
            if msg is not None:
                self._update(msg, t0 + best / FS4, block)
                i_last = best + MSG_SAMPLES - 4
            else:
                i_last = i - 3

    def _update(self, msg: dict, t: float, block: ChannelBlock) -> None:
        icao = msg["icao"]
        ac = self._ac.get(icao)
        if ac is None:
            ac = self._ac[icao] = _Aircraft()
            if len(self._ac) > 2000:
                oldest = min(self._ac, key=lambda k: self._ac[k].seen)
                self._ac.pop(oldest, None)
        ac.seen, ac.msgs = t, ac.msgs + 1
        if "callsign" in msg:
            ac.callsign = msg["callsign"]
        if "alt_ft" in msg:
            ac.alt = msg["alt_ft"]
        if "cpr" in msg:
            if msg["odd"]:
                ac.odd = (msg["cpr"], t)
            else:
                ac.even = (msg["cpr"], t)
            if ac.even and ac.odd and abs(ac.even[1] - ac.odd[1]) < 10:
                pos = cpr_global(ac.even[0], ac.odd[0], latest_odd=msg["odd"])
                if pos is not None:
                    ac.lat, ac.lon = pos
                    self.host.position({"id": icao, "lat": ac.lat, "lon": ac.lon, "label": ac.callsign or icao,
                                        "kind": "aircraft", "alt_m": round(ac.alt * 0.3048) if ac.alt else 0,
                                        "info": f"{ac.alt or '?'} ft"})
        for k_src, k_dst in (("speed_kt", "speed"), ("track", "track"), ("vrate_fpm", "vrate")):
            if k_src in msg:
                setattr(ac, k_dst, msg[k_src])
        from sdrscanner.plugins.toolkit import icao_country
        self.host.publish({"_key": icao, "icao": icao, "callsign": ac.callsign, "country": icao_country(icao) or "",
                           "alt": "" if ac.alt is None else ac.alt, "speed": "" if ac.speed is None else ac.speed,
                           "track": "" if ac.track is None else ac.track,
                           "vrate": "" if ac.vrate is None else ac.vrate,
                           "position": "" if ac.lat is None else f"{ac.lat:.4f}, {ac.lon:.4f}", "msgs": ac.msgs,
                           "seen": datetime.fromtimestamp(time.time()).strftime("%H:%M:%S")})

    @classmethod
    def self_test(cls, run):
        from .modes import encode_ident, encode_position, encode_velocity, modulate
        icao = 0xA1B2C3
        frames = [encode_ident(icao, "TEST123"), encode_position(icao, 40.7, -74.0, 35000, False),
                  encode_position(icao, 40.7, -74.0, 35000, True), encode_velocity(icao, 300, -200, -1024)]
        rows = run(modulate(frames), rate=2.4e6, frequency=1090e6)
        r = rows[-1] if rows else {}
        if r.get("callsign") != "TEST123" or not str(r.get("position", "")).startswith("40.7"):
            raise RuntimeError(f"decoded {rows}")
        return f"{r['icao']} {r['callsign']} at {r['position']}, {r['alt']} ft, {r['speed']} kt"
