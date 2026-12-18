"""NXDN: the demodulator, the frame layer (LICH, scrambling, coded channels, the flywheel), messages,
the channel plan, and the plugin on control channels, followed traffic channels and conventional
channels, with a synthetic NXDN transmitter built from the same definitions."""

from __future__ import annotations

import csv
import random
import time

import numpy as np
import pytest

from sdrscanner.plugins.api import ChannelBlock
from sdrscanner.plugins.testing import FakeHost
from nxdn import NXDNPlugin
from nxdn import frames as F
from nxdn import messages as M
from nxdn.demod import FSK4Demod, modulate, slice_dibits
from nxdn.plugin import BASE_COLUMNS, DETAIL_COLUMNS, EVENT_COLUMNS

RAN = 9
LOC = (0 << 22) | (123 << 12) | 45                   # global location: system 123, site 45


def cac_info(msg: bytes, ran: int = RAN) -> list[int]:
    return F.bits_of(3, 2) + F.bits_of(ran, 6) + F.bits_of(int.from_bytes(msg[:18].ljust(18, b"\0"), "big"), 144)


def facch_info(msg: bytes) -> list[int]:
    return F.bits_of(int.from_bytes(msg[:10].ljust(10, b"\0"), "big"), 80)


def sacch_superframe(msg: bytes, ran: int = RAN) -> list[list[int]]:
    """A 72-bit message as the four SACCH parts of a superframe (positions 3, 2, 1, 0)."""
    bits = F.bits_of(int.from_bytes(msg[:9].ljust(9, b"\0"), "big"), 72)
    return [F.bits_of(sr, 2) + F.bits_of(ran, 6) + bits[18 * i:18 * i + 18] for i, sr in enumerate((3, 2, 1, 0))]


def control_signal(*msgs: bytes, repeats: int = 3, baud: int = 2400, snr: float = 22.0, seed: int = 0):
    dib = []
    for _ in range(repeats):
        for m in (M.build_site(LOC, (7,)),) + msgs:
            dib += F.cac_frame(cac_info(m))
    return modulate(np.array(dib), baud=baud, snr_db=snr, offset_hz=150.0, timing=0.3, seed=seed)


def traffic_signal(vcall: bytes, frames: int = 8, release: bytes = b"", rf: int = F.RTCH, baud: int = 2400,
                   facch: bool = True, seed: int = 1):
    """A call on a traffic (or conventional) channel: a FACCH1 VCALL, voice frames with the VCALL in the
    SACCH superframe, then a release."""
    dib = []
    parts = sacch_superframe(vcall)
    if facch:
        dib += F.traffic_frame(parts[0], facch_info(vcall), rf=rf)
    for i in range(frames):
        dib += F.traffic_frame(parts[(i + (1 if facch else 0)) % 4], rf=rf, voice_fill=i & 1)
    if release:
        dib += F.traffic_frame(parts[0], facch_info(release), rf=rf)
        dib += F.traffic_frame(parts[1], facch_info(release), rf=rf)
    return modulate(np.array(dib), baud=baud, snr_db=22.0, offset_hz=-120.0, timing=0.6, seed=seed)


def feed(p, x, cid="cc", name="CC", freq=451.0e6, block=2400):
    for i in range(0, len(x), block):
        p.process(ChannelBlock(cid, name, freq, "FM", 48_000, x[i:i + block], time.time(), -40.0, True, i, True,
                               iq_center=freq))


