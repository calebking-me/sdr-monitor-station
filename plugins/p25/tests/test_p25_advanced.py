"""P25 Advanced mode: the other control-channel and link-control messages, the voice frames' metadata
(header, link control, encryption sync), the rows and columns of advanced mode, and its event log."""

from __future__ import annotations

import csv
import random
import time

import numpy as np
import pytest

from sdrscanner.plugins.api import ChannelBlock
from sdrscanner.plugins.testing import FakeHost
from p25 import P25Plugin
from p25 import fec as F
from p25 import messages as M
from p25 import phase1 as P
from p25.demod import SymbolDemod, modulate
from p25.plugin import BASE_COLUMNS, DETAIL_COLUMNS, EVENT_COLUMNS

NAC = 0x2A0


def u(v: int, n: int) -> bytes:
    return v.to_bytes(n, "big")


def tsbk(op: int, body: bytes, mfid: int = 0) -> bytes:
    assert len(body) == 8
    return M.build_tsbk(op, body, mfid)


def callsign_bytes(text: str) -> bytes:
    v = 0
    for i, ch in enumerate(text.ljust(8)):
        v |= (0 if ch == " " else ord(ch) - 43) << (42 - 6 * i)
    return u(v, 6)


def time_tsbk(date=(2026, 12, 17), hms=(14, 5, 31), offset_min=-300) -> bytes:
    (y, mo, d), (h, mi, s) = date, hms
    o = abs(offset_min)
    b = [0x80 | 0x40 | 0x20 | (0x10 if offset_min < 0 else 0) | ((o >> 8) & 0xF), o & 0xFF,
         (mo << 4) | (d >> 1), ((d & 1) << 7) | (y >> 6), (y & 0x3F) << 2,
         (h << 3) | (mi >> 3), ((mi & 7) << 5) | (s >> 1), (s & 1) << 7]
    return tsbk(0x35, bytes(b))


# ---------------------------------------------------------------------------- messages
def test_control_channel_messages():
    p = M.parse_tsbk
    assert p(M.tsbk_affiliation(17500, 7654321, result=2, announcement=17000)) == {
        "kind": "affiliation", "local": False, "result": 2, "announcement": 17000, "talkgroup": 17500,
        "target": 7654321}
    assert p(tsbk(0x2C, bytes([0x02, 0xA5]) + u(1234567, 3) + u(1234568, 3))) == {
        "kind": "registration", "result": 0, "sysid": 0x2A5, "unit": 1234567, "source": 1234568}
    assert p(tsbk(0x2F, b"\0" + u((0xBEE00 << 12) | 0x2A5, 4) + u(42, 3))) == {
        "kind": "deregistration", "wacn": 0xBEE00, "sysid": 0x2A5, "source": 42}
    assert p(tsbk(0x18, bytes([3, 7]) + u(100, 3) + u(200, 3))) == {
        "kind": "status", "target": 100, "source": 200, "unit_status": 3, "user_status": 7}
    assert p(tsbk(0x1C, u(0x1234, 2) + u(100, 3) + u(200, 3)))["message"] == 0x1234
    assert p(tsbk(0x1F, b"\0\0" + u(100, 3) + u(200, 3))) == {"kind": "call_alert", "target": 100, "source": 200}
    ext = p(tsbk(0x24, u(0x007F, 2) + u(0, 3) + u(100, 3)))
    assert ext == {"kind": "extended", "function": 0x7F, "argument": 0, "target": 100}
    assert M.named(M.EXTENDED_FUNCTIONS, ext["function"], 4) == "radio inhibit (0x007F)"
    assert p(tsbk(0x27, bytes([0x80, 0x31]) + u(55, 3) + u(100, 3))) == {
        "kind": "denied", "service": 0, "reason": 0x31, "info": 55, "target": 100}
    assert p(tsbk(0x21, bytes([0x04, 0x40]) + u(0, 3) + u(100, 3)))["info"] is None
    assert p(tsbk(0x20, bytes([0x80 | 0x2C, 0]) + u(200, 3) + u(100, 3))) == {
        "kind": "ack", "service": 0x2C, "target": 100, "source": 200}
    ph = p(tsbk(0x08, bytes([0x40]) + u(0x1005, 2) + u(600, 2) + u(5551234, 3)))
    assert ph["kind"] == "phone_grant" and ph["encrypted"] and ph["timer_s"] == 60.0 and ph["target"] == 5551234
    dg = p(tsbk(0x14, b"\0" + u(0x1010, 2) + u(0x1011, 2) + u(300, 3)))
    assert (dg["kind"], dg["channel"], dg["channel_rx"], dg["target"]) == ("data_grant", 0x1010, 0x1011, 300)
    assert p(tsbk(0x2B, bytes([1]) + u(17500, 2) + bytes([1, 10]) + u(300, 3))) == {
        "kind": "location", "result": 1, "talkgroup": 17500, "rfss": 1, "site": 10, "target": 300}
    assert p(time_tsbk()) == {"kind": "time", "date": (2026, 12, 17), "time": (14, 5, 31), "offset_min": -300}
    assert p(time_tsbk(date=(2026, 13, 17), hms=(25, 0, 0))) == {"kind": "time", "offset_min": -300}
    bad = p(time_tsbk(date=(2026, 13, 17), hms=(25, 0, 0), offset_min=-2000))   # nothing valid at all
    assert bad["kind"] == "other" and bad["opcode"] == 0x35
    assert p(tsbk(0x38, b"\0" + u(0x123456, 3) + u(0xABCDEF, 3) + bytes([4]))) == {
        "kind": "services", "available": 0x123456, "supported": 0xABCDEF, "priority": 4}
    st = p(tsbk(0x0B, callsign_bytes("WQAB123") + u(0x1005, 2), mfid=M.MFID_MOTOROLA))
    assert st == {"kind": "station", "callsign": "WQAB123", "channel": 0x1005}
    assert p(tsbk(0x0B, bytes([0xFF] * 6) + u(0x1005, 2), mfid=M.MFID_MOTOROLA))["kind"] == "vendor"
    other = p(tsbk(0x3E, bytes(range(8))))
    assert other["kind"] == "other" and other["raw"] == tsbk(0x3E, bytes(range(8))).hex()


