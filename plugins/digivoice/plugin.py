"""P25 / NXDN / dPMR identifier (#23, #24): tells which digital voice system is on a channel.

Searches the FM discriminator output for the frame-sync words of P25 Phase 1
(4800 baud), NXDN (2400 / 4800 baud) and dPMR (2400 baud). For P25 it reads the
network access code (NAC) and the frame type (voice, header, terminator,
trunking control, data) from the NID, accepting a value once two frames agree.
It identifies; it does not decode voice (P25 uses the proprietary IMBE codec)
and does not decrypt anything. Uses only the public plugin API.
"""

from __future__ import annotations

import time
from datetime import datetime

import numpy as np

from sdrscanner.plugins.api import INPUT_DISCRIMINATOR, ChannelBlock, Plugin

from .fsk4 import P25_DUID, find_syncs, p25_nid

WINDOW_S = 0.5


class DigitalVoicePlugin(Plugin):
    id = "digivoice"
    name = "P25 / NXDN / dPMR"
    description = ("Identifies P25 Phase 1, NXDN and dPMR transmissions by their frame sync; for P25 shows the "
                   "network access code (NAC) and frame types. Identification only: no voice, no decryption.")
    version = "1.0"
    author = "SDR Scanner"
    api_version = 3
    input = INPUT_DISCRIMINATOR
    modes = ("FM",)
    columns = (("time", "Time"), ("channel", "Channel"), ("system", "System"), ("nac", "P25 NAC"),
               ("frames", "Frame types seen"), ("syncs", "Syncs"), ("duration", "Seconds"))

    def __init__(self, host):
        super().__init__(host)
        self._ch: dict[str, dict] = {}

    def channel_removed(self, channel_id: str) -> None:
        self._ch.pop(channel_id, None)

    def process(self, block: ChannelBlock) -> None:
        st = self._ch.setdefault(block.channel_id, {"buf": [], "n": 0, "tx": None})
        if not (block.squelch_open or block.carrier):
            self._end(st, block)
            st["buf"], st["n"] = [], 0
            return
        st["buf"].append(np.asarray(block.samples, dtype=np.float64))
        st["n"] += len(block.samples)
        if st["n"] >= WINDOW_S * block.rate:
            x = np.concatenate(st["buf"])
            keep = int(0.02 * block.rate)
            st["buf"], st["n"] = [x[-keep:]], keep
            self._scan(st, x - np.median(x), block)

    def _scan(self, st: dict, x: np.ndarray, block: ChannelBlock) -> None:
        hits = find_syncs(x, block.rate)
        if not hits:
            return
        tx = st["tx"]
        if tx is None:
            tx = st["tx"] = {"start": block.time, "systems": {}, "nacs": {}, "duids": set(), "key": f"{block.channel_id}:{time.time()}"}
        for name, pos, scale, _ in hits:
            sysname = "NXDN" if name.startswith("NXDN") else name
            tx["systems"][sysname] = tx["systems"].get(sysname, 0) + 1
            if name == "P25" and pos + 200 < len(x):
                nac, duid = p25_nid(x, pos, scale, block.rate)
                if duid in P25_DUID:
                    tx["nacs"][nac] = tx["nacs"].get(nac, 0) + 1
                    tx["duids"].add(P25_DUID[duid])
        tx["end"] = block.time
        self._publish(tx, block)

    def _publish(self, tx: dict, block: ChannelBlock) -> None:
        system = max(tx["systems"], key=tx["systems"].get)
        nac = [n for n, k in tx["nacs"].items() if k >= 2]
        self.host.publish({"_key": tx["key"], "time": datetime.fromtimestamp(tx["start"]).strftime("%H:%M:%S"),
                           "channel": block.channel_name, "system": system,
                           "nac": ", ".join(f"{n:03X}" for n in nac), "frames": ", ".join(sorted(tx["duids"])),
                           "syncs": sum(tx["systems"].values()),
                           "duration": round(max(0.0, tx.get("end", tx["start"]) - tx["start"]) + WINDOW_S, 1)})

    def _end(self, st: dict, block: ChannelBlock) -> None:
        st["tx"] = None

    @classmethod
    def self_test(cls, run):
        from .fsk4 import SYNCS, fsk4_signal, word_dibits
        rng = np.random.default_rng(1)
        nid = (0x293 << 4) | 5                    # NAC 293, LDU1
        frame = word_dibits(SYNCS["P25"][0], 48) + word_dibits(nid, 16) + rng.integers(0, 4, 840).tolist()
        x = fsk4_signal(frame * 6, 4800)
        rows = run(np.concatenate((x, np.zeros(9600, np.float32))))
        r = rows[-1] if rows else {}
        if r.get("system") != "P25" or r.get("nac") != "293":
            raise RuntimeError(f"decoded {rows}")
        return f"P25, NAC {r['nac']}, {r['frames']}"
