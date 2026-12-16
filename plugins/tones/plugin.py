"""Tone signalling (#33): DTMF digits, sequential 5-tone (ZVEI1 / CCIR / EEA) and aviation SELCAL.

Goertzel-style tone detection on 10 ms frames. Uses only the public plugin API.
"""

from __future__ import annotations

from datetime import datetime

import numpy as np

from sdrscanner.plugins.api import INPUT_AUDIO, ChannelBlock, Plugin, Setting

from .tones import RATE, ToneDetector


class TonesPlugin(Plugin):
    id = "tones"
    name = "DTMF / 5-tone / SELCAL"
    description = ("Decodes DTMF digits, sequential 5-tone calls (ZVEI1, CCIR or EEA) and aviation SELCAL "
                   "codes, with alerts on chosen codes.")
    version = "1.0"
    author = "SDR Scanner"
    api_version = 3
    input = INPUT_AUDIO
    modes = ("FM", "AM", "USB", "LSB")
    columns = (("time", "Time"), ("channel", "Channel"), ("kind", "Signalling"), ("code", "Code"))
    settings = (
        Setting("dtmf", "DTMF", "bool", True),
        Setting("five", "5-tone system", "choice", "ZVEI1",
                choices=(("off", "Off"), ("ZVEI1", "ZVEI1"), ("CCIR", "CCIR"), ("EEA", "EEA"))),
        Setting("selcal", "SELCAL", "bool", True),
        Setting("alert_codes", "Alert on these codes", "text", "",
                "Comma-separated, e.g. 12345, AB-CD, *911#"),
    )

    def __init__(self, host):
        super().__init__(host)
        self._det: dict[str, tuple] = {}
        self.settings_changed()

    def settings_changed(self) -> None:
        self._alerts = {c.strip().upper() for c in str(self.host.setting("alert_codes")).split(",") if c.strip()}
        self._det.clear()

    def _detector(self, block: ChannelBlock):
        st = self._det.get(block.channel_id)
        if st is None:
            five = self.host.setting("five")
            det = ToneDetector(lambda k, c, b=block: self._event(b, k, c), bool(self.host.setting("dtmf")),
                               None if five == "off" else five, bool(self.host.setting("selcal")))
            from scipy.signal import firwin
            st = self._det[block.channel_id] = [det, firwin(63, 3600, fs=block.rate), np.zeros(62), block]
        st[3] = block
        return st

    def process(self, block: ChannelBlock) -> None:
        st = self._detector(block)
        from scipy.signal import lfilter
        y, st[2] = lfilter(st[1], 1.0, np.asarray(block.samples, dtype=np.float64), zi=st[2])
        st[0].on_event = lambda k, c, b=block: self._event(b, k, c)
        st[0].push(y[:: block.rate // RATE])

    def channel_removed(self, channel_id: str) -> None:
        st = self._det.pop(channel_id, None)
        if st:
            st[0].flush()

    def _event(self, block: ChannelBlock, kind: str, code: str) -> None:
        self.host.publish({"time": datetime.fromtimestamp(block.time).strftime("%H:%M:%S"),
                           "channel": block.channel_name, "kind": kind, "code": code})
        if code.upper() in self._alerts:
            self.host.alert(f"{kind} {code} on {block.channel_name}")

    @classmethod
    def self_test(cls, run):
        from .tones import dtmf_signal, five_tone_signal, selcal_signal
        z = np.zeros(24000, np.float32)
        rows = run(np.concatenate((z, dtmf_signal("123#"), z, five_tone_signal("12234"), z, selcal_signal("AB-CD"),
                                   z, z, z, z)))
        got = {(r["kind"], r["code"]) for r in rows}
        want = {("DTMF", "123#"), ("5-tone ZVEI1", "12234"), ("SELCAL", "AB-CD")}
        if not want <= got:
            raise RuntimeError(f"decoded {sorted(got)}")
        return "DTMF 123#, ZVEI1 12234, SELCAL AB-CD"