def test_link_control_words_from_an_off_air_recording():
    """Link control captured from TACN's terminators (system 2A5, RFSS 1 site 10)."""
    lc = lambda h: M.parse_lc(bytes.fromhex(h))                    # noqa: E731
    assert lc("620032a50132147070") == {"kind": "adjacent", "sysid": 0x2A5, "rfss": 1, "site": 0x32,
                                        "channel": 0x1470}
    assert lc("630012a5010a000b70") == {"kind": "rfss", "sysid": 0x2A5, "rfss": 1, "site": 10, "channel": 0x000B}
    assert lc("422062445c2062445c") == {"kind": "grant_update", "updates": [{"channel": 0x2062, "talkgroup": 17500}]}
    assert lc("4f0000000000ffffff") == {"kind": "call_end"}
    other = lc("67005aaa0130537a30")
    assert other["kind"] == "other" and other["opcode"] == 0x27 and other["raw"] == "67005aaa0130537a30"


def test_more_link_control_formats():
    lc = M.parse_lc
    assert lc(bytes([0x54, 3, 7]) + u(100, 3) + u(200, 3)) == {
        "kind": "status", "unit_status": 3, "user_status": 7, "target": 100, "source": 200}
    assert lc(bytes([0x55]) + u(0x0042, 2) + u(100, 3) + u(200, 3))["message"] == 0x42
    assert lc(bytes([0x56, 0, 0]) + u(100, 3) + u(200, 3)) == {"kind": "call_alert", "target": 100, "source": 200}
    assert lc(bytes([0x57]) + u(0x007E, 2) + u(0, 3) + u(100, 3))["function"] == 0x7E
    ph = lc(bytes([0x06, 0x00, 0x00, 0]) + u(300, 2) + u(5551234, 3))
    assert ph == {"kind": "phone_user", "emergency": False, "encrypted": False, "duplex": False, "packet": False,
                  "priority": 0, "timer_s": 30.0, "target": 5551234}
    assert lc(bytes([0x61, 1, 10]) + u(0x1005, 2) + b"\x70" + u(0x1006, 2) + b"\x70")["channels"] == [0x1005, 0x1006]
    user = lc(bytes([0x00, 0x00, 0x24 | 0x10 | 0x40, 0]) + u(700, 2) + u(9, 3))
    assert user["priority"] == 4 and user["duplex"] and user["packet"] and user["encrypted"]
    assert M.options_text(user) == "duplex, packet"


