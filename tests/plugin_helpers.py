"""A stand-in for the program around a plugin (tests feed blocks straight to it)."""

from __future__ import annotations

from pathlib import Path

import numpy as np

from sdrscanner.plugins.api import ChannelBlock, PluginHost


class FakeHost(PluginHost):
    def __init__(self, plugin_cls, data_dir: Path | None = None, **values):
        self.defaults = {s.key: s.default for s in plugin_cls.settings}
        self.values = values
        self.records: list[dict] = []
        self.alerts: list[str] = []
        self.messages: list[str] = []
        self.audio: list[tuple[str, np.ndarray, int]] = []
        self._dir = data_dir

    def setting(self, key):
        return self.values[key] if key in self.values else self.defaults[key]

    def publish(self, record):
        self.records.append(dict(record))

    def alert(self, text):
        self.alerts.append(text)

    def message(self, text):
        self.messages.append(text)

    def play(self, channel_id, samples, rate):
        self.audio.append((channel_id, np.asarray(samples), rate))

    def data_dir(self):
        self._dir.mkdir(parents=True, exist_ok=True)
        return self._dir

    def final(self) -> list[dict]:
        """Records with their latest version only (rows that were updated by _key)."""
        rows: dict = {}
        for i, r in enumerate(self.records):
            rows[r.get("_key", i)] = r
        return list(rows.values())


def feed(plugin, x, cid="ch1", name="Test", mode="FM", freq=150e6, squelch=None, t0=1_700_000_000.0,
         block=2640, start=0) -> int:
    """Send x in blocks like the engine does; squelch(i) gives the squelch state of the block at i."""
    pos = start
    for i in range(0, len(x), block):
        b = np.asarray(x[i:i + block], dtype=np.float32)
        is_open = True if squelch is None else bool(squelch(i))
        plugin.process(ChannelBlock(cid, name, freq, mode, 48_000, b, t0 + i / 48_000, -40.0, is_open, pos,
                                    is_open))
        pos += len(b)
    return pos
