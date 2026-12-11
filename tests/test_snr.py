"""Signal / SNR meter plugin: the noise-floor tracker and the gauge panel."""

from __future__ import annotations

import numpy as np
import pytest

from sdrscanner.plugins.api import ChannelBlock
from sdrscanner.plugins.builtin.snr import SnrPlugin
from plugin_helpers import FakeHost


def _block(cid, rssi, carrier, t, name="A"):
    return ChannelBlock(cid, name, 150e6, "FM", 48_000, np.zeros(256, dtype=np.float32), t, rssi,
                        carrier, 0, carrier)


def test_snr_is_signal_above_the_learned_noise_floor():
    host = FakeHost(SnrPlugin)
    p = SnrPlugin(host)
    t = 1_700_000_000.0
    # Quiet floor around -95 dBFS.
    for i in range(20):
        p.process(_block("c", -95.0, False, t + i * 0.1))
    # Then a signal at -55 dBFS: SNR about 40 dB.
    for i in range(5):
        p.process(_block("c", -55.0, True, t + 2.0 + i * 0.1))
    last = host.final()[-1]
    assert last["rssi"] == -55.0
    assert 35 <= last["snr"] <= 45
    assert last["active"] is True


def test_floor_falls_fast_to_a_new_low():
    host = FakeHost(SnrPlugin)
    p = SnrPlugin(host)
    t = 1_700_000_000.0
    p.process(_block("c", -60.0, False, t))             # floor seeds high
    for i in range(10):
        p.process(_block("c", -100.0, False, t + 0.2 + i * 0.1))
    assert host.final()[-1]["noise"] <= -90             # dropped quickly (far) towards the new low


def test_panel_builds_and_takes_records(qapp):
    from sdrscanner.plugins.builtin.snr.panel import GaugePanel
    panel = GaugePanel()
    panel.add_records([{"_key": "c", "channel": "A", "rssi": -50.0, "noise": -90.0, "snr": 40.0,
                        "active": True, "_scale": 40, "_peak": True}])
    panel._canvas.repaint()
    assert "c" in panel._canvas._rows
    panel.deleteLater()


@pytest.fixture
def qapp():
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    yield app