class Host(FakeHost):
    """A host with the program's own lookup over one NXDN system configuration: a site whose control channel is
    the one fed (451 MHz) with channel plan `plan` (as pasted in the Channel plans tab), and talkgroup names."""

    def __init__(self, *a, plan: str = "", talkgroups: dict | None = None, **k):
        from types import SimpleNamespace

        from sdrscanner.trunking import Site, Talkgroup, TrunkLibrary, make_lookup, parse_channel_plan
        super().__init__(NXDNPlugin, *a, **k)
        self.follows, self.ended = [], []
        lib = TrunkLibrary()
        tl = lib.add_talkgroup_list("Test", "nxdn")
        for tg, name in (talkgroups or {}).items():
            tl.groups.by_tg[tg] = Talkgroup(tg, name=name)
        sl = lib.add_site_list("Test", "nxdn")
        if plan:
            chans, _ctl, bad = parse_channel_plan(plan)
            assert not bad
            sl.sites.sites.append(Site(45, None, "Test site", control=[451.0e6], freqs=[451.0e6], plan=chans))
        self.system = lib.add_system("Test", "nxdn", tl.id, sl.id)
        self._data = SimpleNamespace(trunk_systems=lib)
        self._look = make_lookup(lambda: self._data)

    def follow(self, frequency, mode="FM", bandwidth=12500.0, label="", record=False, audio_device="", hold=2.0,
               decoders=(), talkgroup=None, source=None, system=None):
        self.follows.append({"freq": frequency, "bw": bandwidth, "label": label, "tg": talkgroup,
                             "decoders": list(decoders), "system": system})
        return f"n-{len(self.follows)}"

    def end_follow(self, fid):
        self.ended.append(fid)

    def lookup(self, kind, key):
        return self._look(kind, key, "nxdn")


# ---------------------------------------------------------------------------- physical and frame layers
@pytest.mark.parametrize("baud", [2400, 4800])
def test_demod_recovers_symbols(baud):
    rng = np.random.default_rng(baud)
    d = rng.integers(0, 4, 3000)
    x = modulate(d, baud=baud, snr_db=16, offset_hz=-400, timing=0.45, seed=2, deviation_scale=0.85)
    dm = FSK4Demod(48_000, baud)
    got = slice_dibits(np.concatenate([dm.push(x[i:i + 1000]) for i in range(0, len(x), 1000)]))
    lag = max(range(-30, 30), key=lambda k: np.mean(got[400 + k:2000 + k] == d[400:2000]))
    assert np.mean(got[400 + lag:2600 + lag] == d[400:2600]) > 0.999
    assert abs(dm.offset_hz + 400) < 60


def test_lich_and_scrambling():
    for rf in range(4):
        for fct in range(4):
            dib = F.lich_dibits(rf, fct, 2, 1)
            soft = [F.DIBIT_LEVEL[d] for d in dib]
            assert F.lich_decode(soft) == {"rf": rf, "fct": fct, "option": 2, "direction": 1,
                                           "raw": F.lich_decode(soft)["raw"]}
    bad = [F.DIBIT_LEVEL[d] for d in F.lich_dibits(F.RCCH, 0)]
    bad[0] = -bad[0]                                         # one bit wrong: the parity catches it
    assert F.lich_decode(bad) is None
    pn = F.pn_sequence(511 + 20)
    assert pn[:20] == pn[511:531] and 200 < sum(pn[:511]) < 300   # a maximal-length 9-bit sequence
    d = [random.Random(1).randrange(4) for _ in range(F.PAYLOAD_SYMBOLS)]
    assert F.scramble_dibits(F.scramble_dibits(d)) == d


@pytest.mark.parametrize("name", ["sacch", "facch1", "cac"])
def test_coded_channels(name):
    rng = random.Random(len(name))
    info = [rng.randrange(2) for _ in range(F.INFO_BITS[name])]
    sent = F.encode_channel(name, info)
    assert len(sent) == {"sacch": 60, "facch1": 144, "cac": 300}[name]
    assert F.decode_channel(name, sent) == info
    bad = sent[:]
    for i in rng.sample(range(len(bad)), 2):
        bad[i] ^= 1
    assert F.decode_channel(name, bad) == info                  # corrected
    noise = [[rng.randrange(2) for _ in sent] for _ in range(200)]
    assert not any(F.decode_channel(name, n, F.MAX_ERRORS[name]) for n in noise)