# ---------------------------------------------------------------------------- error correction
@pytest.mark.parametrize("n,k", [(24, 12), (24, 16), (36, 20)])
def test_reed_solomon_corrects_up_to_its_limit(n, k):
    rng = random.Random(n * k)
    rs = F.ReedSolomon(n, k)
    t = (n - k) // 2
    for _ in range(60):
        data = [rng.randrange(64) for _ in range(k)]
        cw = rs.encode(data)
        e = rng.randrange(t + 1)
        bad = cw[:]
        for pos in rng.sample(range(n), e):
            bad[pos] ^= rng.randrange(1, 64)
        assert rs.decode(bad) == (data, e)
    assert rs.decode(cw, max_errors=0) == (data, 0)
    bad = cw[:]
    bad[0] ^= 1
    assert rs.decode(bad, max_errors=0) is None                    # more corrections than allowed
    other = F.ReedSolomon(n, k, fcr=0)                              # the other root convention is read too
    assert F.decode_rs(rs, other.encode(data), 0) == data


def _hex_words(value: int, nwords: int) -> list[int]:
    return [(value >> (6 * (nwords - 1 - i))) & 0x3F for i in range(nwords)]


def _voice_frames():
    lc = bytes([0x00, 0x00, 0x43, 0x00]) + u(17500, 2) + u(1234567, 3)       # encrypted, priority 3
    ldu1 = F.RS_LC.encode(_hex_words(int.from_bytes(lc, "big"), 12))
    ess = F.RS_ESS.encode(_hex_words((0x0123456789ABCDEF01 << 24) | (0x84 << 16) | 0x1234, 16))
    hdu = F.RS_HDU.encode(_hex_words((0xA5A5A5A5A5A5A5A5A5 << 48) | (0xAA << 32) | (0x00FF << 16) | 17500, 20))
    return (P.hdu_dibits(NAC, hdu) + P.ldu_dibits(NAC, P.DUID_LDU1, ldu1) + P.ldu_dibits(NAC, P.DUID_LDU2, ess)
            + P.ldu_dibits(NAC, P.DUID_LDU1, ldu1))


def test_voice_frame_metadata_through_the_receiver():
    got = []
    rx = P.FrameReceiver(lambda k, i: got.append((k, i)))
    x = modulate(np.array(_voice_frames() * 2), cqpsk=True, snr_db=16.0, offset_hz=150.0, timing=0.3, seed=3)
    dm = SymbolDemod(48_000, 4800)
    for i in range(0, len(x), 2400):
        rx.push(dm.push(x[i:i + 2400]))
    kinds = [k for k, _ in got]
    assert kinds.count("hdu") == 2 and kinds.count("ess") == 2 and kinds.count("ldu_lc") >= 3
    assert kinds.count("voice") >= 7                               # every LDU and HDU still says "voice"
    hdu = next(i for k, i in got if k == "hdu")
    assert (hdu["algid"], hdu["kid"], hdu["talkgroup"], hdu["mi"]) == (0xAA, 0x00FF, 17500, 0xA5A5A5A5A5A5A5A5A5)
    ess = next(i for k, i in got if k == "ess")
    assert (ess["algid"], ess["kid"], ess["mi"]) == (0x84, 0x1234, 0x0123456789ABCDEF01)
    user = M.parse_lc(next(i for k, i in got if k == "ldu_lc")["lc"])
    assert (user["talkgroup"], user["source"], user["priority"], user["encrypted"]) == (17500, 1234567, 3, True)


def test_damaged_or_unknown_voice_metadata_is_not_shown():
    rng = random.Random(5)
    junk = P.ldu_dibits(NAC, P.DUID_LDU2, [rng.randrange(64) for _ in range(24)])
    got = []
    rx = P.FrameReceiver(lambda k, i: got.append(k))
    rx.push(np.array([P.DIBIT_LEVEL[d] for d in junk * 3], np.float32))
    assert "voice" in got and "ess" not in got


# ---------------------------------------------------------------------------- the plugin
def _cc(*blocks, repeats=4):
    sysb = [M.tsbk_iden_up(1, 851_012_500.0, 12_500), M.tsbk_network(0xBEE00, 0x2A5, 11),
            M.tsbk_rfss(0x2A5, 1, 10, 11)]
    dib = []
    for i in range(repeats):
        dib += P.tsdu_dibits(NAC, sysb)
        for j in range(0, len(blocks), 3):
            dib += P.tsdu_dibits(NAC, list(blocks[j:j + 3]))
    return modulate(np.array(dib), cqpsk=True, snr_db=25.0, offset_hz=150.0, timing=0.3)


def _feed(p, x):
    for i in range(0, len(x), 2400):
        p.process(ChannelBlock("cc", "CC", 851.0e6, "FM", 48_000, x[i:i + 2400], time.time(), -40.0, True, i, True,
                               iq_center=851.0e6))



