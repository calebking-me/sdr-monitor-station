"""FLEX paging (#26), first stage: finds FLEX frame sync, the speed / level mode it announces,
and the frame information word, so FLEX transmitters can be identified and counted.

FLEX sync 1 is a 64-bit pattern at 1600 baud 2-FSK: a 16-bit mode code, the
marker A6C6AAAA and the complement of the code. Message decoding (block
interleave, BIW / address / vector words) is not done yet: rows show the mode
and the raw frame information word. Uses only the public plugin API.
"""

from __future__ import annotations

from datetime import datetime

import numpy as np

from sdrscanner.plugins.api import INPUT_DISCRIMINATOR, ChannelBlock, Plugin
from sdrscanner.plugins.toolkit import BitClock

MARKER = 0xA6C6AAAA
MODES = {0x870C: "1600 bps 2-level", 0xB068: "1600 bps 4-level", 0x7B18: "3200 bps 2-level",
         0xDEA0: "3200 bps 4-level", 0x4C7C: "6400 bps 4-level"}
BAUD = 1600.0


def sync_word(code: int) -> int:
    return (code << 48) | (MARKER << 16) | (~code & 0xFFFF)


class _Chan:
    def __init__(self, rate):
        self.clock = BitClock(rate, BAUD, 0.25)
        self.reg = 0
        self.after = -1           # bits still to collect for the frame information word
        self.fiw = 0
        self.mode = ""
        self.inverted = False
        self.dc = 0.0


class FlexPlugin(Plugin):
    id = "flex"
    name = "FLEX paging"
    description = ("Finds FLEX pager transmissions: frame sync, speed (1600/3200/6400 bps) and the frame "
                   "information word. Page contents are not decoded yet.")
    version = "0.9"
    author = "SDR Scanner"
    api_version = 3
    input = INPUT_DISCRIMINATOR
    modes = ("FM",)
    columns = (("time", "Time"), ("channel", "Channel"), ("mode", "Mode"), ("fiw", "Frame info word"),
               ("polarity", "Polarity"))

    def __init__(self, host):
        super().__init__(host)
        self._ch: dict[str, _Chan] = {}

    def channel_removed(self, channel_id: str) -> None:
        self._ch.pop(channel_id, None)

    def process(self, block: ChannelBlock) -> None:
        ch = self._ch.get(block.channel_id)
        if ch is None:
            ch = self._ch[block.channel_id] = _Chan(block.rate)
        x = np.asarray(block.samples, dtype=np.float64)
        if len(x):
            ch.dc = 0.98 * ch.dc + 0.02 * float(np.mean(x))       # slow: FSK data is not always balanced
        for b in ch.clock.push(x - ch.dc):
            if ch.after > 0:
                ch.fiw = ((ch.fiw << 1) | (b ^ ch.inverted)) & 0xFFFFFFFF     # the last 32 bits
                ch.after -= 1
                if ch.after == 0:
                    self.host.publish({"time": datetime.fromtimestamp(block.time).strftime("%H:%M:%S"),
                                       "channel": block.channel_name, "mode": ch.mode, "fiw": f"{ch.fiw:08X}",
                                       "polarity": "inverted" if ch.inverted else "normal"})
                    ch.after = -1
                continue
            ch.reg = ((ch.reg << 1) | b) & 0xFFFFFFFFFFFFFFFF
            for code, name in MODES.items():
                w = sync_word(code)
                for inv, target in ((False, w), (True, ~w & 0xFFFFFFFFFFFFFFFF)):
                    if bin(ch.reg ^ target).count("1") <= 2:
                        # After sync 1 at 1600 bps: 16 bits of dotting, then the 32-bit frame information word.
                        ch.mode, ch.inverted, ch.fiw, ch.after = name, inv, 0, 16 + 32
                        ch.reg = 0

    @classmethod
    def self_test(cls, run):
        from sdrscanner.plugins.toolkit import fsk_baseband
        sync = [(sync_word(0x870C) >> (63 - i)) & 1 for i in range(64)]
        bits = [1, 0] * 32 + sync + [1, 0] * 8 + [(0x1234ABCD >> (31 - i)) & 1 for i in range(32)] + [0] * 64
        rows = run(fsk_baseband(bits, 48000, BAUD) * 0.8)
        if not rows or rows[0]["mode"] != "1600 bps 2-level" or rows[0]["fiw"] != "1234ABCD":
            raise RuntimeError(f"decoded {rows}")
        return f"FLEX sync found: {rows[0]['mode']}, FIW {rows[0]['fiw']}"
