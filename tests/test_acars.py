"""ACARS decoder: block format and CRC, the MSK modem, framing and correction, and the plugin."""

from __future__ import annotations

import csv

import numpy as np
import pytest
from plugin_helpers import FakeHost, feed
from scipy import signal as sps

from sdrscanner.plugins.builtin.acars import code as C
from sdrscanner.plugins.builtin.acars import framer as F
from sdrscanner.plugins.builtin.acars import modem as M
from sdrscanner.plugins.builtin.acars.plugin import NEWLINE, AcarsPlugin, display_text

BANDPASS = sps.butter(4, [300.0, 3000.0], btype="bandpass", fs=48_000, output="sos")   # the receiver's voice filter
DOWN = C.build_block("2", ".N123AB", "H1", "3", "M01AUA0123POS N47.1 W122.3\r\nFL350")
UP = C.build_block("2", ".N123AB", "SQ", "A", "02XAKSEA")


def audio(blocks, snr=None, seed=0, clock=1.0, amplitude=0.3):
    x = np.concatenate([M.msk_audio(C.bits_lsb_first(C.transmitted_bytes([b])), clock=clock, amplitude=amplitude)
                        for b in blocks]).astype(np.float64)
    if snr is not None:
        x = x + np.random.default_rng(seed).standard_normal(len(x)) * amplitude / 10 ** (snr / 20)
    return sps.sosfilt(BANDPASS, x).astype(np.float32)


def decode(x):
    return F.find_blocks(M.demodulate(x)[0])


# ---------------------------------------------------------------------------- block format

def test_crc_is_kermit_and_blocks_check_out():
    assert C.crc16(b"123456789") == 0x2189                 # CRC-16/KERMIT check value
    assert C.crc16(DOWN[:-1]) == 0                         # mode .. suffix + BCS (low byte first) -> 0
    assert DOWN[-1] == C.DEL
    assert all(C.parity_ok(b) for b in DOWN[:-3])          # every character has odd parity