def test_the_flywheel_ignores_lone_syncs_and_noise():
    got = []
    rx = F.FrameReceiver(lambda k, i: got.append(k))
    one = F.cac_frame(cac_info(M.build_site(LOC)))
    garbled = one[:F.FSW_SYMBOLS + F.LICH_SYMBOLS] + [d ^ 1 for d in one[F.FSW_SYMBOLS + F.LICH_SYMBOLS:]]
    rx.push(np.array([F.DIBIT_LEVEL[d] for d in garbled + [0] * 300], np.float32))
    assert got == []                                         # a sync alone, nothing decodes: not confirmed
    rx.push(np.array([F.DIBIT_LEVEL[d] for d in garbled], np.float32))
    assert got.count("lich") == 0                            # 300 symbols later: not a frame apart
    lone = []
    F.FrameReceiver(lambda k, i: lone.append(k)).push(np.array([F.DIBIT_LEVEL[d] for d in one + [0] * 300],
                                                                np.float32))
    assert lone == ["lich", "cac"]                           # but a good CAC (16-bit CRC) confirms its frame
    rx2 = F.FrameReceiver(lambda k, i: got.append(k))
    rx2.push(np.array([F.DIBIT_LEVEL[d] for d in one * 3], np.float32))
    assert got.count("lich") == 3 and got.count("cac") == 3
    got.clear()
    noise = np.random.default_rng(5).normal(0, 2.2, 200_000).astype(np.float32)
    rx3 = F.FrameReceiver(lambda k, i: got.append(k))
    rx3.push(noise)
    assert got == []
    got.clear()                                              # an inverted signal (spectrum flipped) decodes too
    rx4 = F.FrameReceiver(lambda k, i: got.append(k))
    rx4.push(-np.array([F.DIBIT_LEVEL[d] for d in one * 3], np.float32))
    assert got.count("cac") == 3 and rx4.inverted


# ---------------------------------------------------------------------------- messages and the plan
def test_messages():
    g = M.parse(M.build_grant(2001, 1000, 517, emergency=True, timer=5))
    assert g == {"kind": "grant", "data": False, "emergency": True, "visitor": False, "priority": 0, "call_type": 1,
                 "group": True, "duplex": False, "mode": 0, "source": 2001, "destination": 1000, "timer": 5,
                 "channel": 517}
    v = M.parse(M.build_vcall(2001, 3002, group=False, cipher=2, key=5))
    assert (v["kind"], v["group"], v["cipher"], v["key"], v["destination"]) == ("vcall", False, 2, 5, 3002)
    assert M.parse(M.build_release(2001, 1000))["kind"] == "release"
    site = M.parse(M.build_site(LOC, (7,)))
    assert (site["kind"], site["system"], site["site"], site["category"], site["channels"]) == ("site", 123, 45, 0, [7])
    adj = M.parse(M.build_adjacent((LOC + 1, 9), ((2 << 22) | (5 << 8) | 3, 11)))
    assert [(a["site"], a["channel"]) for a in adj["sites"]] == [(46, 9), (3, 11)]
    assert adj["sites"][1]["system"] == 5 and adj["sites"][1]["category"] == 2
    assert M.parse(M.build_group_registration(2001, 1000)) == {"kind": "group_registration", "result": 0,
                                                               "source": 2001, "group": 1000}
    other = M.parse(bytes([0x3E, 1, 2, 3]))
    assert other == {"kind": "other", "type": 0x3E, "raw": "3e010203"}
    assert M.parse(bytes([M.VCALL_ASSGN, 0])) is None


