"""Decoder plugins added for the roadmap: real-world vectors where published, noise, edge cases."""

from __future__ import annotations

import numpy as np

from sdrscanner.plugins.builtin.adsb.modes import cpr_global, parse as adsb_parse
from sdrscanner.plugins.builtin.ais.messages import encode_position, parse as ais_parse  # noqa: F401
from sdrscanner.plugins.builtin.aprs import AprsPlugin
from sdrscanner.plugins.builtin.aprs.ax25 import build_frame, mic_e, parse_info
from sdrscanner.plugins.builtin.ism.pulses import analyse
from sdrscanner.plugins.builtin.rds.rds import block_ok, check_word
from sdrscanner.plugins.builtin.sigavg import SignalAveragePlugin
from sdrscanner.plugins.api import ChannelBlock
from sdrscanner.plugins.toolkit import (
    afsk_modulate, crc16_x25, hdlc_frame, int_to_bits, nrzi_encode,
)
from tests.plugin_helpers import FakeHost, feed


def _hex_bits(h: str) -> list[int]:
    return int_to_bits(int(h, 16), 112)


def test_adsb_published_examples():
    """Examples from 'The 1090 MHz Riddle'."""
    assert adsb_parse(_hex_bits("8D4840D6202CC371C32CE0576098"))["callsign"] == "KLM1023"
    e = adsb_parse(_hex_bits("8D40621D58C382D690C8AC2863A7"))
    o = adsb_parse(_hex_bits("8D40621D58C386435CC412692AD6"))
    assert e["alt_ft"] == 38000
    assert cpr_global(e["cpr"], o["cpr"], latest_odd=False) == (52.2572, 3.91937)
    v = adsb_parse(_hex_bits("8D485020994409940838175B284F"))
    assert v["speed_kt"] == 159 and v["track"] == 183 and v["vrate_fpm"] == -832
    bad = _hex_bits("8D4840D6202CC371C32CE0576099")
    assert adsb_parse(bad) is None                          # CRC catches a flipped bit


def test_crc16_x25_check_value():
    assert crc16_x25(b"123456789") == 0x906E


def test_rds_checkwords_detect_errors():
    w = (0xC201 << 10) | (check_word(0xC201) ^ 0x0FC)
    assert block_ok(w) == "A"
    assert block_ok(w ^ (1 << 13)) is None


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


def test_ais_class_b_and_unavailable_position():
    from sdrscanner.plugins.builtin.ais.messages import bits_payload
    b = int_to_bits(18, 6) + [0, 0] + int_to_bits(244123456, 30) + [0] * 8 + int_to_bits(50, 10) + [0]
    b += int_to_bits(round(4.3 * 600000), 28) + int_to_bits(round(52.1 * 600000), 27)
    b += int_to_bits(900, 12) + int_to_bits(90, 9) + [0] * (168 - len(b) - 21)
    m = ais_parse(bits_payload(b))
    assert m["type"] == 18 and m["lat"] == 52.1 and m["lon"] == 4.3 and m["status"] == "class B"
    assert m["speed"] == 5.0 and m["course"] == 90.0
    na = ais_parse(encode_position(244123456, 91.0, 181.0))
    assert na["lat"] is None and na["lon"] is None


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


def test_ism_rejects_noise_like_packets():
    rng = np.random.default_rng(3)
    assert analyse(list(rng.integers(5, 60, 30)), list(rng.integers(5, 60, 30)), 48000) is None
    assert analyse([20, 20, 20], [20, 20, 20], 48000) is None
