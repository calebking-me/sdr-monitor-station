"""APRS: message formats, and a packet through noise."""

from __future__ import annotations

import numpy as np

from aprs import AprsPlugin
from aprs.ax25 import build_frame, mic_e, parse_info
from sdrscanner.plugins.testing import FakeHost, feed
from sdrscanner.plugins.toolkit import afsk_modulate, hdlc_frame, nrzi_encode


def test_aprs_formats():
    p = parse_info("APRS", "=4903.50N/07201.75W-PHG2360")
    assert p["type"] == "position" and p["lat"] == 49.05833 and p["lon"] == -72.02917
    m = parse_info("APRS", ":N0CALL   :hello there{12")
    assert m == {"type": "message", "addressee": "N0CALL", "text": "hello there", "msgno": "12"}
    assert parse_info("APRS", ">Net tonight")["text"] == "Net tonight"
    # Mic-E: destination S32U6T = 33°25.64' N (4th char north, 5th no +100 offset, 6th west);
    # info "(_f = 12°07.74'.
    me = mic_e("S32U6T", "`(_fn\"Oj/]")
    assert me is not None and abs(me["lat"] - 33.4273) < 0.001 and abs(me["lon"] + 12.129) < 0.001
    me100 = mic_e("S32UZT", "`(_fn\"Oj/]")                 # 5th char P-Z: +100 degrees
    assert abs(me100["lon"] + 112.129) < 0.001


def test_aprs_through_noise_and_publishes_position():
    class Host(FakeHost):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            self.positions = []

        def position(self, rep):
            self.positions.append(rep)
    host = Host(AprsPlugin)
    p = AprsPlugin(host)
    frame = build_frame("W1AW-7", "APRS", "!4140.00N/07240.00W>hi")
    bits = nrzi_encode([0, 1, 1, 1, 1, 1, 1, 0] * 40 + hdlc_frame(frame))
    x = afsk_modulate(bits, 48000, 1200, 2200, 1200, amp=0.4)
    x = x + np.random.default_rng(2).normal(0, 0.12, len(x)).astype(np.float32)
    feed(p, np.concatenate((np.zeros(2400, np.float32), x, np.zeros(4800, np.float32))))
    assert host.records and host.records[0]["from"] == "W1AW-7"
    assert host.positions and host.positions[0]["kind"] == "station"
