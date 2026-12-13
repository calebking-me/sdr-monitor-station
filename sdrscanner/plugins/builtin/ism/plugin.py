"""ISM-band OOK analyzer (#34): decodes the bits of on-off keyed sensors, remotes and doorbells.

Finds the pulses in the channel's IQ magnitude, works out whether the packet
uses pulse-width, pulse-position (gap-width) or Manchester coding, and shows the
bits as hex with the timing - the same first step as rtl_433's analyzer, so
unknown devices can be studied. Repeats of the same packet are counted on one row.
Specific sensor formats (TPMS, weather stations) and radiosondes are not decoded.
Use an AM channel. Uses only the public plugin API.
"""

from __future__ import annotations

from datetime import datetime

import numpy as np

from sdrscanner.plugins.api import INPUT_IQ, ChannelBlock, Plugin

from .pulses import PulseFinder, analyse

IQ_RATE = 48_000.0


class IsmPlugin(Plugin):
    id = "ism"
    name = "ISM OOK analyzer"
    description = ("Decodes the bit patterns of on-off keyed devices on 433/868/915 MHz (sensors, remotes, "
                   "doorbells): coding (PWM, PPM or Manchester), timing and the bits as hex.")
    version = "1.0"
    author = "SDR Scanner"
    api_version = 3
    input = INPUT_IQ
    iq_rate = IQ_RATE
    modes = ("AM", "FM")
    columns = (("time", "Time"), ("channel", "Channel"), ("coding", "Coding"), ("short_us", "Short (µs)"),
               ("long_us", "Long (µs)"), ("bits", "Bits"), ("hex", "Data (hex)"), ("count", "Repeats"))

    def __init__(self, host):
        super().__init__(host)
        self._ch: dict[str, PulseFinder] = {}
        self._last: dict[str, tuple] = {}

    def channel_removed(self, channel_id: str) -> None:
        self._ch.pop(channel_id, None)

    def process(self, block: ChannelBlock) -> None:
        pf = self._ch.get(block.channel_id)
        if pf is None:
            pf = self._ch[block.channel_id] = PulseFinder(block.rate)
        for pulses, gaps in pf.push(np.abs(np.asarray(block.samples))):
            res = analyse(pulses, gaps, block.rate)
            if res is None:
                continue
            last = self._last.get(block.channel_id)
            if last and last[0] == res["hex"] and block.time - last[1] < 2.0:
                count = last[2] + 1
                key = last[3]
            else:
                count, key = 1, f"{block.channel_id}:{block.time}:{res['hex']}"
            self._last[block.channel_id] = (res["hex"], block.time, count, key)
            self.host.publish(dict(res, _key=key, count=count, channel=block.channel_name,
                                   time=datetime.fromtimestamp(block.time).strftime("%H:%M:%S")))

    @classmethod
    def self_test(cls, run):
        from .pulses import ook_signal
        bits = [1, 0, 1, 1, 0, 0, 1, 0] * 3
        got = []
        for coding in ("PWM", "PPM", "Manchester"):
            rows = run(np.concatenate([ook_signal(bits, coding)] * 2), mode="AM", rate=IQ_RATE)
            got.append((rows[-1]["coding"], rows[-1]["hex"], rows[-1]["count"]) if rows else None)
        if any(g is None or g[1] != "B2B2B2" or g[2] != 2 for g in got) or [g[0] for g in got] != \
                ["PWM", "PPM", "Manchester"]:
            raise RuntimeError(f"decoded {got}")
        return "PWM, PPM and Manchester packets decoded (B2B2B2, repeats counted)"