# ---------------------------------------------------------------------------- the plugin
def test_control_channel_calls_follow_and_csv(tmp_path):
    host = Host(data_dir=tmp_path, plan="5=451.5000", call_timeout=1.0, talkgroups={1000: "Fire Ops"})
    p = NXDNPlugin(host)
    feed(p, control_signal(M.build_grant(2001, 1000, 5), M.build_grant(2002, 1100, 6)))
    assert host.follows and host.follows[0]["freq"] == 451_500_000.0 and host.follows[0]["bw"] == 6_250.0
    assert host.follows[0]["tg"] == 1000 and "Fire Ops" in host.follows[0]["label"] and len(host.follows) == 1
    assert host.follows[0]["system"] == host.system.id         # the call's system configuration
    rows = {r["talkgroup"]: r for r in host.final()}
    assert rows[1000]["source"] == 2001 and rows[1000]["tg_name"] == "Fire Ops" and rows[1000]["site"] == "123-45"
    assert rows[1000]["status"] == "following" and rows[1000]["frequency"] == 451.5
    assert rows[1100]["status"] == "channel 6 (not in the channel plan)"
    # What the channel is and what is missing: at the top of the plugin's tab (not in Messages).
    line = host.status_lines["cc"]
    assert line.startswith("CC (451.0000 MHz): NXDN48 control channel, system 123 site 45")
    assert "RAN 9" in line and "Channel plan: Test site (1 channels, system Test)" in line
    assert "Not in the channel plan: channel 6 (calls there aren't followed)" in line
    assert not host.messages
    time.sleep(1.2)
    feed(p, control_signal(repeats=2))                       # no more grants: the calls end
    assert host.ended == ["n-1"]
    p.stop()
    (log,) = tmp_path.glob("nxdn-calls-*.csv")
    lines = list(csv.DictReader(log.open(encoding="utf-8")))
    by = {r["talkgroup"]: r for r in lines}
    assert by["1000"]["unit"] == "2001" and by["1000"]["talkgroup_name"] == "Fire Ops" and by["1000"]["ran"] == "9"
    assert by["1000"]["frequency_mhz"] == "451.50000" and by["1100"]["channel"] == "6"


def test_nxdn96_found_automatically():
    host = Host(follow=False, csv=False, plan="5=452.0")
    p = NXDNPlugin(host)
    feed(p, control_signal(M.build_grant(2001, 1000, 5), baud=4800))
    assert any(r["talkgroup"] == 1000 and r["frequency"] == 452.0 for r in host.final())
    assert next(iter(p._sites.values())).link.baud == 4800
    assert "NXDN96 control channel" in host.status_lines["cc"]


def _followed(tmp_path, **settings):
    host = Host(data_dir=tmp_path, csv=False, plan="5=451.5000", **settings)
    p = NXDNPlugin(host)
    feed(p, control_signal(M.build_grant(2001, 1000, 5)))
    assert host.follows
    return host, p


def test_followed_call_details_and_release(tmp_path):
    host, p = _followed(tmp_path)
    feed(p, traffic_signal(M.build_vcall(2003, 1000), release=M.build_release(2003, 1000)), cid="follow:n-1")
    rows = [r for r in host.final() if r["talkgroup"] == 1000]
    assert rows[-1]["source"] == 2003 and rows[-1]["status"] == "ended" and host.ended == ["n-1"]
    assert not p._follows


@pytest.mark.parametrize("mode", ["mute", "ignore"])
def test_encrypted_followed_calls(tmp_path, mode):
    host, p = _followed(tmp_path, encrypted=mode)
    feed(p, traffic_signal(M.build_vcall(2003, 1000, cipher=3, key=12)), cid="follow:n-1")
    row = [r for r in host.final() if r["talkgroup"] == 1000][-1]
    assert "ENCRYPTED" in row["flags"]
    if mode == "mute":
        assert row["status"] == "encrypted (muted)" and p._follows["n-1"].muted
        p._decoded("n-1", np.ones(160, np.float32) * 0.1)
        assert not host.audio
    else:
        assert row["status"] == "encrypted (ignored)" and host.ended == ["n-1"] and not p._follows


def test_conventional_channel(tmp_path):
    host = Host(data_dir=tmp_path, alert_tgs="77", talkgroups={77: "Yard"})
    p = NXDNPlugin(host)
    x = traffic_signal(M.build_vcall(4001, 77), frames=12, rf=F.RDCH, facch=False,
                       release=M.build_release(4001, 77))
    seen_voice = []
    for i in range(0, len(x), 2400):
        p.process(ChannelBlock("conv", "Conv", 452.1e6, "FM", 48_000, x[i:i + 2400], time.time(), -40.0, True, i,
                               True, iq_center=452.1e6))
        seen_voice.append(p.wants_audio_for("conv"))
    rows = [r for r in host.final() if r.get("talkgroup") == 77]
    assert rows and rows[-1]["source"] == 4001 and rows[-1]["tg_name"] == "Yard"
    assert rows[-1]["type"] == "group (conventional)" and rows[-1]["status"] == "ended" and rows[-1]["alert"]
    assert host.alerts and "talkgroup 77" in host.alerts[0]
    assert any(seen_voice)                              # its noise is replaced by the decoded voice meanwhile
    assert "NXDN48 conventional" in host.status_lines["conv"]
    p.channel_removed("conv")
    assert "conv" not in host.status_lines                   # the channel's line goes with it


