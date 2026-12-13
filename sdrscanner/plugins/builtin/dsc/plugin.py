"""DSC (#32): maritime Digital Selective Calling - distress, urgency, safety and routine calls.

VHF DSC (channel 70, 156.525 MHz) is 1200 baud FSK 1300/2100 Hz on FM; HF DSC
(2187.5, 4207.5, 6312, 8414.5, 12577, 16804.5 kHz) is 100 baud FSK 1615/1785 Hz
on USB. Both use the ITU-R M.493 character code shared with ATIS. Distress calls
raise an alert and their position goes on the map. Uses only the public plugin API.
"""

from __future__ import annotations

from datetime import datetime

import numpy as np

from sdrscanner.plugins.api import INPUT_AUDIO, ChannelBlock, Plugin, Setting

from .dsc import find_calls, interpret

VHF = {"baud": 1200.0, "one": 1300.0, "zero": 2100.0, "window": 2.0, "tail": 0.7}
HF = {"baud": 100.0, "one": 1615.0, "zero": 1785.0, "window": 14.0, "tail": 7.0}


def demodulate(x: np.ndarray, rate: float, p: dict) -> np.ndarray:
    """Bits (one per symbol) from AFSK audio; each tone is normalised so de-emphasis doesn't bias it."""
    win = max(4, int(round(rate / p["baud"])))
    n = np.arange(len(x))
    k = np.ones(win)

    def mag(f):
        z = x * np.exp(-2j * np.pi * f * n / rate)
        return np.hypot(np.convolve(z.real, k, "same"), np.convolve(z.imag, k, "same"))
    one, zero = mag(p["one"]), mag(p["zero"])
    one /= np.percentile(one, 90) + 1e-9
    zero /= np.percentile(zero, 90) + 1e-9
    soft = one - zero
    spb = rate / p["baud"]
    nb = int(len(soft) / spb)
    if nb < 2:
        return np.zeros(0, np.int8)
    centres = np.arange(nb) * spb
    best, best_c = 0.0, -1.0
    for frac in np.linspace(0, 1, 12, endpoint=False):
        idx = np.clip((centres + frac * spb).astype(int), 0, len(soft) - 1)
        c = float(np.mean(np.abs(soft[idx])))
        if c > best_c:
            best_c, best = c, frac
    idx = np.clip((centres + best * spb).astype(int), 0, len(soft) - 1)
    return (soft[idx] > 0).astype(np.int8)


class DscPlugin(Plugin):
    id = "dsc"
    name = "DSC (marine)"
    description = ("Decodes maritime DSC calls: VHF channel 70 (FM) and the HF DSC frequencies (USB). Distress "
                   "calls alert and show their position on the map.")
    version = "1.0"
    author = "SDR Scanner"
    api_version = 3
    input = INPUT_AUDIO
    modes = ("FM", "USB")
    columns = (("time", "Time"), ("channel", "Channel"), ("format", "Call"), ("category", "Category"),
               ("from", "From (MMSI)"), ("to", "To"), ("details", "Details"), ("quality", "Check"))
    settings = (Setting("alert", "Alert on", "choice", "distress",
                        choices=(("distress", "Distress"), ("urgency", "Distress and urgency"),
                                 ("all", "Every call"), ("none", "Nothing"))),)

    def __init__(self, host):
        super().__init__(host)
        self._buf: dict[str, list] = {}
        self._seen: dict[tuple, float] = {}

    def channel_removed(self, channel_id: str) -> None:
        st = self._buf.pop(channel_id, None)
        if st:
            self._decode(channel_id, st, final=True)

    def process(self, block: ChannelBlock) -> None:
        st = self._buf.setdefault(block.channel_id, [[], 0, block])
        st[0].append(np.asarray(block.samples, dtype=np.float64))
        st[1] += len(block.samples)
        st[2] = block
        p = HF if block.mode == "USB" else VHF
        if st[1] >= p["window"] * block.rate:
            self._decode(block.channel_id, st, final=False)

    def _decode(self, cid: str, st: list, final: bool) -> None:
        block = st[2]
        p = HF if block.mode == "USB" else VHF
        x = np.concatenate(st[0]) if st[0] else np.zeros(0)
        if not final:
            tail = int(p["tail"] * block.rate)
            st[0], st[1] = [x[-tail:]], min(len(x), tail)
        if np.max(np.abs(x), initial=0) < 1e-4:
            return
        for call in find_calls(demodulate(x, block.rate, p)):
            info = interpret(call["content"])
            key = (cid, tuple(call["content"]))
            if block.time - self._seen.get(key, -1e9) < 60:
                continue                                   # the same call seen again in the overlap
            self._seen[key] = block.time
            details = ", ".join(f"{k} {info[k]}" for k in ("nature", "position", "time", "telecommand", "channel",
                                                            "eos") if info.get(k))
            self.host.publish({"time": datetime.fromtimestamp(block.time).strftime("%H:%M:%S"),
                               "channel": block.channel_name, "format": info["format"],
                               "category": info.get("category", ""), "from": info.get("from", ""),
                               "to": info.get("to", ""), "details": details,
                               "quality": "ok" if call["ecc_ok"] else "error check failed"})
            cat = info.get("category", "")
            want = self.host.setting("alert")
            if (want == "all" or (want in ("distress", "urgency") and cat == "distress")
                    or (want == "urgency" and cat == "urgency")):
                self.host.alert(f"DSC {cat.upper()} from {info.get('from')}: {details}")

    @classmethod
    def self_test(cls, run):
        from sdrscanner.plugins.toolkit import afsk_modulate
        from .dsc import call_bits, mmsi_chars
        content = [112, 112] + mmsi_chars("366123450") + [105, 14, 3, 0, 74, 0, 12, 34, 100, 127]   # 40°30'N 074°00'W
        x = afsk_modulate(call_bits(content), 48000, VHF["one"], VHF["zero"], VHF["baud"])
        rows = run(np.concatenate((np.zeros(4800, np.float32), x, np.zeros(9600, np.float32))))
        if not rows or rows[0]["from"] != "366123450" or "sinking" not in rows[0]["details"]:
            raise RuntimeError(f"decoded {rows}")
        return f"{rows[0]['format']} call from {rows[0]['from']}: {rows[0]['details']}"
