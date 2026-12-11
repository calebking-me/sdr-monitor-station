"""DMR plugin: air-interface codes, the receiver, call tracking and the voice decoder pipe."""

from __future__ import annotations

import sys
import threading
import time

import numpy as np
import pytest
from plugin_helpers import FakeHost, feed

from sdrscanner.plugins.builtin.dmr import codec as C
from sdrscanner.plugins.builtin.dmr import DmrPlugin, Receiver, discriminator

FAKE_DECODER = """
import array, math, sys
out = sys.stdout.buffer
while True:
    d = sys.stdin.buffer.read(5280)
    if not d:
        break
    out.write(array.array("h", [int(8000 * math.sin(i * 0.3)) for i in range(880)]).tobytes())
    out.flush()
"""


def repeater(superframes=3, seed=1):
    s1 = C.voice_call_bursts(cc=1, dst=91, src=3101234, group=True, superframes=superframes, seed=seed)
    s2 = [C.idle_burst(1)] * 3 + C.voice_call_bursts(cc=1, dst=5678, src=1234, group=False,
                                                       superframes=superframes - 1, seed=seed + 1)
    return C.repeater_symbols(s1, s2, cc=1)


def receive(x, block=2640):
    got = []
    rx = Receiver(got.append)
    for i in range(0, len(x), block):
        rx.push(x[i:i + block])
    return got


# ---------------------------------------------------------------------------- codes

def test_codes_match_the_standard_and_correct_errors():
    # Published code words (ETSI TS 102 361-1 Annex B tables) for data 1 and 2.
    assert C.golay2087_encode(1) == (1 << 12) | (0x475 << 1) | 1
    assert C.golay2087_encode(2) == (2 << 12) | (0x49F << 1) | 0
    assert C.qr1676_encode(1) == 0x0273 and C.qr1676_encode(2) == 0x04E5
    rng = np.random.default_rng(1)
    for _ in range(100):
        m = int(rng.integers(0, 256))
        w = C.golay2087_encode(m)
        for k in rng.choice(np.arange(1, 20), 3, replace=False):
            w ^= 1 << int(k)
        assert C.golay2087_decode(w) == m
        m7 = int(rng.integers(0, 128))
        q = C.qr1676_encode(m7)
        for k in rng.choice(np.arange(1, 16), 2, replace=False):
            q ^= 1 << int(k)
        assert C.qr1676_decode(q) == m7
    info = rng.integers(0, 2, 96).tolist()
    raw = C.bptc_encode(info)
    bad = list(raw)
    for k in rng.choice(196, 3, replace=False):
        bad[int(k)] ^= 1
    assert C.bptc_decode(bad)[0] == info


def test_link_control_round_trips():
    lc = C.make_lc(91, 3101234, group=True, options=0x40)
    assert C.full_lc_check(C.full_lc_encode(lc, C.HEADER_MASK), C.HEADER_MASK) == lc
    assert C.full_lc_check(C.full_lc_encode(lc, C.HEADER_MASK), C.TERMINATOR_MASK) is None
    frags = C.embedded_lc_encode(lc)
    frags[0][3] ^= 1                                     # row 3: corrected by its Hamming code
    frags[2][7] ^= 1                                     # row 7 (column parity): tolerated alone
    assert C.embedded_lc_decode(frags) == lc
    frags[3][31] ^= 1                                    # a second column-parity error: rejected
    assert C.embedded_lc_decode(frags) is None
    assert C.parse_lc(lc) == {"group": True, "fid": 0, "options": 0x40, "dst": 91, "src": 3101234}
    for tc in (0, 1):
        cach = C.cach_encode(tc)
        cach[C.TACT_POSITIONS[3]] ^= 1
        assert C.tact_decode(cach)[1] == tc


# ---------------------------------------------------------------------------- receiver

@pytest.mark.parametrize("noise", [0.0, 0.3])
def test_repeater_bursts_slots_and_ids(noise):
    got = receive(discriminator(repeater(), noise=noise, lead=3000))
    assert len(got) >= 40
    assert sum(1 for b in got if b.emb) == 25                       # voice B-F of 5 superframes
    ids = {(b.slot, b.lc["dst"], b.lc["src"], b.lc["group"]) for b in got if b.lc}
    assert ids == {(1, 91, 3101234, True), (2, 5678, 1234, False)}
    assert {b.cc for b in got if b.sync and b.sync.endswith("data")} == {1}


def test_wide_channel_level_offset_and_clock_error():
    x = discriminator(repeater(), noise=0.15, lead=3000, deviation_hz=5_000.0) + 0.3     # 25 kHz channel
    n = int(len(x) * (1 + 120e-6))
    x = np.interp(np.arange(n) * (len(x) / n), np.arange(len(x)), x)                       # 120 ppm
    ids = {(b.slot, b.lc["dst"]) for b in receive(x, block=1777) if b.lc}
    assert ids == {(1, 91), (2, 5678)}


def test_direct_mode_simplex_call():
    syms = []
    for b in C.voice_call_bursts(cc=7, dst=99, src=2345678, superframes=2, bs=False, seed=5):
        syms += [0] * 12 + C.bits_to_symbols(b) + [0] * 144      # one slot used, the other empty
    x = discriminator(syms, lead=4000) + np.random.default_rng(3).normal(0, 0.3, len(syms) * 10 + 4000)
    got = receive(x)
    assert {(b.sync, b.cc, b.lc["dst"], b.lc["src"]) for b in got if b.lc and b.sync} == \
        {("ms_data", 7, 99, 2345678)}
    assert sum(1 for b in got if b.emb) == 10 and all(b.slot is None for b in got)