def test_syndromes_locate_single_bit_errors():
    data = bytearray(DOWN[:-1])
    for byte, bit in ((0, 0), (5, 7), (len(data) - 1, 3)):
        bad = bytearray(data)
        bad[byte] ^= 1 << bit
        d = C.SYNDROME_AT[C.crc16(bad)]
        assert (len(data) - 1 - d // 8, 7 - d % 8) == (byte, bit)


# ---------------------------------------------------------------------------- modem + framing

def test_decodes_downlink_and_uplink_fields():
    got = decode(audio([DOWN, UP]))
    assert len(got) == 2
    d, u = got
    assert d.downlink and d.address == "N123AB" and d.label == "H1" and d.block_id == "3"
    assert d.msg_no == "M01A" and d.flight == "UA0123" and d.body == "POS N47.1 W122.3\r\nFL350"
    assert d.corrected == 0 and not d.more
    assert not u.downlink and u.label == "SQ" and u.body == "02XAKSEA" and u.flight == ""


def test_block_without_text_and_continued_message():
    ack = C.build_block("2", ".G-ABCD", "_\x7f", "4")
    first = C.build_block("2", ".G-ABCD", "H1", "5", "M03ABA0001PART ONE", suffix=C.ETB)
    a, b = decode(audio([ack, first]))
    assert a.text == "" and a.label == "_\x7f" and a.address == "G-ABCD"
    assert b.more and b.body == "PART ONE"
    assert C.label_text("_\x7f").startswith("_d ")


@pytest.mark.parametrize("snr", [12, 8])
def test_decodes_through_noise_and_clock_error(snr):
    ok = sum(any(b.flight == "UA0123" for b in decode(audio([DOWN], snr, seed, clock=1.00015)))
             for seed in range(10))
    assert ok == 10


def test_every_described_line_code_reading_is_found():
    """The descriptions of ACARS disagree about the tone-to-bit mapping: each reading is tried."""
    d = np.array([1] * 64 + C.bits_lsb_first(C.transmitted_bytes([DOWN])) + [1] * 16, dtype=np.int8)
    alt = (np.arange(len(d)) & 1).astype(np.int8)
    streams = {"1200=changed": d, "1200=changed inverted": 1 - d, "2400=changed": d ^ alt,
               "absolute": np.bitwise_xor.accumulate(d).astype(np.int8)}
    for name, b in streams.items():
        got = F.find_blocks(b)
        assert [g.flight for g in got] == ["UA0123"], name
        assert got[0].reading.startswith(name.split()[0]), name


def bit_stream():
    return np.array([1] * 40 + C.bits_lsb_first(C.transmitted_bytes([DOWN])) + [1] * 16, dtype=np.int8), 80


@pytest.mark.parametrize("flips,fixed", [([(20, 3)], 1), ([(2, 0)], 1), ([(len(DOWN) - 3, 5)], 1),
                                         ([(15, 1), (25, 6)], 2), ([(18, 2), (len(DOWN) - 2, 0)], 2)])
def test_one_and_two_bit_errors_are_corrected(flips, fixed):
    s, start = bit_stream()
    for i, j in flips:
        s[start + 8 * i + j] ^= 1
    got = F.find_blocks(s)
    assert len(got) == 1 and got[0].corrected == fixed and got[0].body == "POS N47.1 W122.3\r\nFL350"


def test_uncorrectable_blocks_are_hidden_or_marked():
    s, start = bit_stream()
    for i in (14, 19, 24):                      # three bit errors: beyond correction
        s[start + 8 * i] ^= 1
    assert F.find_blocks(s) == []               # never a guessed message
    got = F.find_blocks(s, damaged=True)
    assert len(got) == 1 and got[0].corrected == -1
    assert got[0].doubtful_text == [1, 6, 11]   # text characters with bad parity


def test_no_blocks_from_noise():
    rng = np.random.default_rng(5)
    for _ in range(20):
        x = sps.sosfilt(BANDPASS, rng.standard_normal(48_000 * 2) * 0.3)
        assert decode(x) == []
        assert F.find_blocks(rng.integers(0, 2, 6000).astype(np.int8)) == []


def test_through_the_am_receiver():
    """An AM transmission with a carrier offset, received by the program's own channel filter, AM
    detector and voice filter, decodes."""
    from sdrscanner.config import ChannelConfig
    from sdrscanner.dsp import Channelizer, ChannelProcessor
    fs, off = 2_400_000, 300_000.0
    aud = M.msk_audio(C.bits_lsb_first(C.transmitted_bytes([DOWN])), amplitude=1.0, lead_s=0.05, tail_s=0.05)
    up = np.repeat(aud.astype(np.float64), fs // 48_000)
    t = np.arange(len(up)) / fs
    x = 0.05 * (1 + 0.6 * up) * np.exp(2j * np.pi * (off + 1500.0) * t)
    rng = np.random.default_rng(2)
    x = x + 0.0015 * (rng.standard_normal(len(x)) + 1j * rng.standard_normal(len(x)))
    chz = Channelizer(fs, 0)
    p = ChannelProcessor(chz, ChannelConfig(frequency=off, mode="AM", bandwidth=10_000, squelch_db=-120))
    rx = np.concatenate([p.process(X, i, chz).audio for i, X in chz.frames(x.astype(np.complex64))])
    assert [b.flight for b in decode(rx)] == ["UA0123"]


# ---------------------------------------------------------------------------- plugin

def run(x, **settings):
    host = FakeHost(AcarsPlugin, **settings)
    p = AcarsPlugin(host)
    feed(p, np.concatenate((x, np.zeros(4800, dtype=np.float32))), name="ACARS 131.550", mode="AM",
         squelch=lambda i: i < len(x))
    return host


def test_plugin_lists_blocks():
    host = run(audio([DOWN, UP]))
    rows = host.final()
    down = next(r for r in rows if r["dir"] == "Down")
    up = next(r for r in rows if r["dir"] == "Up")
    assert down["aircraft"] == "N123AB" and down["flight"] == "UA0123" and down["msg_no"] == "M01A"
    assert down["label"] == "H1 Message to/from terminal" and down["block"] == "3"
    assert down["message"] == "POS N47.1 W122.3" + NEWLINE + "FL350" and down["quality"] == "ok"
    assert up["label"].startswith("SQ") and up["message"] == "02XAKSEA"


def test_plugin_filters_and_alerts():
    assert [r["dir"] for r in run(audio([DOWN, UP]), hide_labels="SQ").final()] == ["Down"]
    assert run(audio([DOWN, UP]), only="BA*").final() == []
    assert [r["flight"] for r in run(audio([DOWN, UP]), only="UA*").final()] == ["UA0123"]
    host = run(audio([DOWN]), alert_keywords="fl350")
    assert host.final()[0]["alert"] and host.alerts and "UA0123" in host.alerts[0]
    host = run(audio([DOWN]), alert_aircraft="N123*")
    assert host.final()[0]["alert"]
    assert run(audio([C.build_block("2", ".N1", "Q0", "7")]), hide_empty=True).final() == []


def test_retransmissions_collapse_into_one_row():
    host = run(audio([DOWN, DOWN]))
    rows = host.final()
    assert len(rows) == 1 and "(×2)" in rows[0]["time"]
    assert len(run(audio([DOWN, DOWN]), repeats=0).final()) == 2


def test_csv_log(tmp_path):
    host = FakeHost(AcarsPlugin, data_dir=tmp_path, csv=True)
    p = AcarsPlugin(host)
    x = audio([DOWN])
    feed(p, np.concatenate((x, np.zeros(4800, dtype=np.float32))), mode="AM", squelch=lambda i: i < len(x))
    files = list(tmp_path.glob("acars-*.csv"))
    rows = list(csv.DictReader(files[0].open(encoding="utf-8", newline="")))
    assert rows[0]["aircraft"] == "N123AB" and rows[0]["flight"] == "UA0123"
    assert rows[0]["text"] == "POS N47.1 W122.3\r\nFL350"          # real line break kept in the file


def test_long_transmissions_are_not_lost_or_doubled():
    """Blocks keep coming without the squelch closing: decoded as the buffer fills, none twice."""
    gap = np.zeros(int(0.4 * 48_000), dtype=np.float32)
    blocks = [C.build_block("2", f".N{i:03d}AB", "H1", str(i % 10), f"M{i:02d}AUA{i:04d}MESSAGE {i}")
              for i in range(8)]
    x = np.concatenate([np.concatenate((audio([b]), gap)) for b in blocks])
    host = FakeHost(AcarsPlugin)
    p = AcarsPlugin(host)
    feed(p, x, mode="AM")                       # squelch open throughout
    p.channel_removed("ch1")
    assert sorted(r["aircraft"] for r in host.final()) == [f"N{i:03d}AB" for i in range(8)]


def test_display_text_marks_follow_line_breaks():
    shown, flags = display_text("AB\r\nC\x01D", doubtful=[4])
    assert shown == "AB" + NEWLINE + "C·D"
    assert [shown[i] for i, f in enumerate(flags) if f] == ["C"]