def user_lookup(entries: dict | None):
    """The program's own lookup over one P25 system configuration holding the talkgroups in `entries`
    ({("talkgroup", number): {"name", "lockout"...}}), as the user would have set them up."""
    from types import SimpleNamespace

    from sdrscanner.trunking import Talkgroup, TrunkLibrary, make_lookup
    groups = [Talkgroup(k[1], name=v.get("name", ""), lockout=bool(v.get("lockout")))
              for k, v in (entries or {}).items() if k[0] == "talkgroup"]
    data = SimpleNamespace(trunk_systems=TrunkLibrary.single("p25", groups))
    look = make_lookup(lambda: data)
    return lambda kind, key: look(kind, key, "p25")

class _Host(FakeHost):
    def __init__(self, *a, lookup=None, **k):
        super().__init__(P25Plugin, *a, **k)
        self.follows, self._look = [], user_lookup(lookup)

    def follow(self, frequency, *a, **k):
        self.follows.append(frequency)
        return f"p25-{len(self.follows)}"

    def end_follow(self, fid):
        pass

    def lookup(self, kind, key):
        return self._look(kind, key)


ACTIVITY = (M.tsbk_affiliation(17500, 7654321), tsbk(0x2C, bytes([0x02, 0xA5]) + u(7654321, 3) + u(7654321, 3)),
            tsbk(0x18, bytes([3, 7]) + u(100, 3) + u(200, 3)), tsbk(0x27, bytes([0x80, 0x31]) + u(55, 3) + u(100, 3)),
            tsbk(0x14, b"\0" + u(0x1010, 2) + u(0x1010, 2) + u(300, 3)), time_tsbk(),
            tsbk(0x3C, b"\0" + u(0x2A5, 2) + bytes([1, 11]) + u(0x1005, 2) + b"\x70"),
            M.tsbk_grant(0x1005, 700, 9, opts=0x20 | 0x05))


def test_basic_mode_shows_only_calls(tmp_path):
    host = _Host(data_dir=tmp_path, follow=False)
    p = P25Plugin(host)
    _feed(p, _cc(*ACTIVITY))
    rows = host.final()
    assert rows and all(r["talkgroup"] == 700 for r in rows) and not any("event" in r for r in rows)
    assert not list(tmp_path.glob("p25-events-*.csv"))
    setting = lambda k: host.setting(k)                              # noqa: E731
    assert P25Plugin.visible_columns(setting) == BASE_COLUMNS


def test_advanced_mode_rows_columns_and_event_log(tmp_path):
    host = _Host(data_dir=tmp_path, follow=False, advanced=True, alert_tgs="7654321",
                 lookup={("talkgroup", 17500): {"name": "THP D7"}})
    p = P25Plugin(host)
    _feed(p, _cc(*ACTIVITY))
    rows = host.final()
    by = {}
    for r in rows:
        by.setdefault(r.get("event"), []).append(r)
    aff = by["Affiliation"]
    assert len(aff) == 1 and aff[0]["source"] == 7654321 and aff[0]["talkgroup"] == 17500
    assert aff[0]["tg_name"] == "THP D7" and "joined talkgroup 17500: accepted" in aff[0]["details"]
    assert aff[0]["alert"]                                                   # a radio the user watches
    counted = [e for k, e in p._events.items() if k[1] == "affiliation"]
    assert len(counted) == 1 and counted[0]["count"] > 1                     # repeats: one row, counted
    assert by["Registration"][0]["details"].startswith("registered: accepted, system 2A5")
    assert by["Status"][0]["details"] == "unit status 3, user status 7" and by["Status"][0]["target"] == 100
    assert by["Denied"][0]["details"].startswith("group call (0x00) denied: talkgroup not authorised (0x31)")
    assert by["Data channel grant"][0]["target"] == 300 and by["Data channel grant"][0]["frequency"] == round(
        (851_012_500 + 12_500 * 16) / 1e6, 5)
    assert by["System time"][0]["details"].startswith("2026-12-17 14:05:31 UTC")
    assert "local time UTC-5:00" in by["System time"][0]["details"]
    assert len(by["System time"]) == 1 and len(by["Adjacent site"]) == 1      # broadcasts: one row each
    assert "RFSS 1 site 11" in by["Adjacent site"][0]["details"] and by["Adjacent site"][0]["channel"] == "1-5"
    assert "band plan 1: 851.01250 MHz" in by["Band plan"][0]["details"]
    call = by["Call"][-1]
    assert (call["talkgroup"], call["priority"], call["options"], call["channel"], call["system"], call["nac"]) == (
        700, 5, "duplex", "1-5", "BEE00.2A5", "2A0")
    setting = lambda k: host.setting(k)                              # noqa: E731
    assert P25Plugin.visible_columns(setting) == tuple(
        k for k, _ in P25Plugin.columns if k in set(BASE_COLUMNS) | set(DETAIL_COLUMNS) | set(EVENT_COLUMNS))
    p.stop()
    (log,) = tmp_path.glob("p25-events-*.csv")
    lines = list(csv.DictReader(log.open(encoding="utf-8")))
    assert {"Affiliation", "Registration", "Status", "Denied", "System time"} <= {r["event"] for r in lines}
    aff_lines = [r for r in lines if r["event"] == "Affiliation"]
    assert len(aff_lines) == 1 and aff_lines[0]["radio_id"] == "7654321" and aff_lines[0]["system"] == "BEE00.2A5"