def test_no_false_bursts_from_noise():
    rng = np.random.default_rng(11)
    got = receive(np.concatenate([rng.normal(0, level, 48_000 * 20) for level in (0.3, 1.0, 3.0)]))
    assert got == []


# ---------------------------------------------------------------------------- plugin

def test_calls_are_listed_updated_and_alerted():
    host = FakeHost(DmrPlugin, alert_ids="5000-6000")
    p = DmrPlugin(host)
    x = np.concatenate((discriminator(repeater(4), noise=0.2, lead=3000),
                        np.random.default_rng(1).normal(0, 0.5, 96_000)))
    feed(p, x, name="Rpt")
    p.stop()
    rows = {r["slot"]: r for r in host.final()}
    assert rows["1"]["type"] == "Group" and rows["1"]["to"] == 91 and rows["1"]["from"] == 3101234
    assert rows["2"]["type"] == "Private" and rows["2"]["to"] == 5678 and rows["2"]["from"] == 1234
    assert rows["1"]["status"] == rows["2"]["status"] == "ended"
    # Header to terminator: 26 bursts of the slot, 60 ms apart.
    assert rows["1"]["duration"] == pytest.approx(1.56, abs=0.1) and isinstance(rows["1"]["duration"], float)
    assert rows["2"]["alert"] and not rows["1"]["alert"]
    assert host.alerts == ["DMR call to ID 5678 from 1234 (Rpt, slot 2)"]
    assert len(host.records) > len(rows)                      # updated while on the air


def test_direct_mode_call_with_talker_alias():
    host = FakeHost(DmrPlugin)
    p = DmrPlugin(host)
    dm = C.voice_call_bursts(cc=1, dst=9, src=2401234, group=True, bs=False, talker_alias="PD0ABC Jan")
    feed(p, discriminator(C.direct_symbols(dm), lead=4000, noise=0.15), name="DMO")
    p.stop()
    hit = [r for r in host.final() if r.get("from") == 2401234]
    assert hit, host.final()
    assert hit[-1]["alias"] == "PD0ABC Jan"
    assert hit[-1]["type"].startswith("Direct") and hit[-1]["slot"] == "—"
    assert any("talker alias" in m.lower() for m in host.messages)


def test_encrypted_voice_is_flagged_not_decrypted():
    host = FakeHost(DmrPlugin)
    p = DmrPlugin(host)
    enc = C.voice_call_bursts(cc=1, dst=1234, src=5678, group=False, superframes=2, options=0x40)
    feed(p, discriminator(C.repeater_symbols(enc, [], cc=1), lead=3000), name="Rpt")
    p.stop()
    rows = host.final()
    assert rows and any("encrypted" in r["type"] for r in rows)
    # The plugin never exposes decrypted content: there is no decoder for the scrambled voice.
    assert all("key" not in r for r in rows)


def test_the_start_is_kept_when_the_squelch_opens_late():
    host = FakeHost(DmrPlugin)
    feed(DmrPlugin(host), discriminator(repeater(), lead=2000), squelch=lambda i: i >= 2640)
    assert {r["to"] for r in host.final()} == {91, 5678}


def test_digital_noise_is_silenced_while_dmr_is_received():
    host = FakeHost(DmrPlugin)
    p = DmrPlugin(host)
    feed(p, discriminator(repeater(), lead=3000))
    assert p.wants_audio_for("ch1") and not p.wants_audio_for("other")
    host = FakeHost(DmrPlugin, mute=False)
    p = DmrPlugin(host)
    feed(p, discriminator(repeater(), lead=3000))
    assert not p.wants_audio_for("ch1")


def test_voice_decoder_program_audio_is_played(tmp_path):
    script = tmp_path / "fake_decoder.py"
    script.write_text(FAKE_DECODER)
    host = FakeHost(DmrPlugin, decoder=f'"{sys.executable}" "{script}"', decoder_rate=8000)
    p = DmrPlugin(host)
    feed(p, discriminator(repeater(), lead=3000))
    end = time.time() + 5
    while time.time() < end and len(host.audio) < 5:
        time.sleep(0.05)
    assert host.audio and host.audio[0][0] == "ch1" and host.audio[0][2] == 8000
    assert np.max(np.abs(host.audio[0][1])) == pytest.approx(8000 / 32768, abs=0.01)
    assert p.wants_audio_for("ch1")
    p.stop()
    assert not [t for t in threading.enumerate() if t.name.startswith("dmr-decoder")]


def test_voice_decoder_problems_are_reported(tmp_path):
    host = FakeHost(DmrPlugin, decoder=str(tmp_path / "no_such_decoder"))
    p = DmrPlugin(host)
    feed(p, discriminator(repeater(), lead=3000))
    assert len(host.messages) == 1 and "cannot start the voice decoder" in host.messages[0]
    host = FakeHost(DmrPlugin, decoder=f'"{sys.executable}" -c "pass"')
    p = DmrPlugin(host)
    n = feed(p, discriminator(repeater(), lead=3000))
    time.sleep(0.5)
    feed(p, discriminator(repeater(), lead=3000), start=n + 10)
    p.stop()
    assert any("the voice decoder stopped" in m for m in host.messages)