def test_basic_and_advanced_columns_and_rows(tmp_path):
    host = Host(data_dir=tmp_path, follow=False, advanced=True, plan="5=451.5")
    p = NXDNPlugin(host)
    feed(p, control_signal(M.build_grant(2001, 1000, 5), M.build_adjacent((LOC + 1, 9)),
                           M.build_group_registration(2005, 1000), bytes([0x3E, 1, 2])))
    rows = host.final()
    by = {}
    for r in rows:
        by.setdefault(r.get("event"), []).append(r)
    assert by["Site"][0]["details"].startswith("system 123 site 45 (global)") and len(by["Site"]) == 1
    assert "channel 9" in by["Adjacent site"][0]["details"]
    assert by["Group registration"][0]["source"] == 2005 and by["Group registration"][0]["talkgroup"] == 1000
    assert "Not decoded" not in by                       # off unless asked for
    call = by["Call"][-1]
    assert (call["channel"], call["ran"], call["system"]) == (5, 9, 123)
    setting = lambda k: host.setting(k)                  # noqa: E731
    assert set(NXDNPlugin.visible_columns(setting)) == set(BASE_COLUMNS) | set(EVENT_COLUMNS) | set(DETAIL_COLUMNS)
    p.stop()
    assert list(tmp_path.glob("nxdn-events-*.csv"))
    basic = Host(follow=False, csv=False)
    assert NXDNPlugin.visible_columns(lambda k: basic.setting(k)) == BASE_COLUMNS
    q = NXDNPlugin(basic)
    feed(q, control_signal(M.build_adjacent((LOC + 1, 9))))
    assert not any("event" in r for r in basic.final())


def test_frames_that_never_decode_are_reported(monkeypatch):
    host = Host(follow=False, csv=False)
    p = NXDNPlugin(host)
    monkeypatch.setattr(F, "MAX_ERRORS", {"sacch": -1, "facch1": -1, "cac": -1})     # as if the coding differed
    feed(p, control_signal(repeats=70))
    assert any("none of their contents decoded" in m for m in host.messages)      # a problem: kept in Messages
    assert "none of their contents decoded" in host.status_lines["cc"]            # and shown on the tab


def test_each_control_channel_uses_its_own_sites_channel_plan():
    """Two sites of one system, pasted from RadioReference: a grant for channel 2 goes to the frequency the
    plan of the site being decoded gives it."""
    from sdrscanner.trunking import SiteDB
    host = Host(follow=True, csv=False)
    lib = host._data.trunk_systems
    sl = lib.site_list(host.system.sites)
    db = SiteDB()
    db.import_any("453.400c\t452.4375\t453.125", "TN HSD 7", numbered=True, name="Clarksville West", site=14)
    db.import_any("451.000c 451.7500", "TN HSD 7", numbered=True, name="Clarksville East", site=15)
    sl.sites.sites = db.sites
    for cc, want in ((453.4e6, 452_437_500.0), (451.0e6, 451_750_000.0)):
        p = NXDNPlugin(host)
        feed(p, control_signal(M.build_grant(2001, 1000, 2)), freq=cc)
        assert host.follows[-1]["freq"] == want and host.follows[-1]["system"] == host.system.id
        p.stop()
    # A control channel no site has: calls are listed, not followed, and the user is told where to add it.
    p = NXDNPlugin(host)
    feed(p, control_signal(M.build_grant(2001, 1100, 2)), freq=460.0e6)
    assert [r["status"] for r in host.final() if r.get("talkgroup") == 1100][-1] == \
        "channel 2 (not in the channel plan)"
    assert "No channel plan for this control channel" in host.status_lines["cc"]
    assert "Channel plans tab" in host.status_lines["cc"]