def test_each_kind_of_data_can_be_turned_off(tmp_path):
    host = _Host(data_dir=tmp_path, follow=False, csv=False, advanced=True, show_affiliations=False,
                 show_system=False, show_details=False)
    p = P25Plugin(host)
    _feed(p, _cc(*ACTIVITY))
    events = {r.get("event") for r in host.final()}
    assert "Affiliation" not in events and "System time" not in events and "Adjacent site" not in events
    assert {"Registration", "Status", "Denied", "Call"} <= events
    setting = lambda k: host.setting(k)                              # noqa: E731
    shown = P25Plugin.visible_columns(setting)
    assert "event" in shown and "details" in shown and not set(DETAIL_COLUMNS) & set(shown)


def test_voice_channel_encryption_details_are_shown_not_acted_on(tmp_path):
    host = _Host(data_dir=tmp_path, csv=False, advanced=True)
    p = P25Plugin(host)
    _feed(p, _cc(M.tsbk_grant(0x1005, 700, 9)))
    assert host.follows
    site = next(iter(p._sites.values()))
    call = site.calls[(True, 700)]
    p._voice_frame("p25-1", "ess", {"nac": NAC, "mi": 1, "algid": 0x84, "kid": 0x1234})
    assert call.encryption == ""                                     # one frame isn't enough
    p._voice_frame("p25-1", "ess", {"nac": NAC, "mi": 2, "algid": 0x84, "kid": 0x1234})
    assert call.encryption == "AES-256 (0x84), key 0x1234"
    assert not call.encrypted and not p._follows["p25-1"].muted     # display only
    p._voice_frame("p25-1", "hdu", {"nac": NAC, "mi": 3, "mfid": 0, "algid": 0xAA, "kid": 5, "talkgroup": 999})
    assert call.encryption == "AES-256 (0x84), key 0x1234"          # another talkgroup's header
    lc = bytes([0x00, 0x00, 0x06, 0]) + u(700, 2) + u(4242, 3)
    p._voice_frame("p25-1", "ldu_lc", {"nac": NAC, "lc": lc})
    assert call.source == 4242 and call.priority == 6
    p._show(site, call, time.time(), force=True)
    row = host.final()[-1]
    assert row["encryption"] == "AES-256 (0x84), key 0x1234" and row["source"] == 4242
    host2 = _Host(data_dir=tmp_path, csv=False)                    # basic mode: not in the row
    p2 = P25Plugin(host2)
    _feed(p2, _cc(M.tsbk_grant(0x1005, 700, 9)))
    assert "encryption" not in host2.final()[-1]


def test_repeats_update_one_row_with_a_count(tmp_path):
    host = _Host(data_dir=tmp_path, follow=False, csv=False, advanced=True)
    p = P25Plugin(host)
    _feed(p, _cc(M.tsbk_grant(0x1005, 700, 9), repeats=1))
    site = next(iter(p._sites.values()))
    msg = M.parse_tsbk(M.tsbk_affiliation(17500, 42))
    t0 = time.time()
    p._advanced(site, msg, t0)
    p._advanced(site, msg, t0 + 0.2)              # within a second: counted, not shown again yet
    p._advanced(site, msg, t0 + 2.0)
    rows = [r for r in host.records if r.get("event") == "Affiliation"]
    assert len(rows) == 2 and len({r["_key"] for r in rows}) == 1 and rows[-1]["details"].endswith("(×3)")
    adj = M.parse_lc(bytes.fromhex("620032a50132147070"))
    for dt in (0.0, 5.0, 10.0):                   # a system broadcast: shown once, refreshed only after a minute
        p._advanced(site, adj, t0 + dt)
    p._advanced(site, adj, t0 + 70.0)
    adj_rows = [r for r in host.records if r.get("event") == "Adjacent site"]
    assert len(adj_rows) == 2 and "(×" not in adj_rows[-1]["details"]
