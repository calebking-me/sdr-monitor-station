"""RDS (#31): the station name, radio text, programme type and PI code of broadcast FM stations.

Takes 240 kHz IQ around the station, FM-demodulates it, brings the 57 kHz RDS
subcarrier down, detects the biphase BPSK differentially (so no carrier
recovery is needed), finds block sync with the RDS checkwords and decodes
groups 0A/0B (programme service name) and 2A/2B (radio text). Add a channel on
a broadcast station (FM mode) and attach this decoder. Uses only the public plugin API.
"""

from __future__ import annotations

from sdrscanner.plugins.api import INPUT_IQ, ChannelBlock, Plugin

from .rds import IQ_RATE, Demod, GroupDecoder


class RdsPlugin(Plugin):
    id = "rds"
    name = "RDS (FM broadcast)"
    description = ("Shows the station name, radio text, programme type and PI code that broadcast FM stations "
                   "send with RDS.")
    version = "1.0"
    author = "SDR Scanner"
    api_version = 3
    input = INPUT_IQ
    iq_rate = IQ_RATE
    modes = ("FM",)
    columns = (("channel", "Channel"), ("frequency", "MHz"), ("pi", "PI"), ("ps", "Station"), ("pty", "Programme type"),
               ("rt", "Radio text"), ("tp", "Traffic"))

    def __init__(self, host):
        super().__init__(host)
        self._ch: dict[str, tuple] = {}

    def channel_removed(self, channel_id: str) -> None:
        self._ch.pop(channel_id, None)

    def process(self, block: ChannelBlock) -> None:
        st = self._ch.get(block.channel_id)
        if st is None or st[2] != block.start:
            st = (Demod(block.rate), GroupDecoder(lambda s, b=block: self._update(b, s)), 0)
        demod, groups, _ = st
        groups.on_update = lambda s, b=block: self._update(b, s)
        groups.push(demod.process(block.samples))
        self._ch[block.channel_id] = (demod, groups, block.start + len(block.samples))

    def _update(self, block: ChannelBlock, s: dict) -> None:
        self.host.publish({"_key": block.channel_id, "channel": block.channel_name,
                           "frequency": round(block.frequency / 1e6, 3), "pi": s["pi"], "ps": s["ps"].strip(),
                           "pty": s["pty"], "rt": s["rt"], "tp": "TP" + (" TA" if s["ta"] else "") if s["tp"] else ""})

    @classmethod
    def self_test(cls, run):
        from .rds import fm_signal, station_groups
        x = fm_signal(station_groups(0xC201, "SCANNER ", "Hello from the RDS self-test"), 3.0)
        rows = run(x, rate=IQ_RATE)
        r = rows[-1] if rows else {}
        if r.get("pi") != "C201" or r.get("ps") != "SCANNER" or "RDS self-test" not in r.get("rt", ""):
            raise RuntimeError(f"decoded {rows}")
        return f"PI {r['pi']}, station {r['ps']!r}, text {r['rt']!r}"
