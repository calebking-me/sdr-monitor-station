"""Signal / SNR meter plugin.

Shows a live gauge for every decoded channel: the channel power (dBFS) and the
signal-to-noise ratio, estimated as the power above a per-channel noise floor
that the plugin tracks from the quiet moments between transmissions.

It uses only the public plugin API, so it can be distributed on its own.
"""

from __future__ import annotations

from typing import Optional

from sdrscanner.plugins.api import INPUT_AUDIO, ChannelBlock, Plugin, Setting

# Noise-floor follower: it drops instantly to a lower reading and rises slowly
# towards the level seen while the channel is quiet. Higher = adapts faster.
_RISE = {"fast": 0.08, "normal": 0.02, "slow": 0.005}
PUBLISH_INTERVAL = 0.12        # s between gauge updates per channel (blocks arrive faster than this)
FLOOR_FALL = 0.2               # how far (fraction) the floor may fall towards a new low each block


class _State:
    __slots__ = ("name", "floor", "rssi", "snr", "active", "last_pub", "seen")

    def __init__(self, name: str, rssi: float):
        self.name = name
        self.floor = rssi
        self.rssi = rssi
        self.snr = 0.0
        self.active = False
        self.last_pub = 0.0
        self.seen = False


class SnrPlugin(Plugin):
    id = "snr"
    name = "Signal / SNR"
    description = ("Live signal-strength and signal-to-noise gauge for each decoded channel. "
                  "The noise floor is learned from the quiet periods between transmissions.")
    version = "1.0"
    author = "SDR Scanner"
    api_version = 2
    input = INPUT_AUDIO
    modes = ("FM", "AM", "USB", "LSB")
    columns = (("channel", "Channel"), ("rssi", "Signal (dBFS)"),
               ("noise", "Noise floor (dBFS)"), ("snr", "SNR (dB)"))
    settings = (
        Setting("adapt", "Noise-floor adaptation", "choice", "normal",
                help="How quickly the learned noise floor follows a changing band",
                choices=(("fast", "Fast"), ("normal", "Normal"), ("slow", "Slow"))),
        Setting("scale", "Gauge full scale", "int", 40, help="The SNR (dB) at the right-hand end of the bar",
                minimum=10, maximum=120),
        Setting("peak_hold", "Show a peak-hold marker", "bool", True),
    )

    def __init__(self, host):
        super().__init__(host)
        self._ch: dict[str, _State] = {}
        self._read_settings()

    def _read_settings(self) -> None:
        self._rise = _RISE.get(self.host.setting("adapt"), _RISE["normal"])
        self._scale = int(self.host.setting("scale"))
        self._peak = bool(self.host.setting("peak_hold"))

    def settings_changed(self) -> None:
        self._read_settings()

    def channel_removed(self, channel_id: str) -> None:
        # Drop our state; the panel ages the channel's gauge out on its own once updates stop.
        self._ch.pop(channel_id, None)

    def process(self, block: ChannelBlock) -> None:
        st = self._ch.get(block.channel_id)
        if st is None:
            st = self._ch[block.channel_id] = _State(block.channel_name, block.rssi_db)
        st.name = block.channel_name
        st.rssi = block.rssi_db
        st.active = bool(block.carrier)
        # Track the noise floor from quiet moments: fall quickly to a new low, rise slowly otherwise.
        if block.rssi_db < st.floor:
            st.floor += FLOOR_FALL * (block.rssi_db - st.floor)
        elif not block.carrier:
            st.floor += self._rise * (block.rssi_db - st.floor)
        st.snr = max(0.0, block.rssi_db - st.floor)
        if block.time - st.last_pub >= PUBLISH_INTERVAL or not st.seen:
            st.last_pub = block.time
            st.seen = True
            self.host.publish({
                "_key": block.channel_id, "channel": st.name,
                "rssi": round(st.rssi, 1), "noise": round(st.floor, 1), "snr": round(st.snr, 1),
                "active": st.active, "_scale": self._scale, "_peak": self._peak,
            })

    def create_panel(self, parent=None) -> Optional[object]:
        from .panel import GaugePanel        # imported lazily: only on the GUI thread, needs PySide6
        return GaugePanel(parent)

    @classmethod
    def self_test(cls, run):
        import numpy as np
        rows = run(np.zeros(4800, dtype=np.float32))
        if not rows:
            raise RuntimeError("no reading produced")
        r = rows[0]
        rssi, snr = float(r["rssi"]), float(r["snr"])
        if abs(rssi + 40.0) > 0.5:
            raise RuntimeError(f"reported signal {rssi} dBFS (expected about -40)")
        if snr < 0 or snr > 200:
            raise RuntimeError(f"implausible SNR {snr} dB")
        return f"signal meter read {rssi:.0f} dBFS, SNR {snr:.0f} dB"
