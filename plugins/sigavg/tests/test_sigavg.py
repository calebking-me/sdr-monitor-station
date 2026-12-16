"""Signal average: sliding average and best level."""

from __future__ import annotations

import numpy as np

from sigavg import SignalAveragePlugin
from sdrscanner.plugins.api import ChannelBlock
from sdrscanner.plugins.testing import FakeHost


def test_signal_average_sliding_and_best():
    host = FakeHost(SignalAveragePlugin, period=2.0)
    p = SignalAveragePlugin(host)
    rate = 16000

    def block(level, t, start):
        n = 1600
        x = (level * np.exp(2j * np.pi * 500 * np.arange(n) / rate)).astype(np.complex64)
        return ChannelBlock("c", "Beacon", 144e6, "FM", rate, x, t, -50, True, start)
    pos = 0
    for i in range(30):                           # 3 s at -40 dBFS
        p.process(block(0.01, i * 0.1, pos))
        pos += 1600
    for i in range(30, 60):                       # then 3 s at -30 dBFS
        p.process(block(0.0316, i * 0.1, pos))
        pos += 1600
    last = host.records[-1]
    assert abs(last["avg"] + 30) < 0.3 and abs(last["best"] + 30) < 0.3
    assert abs(last["period"] - 2.0) < 0.15
    p.reset()
    assert p.stats("c") is None
