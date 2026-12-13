"""TETRA / VDL2 identifier (#25, #29): recognises TETRA (pi/4-DQPSK, 18 ksym/s) and VDL Mode 2
(D8PSK, 10.5 ksym/s) carriers from their symbol rate and constellation.

Identification only: it reports the system, how sure it is and how long the
carrier was on. It does not decode TETRA (and never decrypts it) or VDL2 messages.
Put a 25 kHz channel on the carrier. Uses only the public plugin API.
"""

from __future__ import annotations

from datetime import datetime

import numpy as np

from sdrscanner.plugins.api import INPUT_IQ, ChannelBlock, Plugin

from .detect import RATE, identify

WINDOW_S = 0.25


class PskIdPlugin(Plugin):
    id = "psk_id"
    name = "TETRA / VDL2 identifier"
    description = ("Recognises TETRA and VDL Mode 2 (aircraft data) carriers by their symbol rate and "
                   "modulation. Identification only.")
    version = "1.0"
    author = "SDR Scanner"
    api_version = 3
    input = INPUT_IQ
    iq_rate = RATE
    modes = ("FM", "AM")
    columns = (("time", "Time"), ("channel", "Channel"), ("system", "System"), ("confidence", "Confidence"),
               ("duration", "Seconds"))

    def __init__(self, host):
        super().__init__(host)
        self._ch: dict[str, dict] = {}

    def channel_removed(self, channel_id: str) -> None:
        self._ch.pop(channel_id, None)

    def process(self, block: ChannelBlock) -> None:
        st = self._ch.setdefault(block.channel_id, {"buf": [], "n": 0, "tx": None})
        st["buf"].append(np.asarray(block.samples))
        st["n"] += len(block.samples)
        if st["n"] < WINDOW_S * block.rate:
            return
        x = np.concatenate(st["buf"])
        st["buf"], st["n"] = [], 0
        hits = identify(x, block.rate)
        tx = st["tx"]
        if not hits:
            st["tx"] = None
            return
        name, conf = hits[0]
        if tx is None or tx["system"] != name:
            tx = st["tx"] = {"system": name, "start": block.time, "key": f"{block.channel_id}:{block.time}", "conf": 0}
        tx["conf"] = max(tx["conf"], conf)
        self.host.publish({"_key": tx["key"], "time": datetime.fromtimestamp(tx["start"]).strftime("%H:%M:%S"),
                           "channel": block.channel_name, "system": name, "confidence": f"{tx['conf'] * 100:.0f}%",
                           "duration": round(block.time - tx["start"] + WINDOW_S, 1)})

    @classmethod
    def self_test(cls, run):
        from .detect import test_signal
        got = []
        for system in ("TETRA", "VDL Mode 2"):
            rows = run(test_signal(system, 0.6), rate=RATE)
            got.append(rows[-1]["system"] if rows else None)
        if got != ["TETRA", "VDL Mode 2"]:
            raise RuntimeError(f"identified {got}")
        return "TETRA and VDL Mode 2 test carriers identified"