def test_status_lines_show_what_each_channel_is_and_voice_problems(tmp_path):
    host = Host(data_dir=tmp_path, csv=False, plan="5=451.5000")
    p = NXDNPlugin(host)
    p.process(ChannelBlock("cc", "CC", 451.0e6, "FM", 48_000, np.zeros(2400, np.complex64), time.time(), -40.0,
                           True, 0, True, iq_center=451.0e6))
    assert host.status_lines["cc"] == "CC (451.0000 MHz): looking for NXDN frames…"
    feed(p, control_signal(M.build_grant(2001, 1000, 5)))
    assert host.status_lines["cc"].startswith("CC (451.0000 MHz): NXDN48 control channel")
    # Followed without a DSD-FME program: the tab says the calls aren't heard and where to set it.
    assert "Set the DSD-FME program in the Settings tab" in host.status_lines["voice"]
    host.values["decoder"] = str(tmp_path / "missing-dsd-fme.exe")
    p.settings_changed()
    assert "voice" not in host.status_lines
    p._new_decoder((host.values["decoder"], [], 2400), lambda a: None)
    assert "DSD-FME program was not found" in host.status_lines["voice"]
    assert any("DSD-FME program was not found" in m for m in host.messages)
    p.stop()


# Two frames of an off-air NEXEDGE 4800 (NXDN48) control channel, as received (192 dibits each, 4 to a byte):
# service information and site information of system 25 site 3, RAN 3, control channel number 60. They pin
# down what synthetic signals can't: the scrambler (its feedback, and that it starts at the LICH), the CAC's
# puncturing, interleaving and CRC, and the message layout.
OFF_AIR = {
    "services": "cdf595d777f88a193aa88e028208fa088f69aaa31608221a2a082c68285a000a31fa20263e2aa5222285758a085775fd",
    "site": "cdf595d77fce8b852ea842850288f988abcaaa995708239bf80048a028522408a8ca22e22d2aef202280758a085775fd",
}


def _dibits(hexstr):
    return [(b >> s) & 3 for b in bytes.fromhex(hexstr) for s in (6, 4, 2, 0)]


def test_off_air_control_channel_frames_decode():
    for kind, hexstr in OFF_AIR.items():
        got = []
        rx = F.FrameReceiver(lambda k, i: got.append((k, i)))
        rx.push(np.array([F.DIBIT_LEVEL[d] for d in _dibits(hexstr)], np.float32))
        lich = next(i for k, i in got if k == "lich")
        assert (lich["rf"], lich["fct"], lich["direction"]) == (F.RCCH, F.FCT_CAC, 1)   # control channel, outbound
        (info,) = [i["bits"] for k, i in got if k == "cac"]
        assert F.value_of(info[2:8]) == 3                                              # RAN
        m = M.parse(F.bytes_of(info[8:152]))
        assert m["kind"] == kind and m["location"] == 0x400323 and (m["system"], m["site"]) == (25, 3)
        if kind == "services":
            assert m["service"] == 0xBFD0
        else:
            assert m["channels"] == [60]
    # Through the demodulator and the plugin: the tab's status line says what the channel is.
    host = Host(csv=False, follow=False)
    p = NXDNPlugin(host)
    dib = (_dibits(OFF_AIR["services"]) * 2 + _dibits(OFF_AIR["site"])) * 3
    feed(p, modulate(np.array(dib), baud=2400, snr_db=25.0, offset_hz=-130.0, timing=0.4))
    line = host.status_lines["cc"]
    assert line.startswith("CC (451.0000 MHz): NXDN48 control channel, system 25 site 3 (local), RAN 3")
    assert "This control channel is channel 60" in line


def test_a_channel_plan_whose_numbers_disagree_with_the_control_channel_is_flagged():
    host = Host(csv=False, follow=False, plan="1=451.0000c, 5=451.5000")      # numbered 1, 2... as pasted
    p = NXDNPlugin(host)
    feed(p, control_signal())                                # the site information: control channel 7
    line = host.status_lines["cc"]
    assert "This control channel is channel 7" in line
    assert "but it has 451.0000 MHz as channel 1: the plan's numbers probably aren't the system's" in line
