"""Sources and trunking: extra receivers, SpyServer / KiwiSDR clients, follow channels, talkgroups,
DMR Tier III grants."""

from __future__ import annotations

import socket
import struct
import threading
import time

import numpy as np
import pytest

import sdrscanner.engine as engine_mod
from sdrscanner.config import (
    SOURCE_KIWI, SOURCE_SPYSERVER, AppConfig, ChannelConfig, RadioConfig, load_profile, save_profile,
)
from sdrscanner.engine import Engine, chunk_size
from sdrscanner.plugins.builtin.dmr import DmrPlugin, discriminator
from sdrscanner.plugins.builtin.dmr import codec as C
from sdrscanner.plugins.builtin.dmr.plugin import parse_channel_plan
from sdrscanner.receivers import ReceiverPool, assign
from sdrscanner.sources_net import (
    KiwiSource, SpyServerSource, Upsampler, kiwi_iq, spy_hello, spy_setting, ws_client_frame,
)
from sdrscanner.tools.sim_source import SimTransmitter, SimulatedSource
from sdrscanner.trunking import FollowRouter, TalkgroupDB, Talkgroup, TrunkSettings
from tests.plugin_helpers import FakeHost, feed


class _Audio:
    def __init__(self, *a):
        self.enabled = False

    def write(self, *a):
        pass

    def close_unused(self, keep):
        pass

    def close_all(self):
        pass


# ---------------------------------------------------------------------------- multiple receivers (#11)
def test_assign_takes_the_densest_band():
    chans = [ChannelConfig(name=f"c{i}", frequency=f) for i, f in enumerate(
        (146.52e6, 146.55e6, 146.58e6, 460.1e6, 460.2e6, 460.3e6, 460.4e6, 851e6))]
    groups = assign(chans, [2.0e6])
    names = {c.name for c in chans if c.id in groups[0]}
    assert names == {"c3", "c4", "c5", "c6"}             # the 4 UHF channels, not the 3 VHF ones
    g2 = assign(chans, [2.0e6, 2.0e6, 2.0e6])
    assert [len(g) for g in g2] == [4, 3, 1]
    assert assign([], [2e6]) == [set()]


def test_pool_shares_channels_between_receivers(monkeypatch):
    monkeypatch.setattr(engine_mod, "AudioManager", _Audio)
    # One channel in each band: the extra receiver takes the first (VHF), the main one keeps UHF.
    sims = {1: SimulatedSource([SimTransmitter(146.52e6, -40, bursts=[(0.2, 0.8)])], realtime=True, noise_db=-80),
            0: SimulatedSource([SimTransmitter(460.1e6, -40, bursts=[(0.2, 0.8)])], realtime=True, noise_db=-80)}
    monkeypatch.setattr(engine_mod, "make_source", lambda r: sims[r.device_index])
    cfg = AppConfig(channels=[ChannelConfig(name="VHF", frequency=146.52e6, squelch_db=-60, hold_time=0),
                              ChannelConfig(name="UHF", frequency=460.1e6, squelch_db=-60, hold_time=0)])
    cfg.receivers = [RadioConfig(device_index=1)]
    main = Engine(cfg)
    pool = ReceiverPool(main, cfg)
    pool.sync()
    assert len(pool.extra) == 1 and pool.extra[0].bus is main.bus
    vhf = cfg.channels[0].id
    assert pool.assignment() == {vhf: 2}
    assert {c.name for c in cfg.monitored_channels()} == {"UHF"}
    sub = bus_sub = main.bus.subscribe(["activity"])
    main.start()
    pool.start()
    try:
        end = time.time() + 20
        while time.time() < end and (sims[0].stream_time < 1.6 or sims[1].stream_time < 1.6):
            time.sleep(0.05)
    finally:
        main.stop()
        pool.stop()
    got = {p["name"] for _, p in sub.drain()}
    assert got == {"VHF", "UHF"}, got
    bus_sub.close()
    # Removing the extra receiver gives every channel back to the main one.
    cfg.receivers = []
    pool.sync()
    assert not pool.extra and cfg.receiver_filter is None and len(cfg.monitored_channels()) == 2


def test_profile_keeps_receivers_talkgroups_and_trunking(tmp_path):
    cfg = AppConfig()
    cfg.receivers = [RadioConfig(source=SOURCE_SPYSERVER, tcp_host="10.0.0.5", tcp_port=5555)]
    cfg.talkgroups = TalkgroupDB([Talkgroup(9, name="Local", priority=2, record=True)])
    cfg.trunking = TrunkSettings(max_follows=2, record_unknown=True)
    save_profile(cfg, tmp_path / "p.json")
    back = load_profile(tmp_path / "p.json")
    assert back.receivers[0].source == SOURCE_SPYSERVER and back.receivers[0].tcp_host == "10.0.0.5"
    assert back.talkgroups.get(9).name == "Local" and back.talkgroups.get(9).record
    assert back.trunking.max_follows == 2 and back.trunking.record_unknown
    junk = AppConfig.from_dict({"talkgroups": [{"tg": "x"}, {"tg": -1}, {"tg": 5, "priority": 99, "name": "a\x00b"}],
                                "trunking": {"max_follows": 1000, "hold_s": "nan"},
                                "receivers": [{"source": "evil"}] * 10})
    assert list(junk.talkgroups.by_tg) == [5] and junk.talkgroups.get(5).priority == 10
    assert junk.trunking.max_follows == 16 and len(junk.receivers) == 3


# ---------------------------------------------------------------------------- follow channels (#18)
def test_engine_follow_channel_is_received_and_ends_when_quiet(monkeypatch):
    monkeypatch.setattr(engine_mod, "AudioManager", _Audio)
    src = SimulatedSource([SimTransmitter(152.0e6, -40, bursts=[(0.0, 10.0)]),
                           SimTransmitter(152.3e6, -40, bursts=[(0.3, 0.9)])], realtime=True, noise_db=-80)
    monkeypatch.setattr(engine_mod, "make_source", lambda r: src)
    cfg = AppConfig(channels=[ChannelConfig(name="Control", frequency=152.0e6, squelch_db=-60)])
    eng = Engine(cfg)
    sub = eng.bus.subscribe(["activity"])
    eng.start()
    try:
        while src.stream_time < 0.1:
            time.sleep(0.02)
        eng.follow_start("dmr-1", ChannelConfig(name="TG 9", frequency=152.3e6, squelch_db=-60, hang_time=0.2,
                                                hold_time=0), hold=0.5)
        end = time.time() + 20
        while time.time() < end and not eng.follow_ended:
            time.sleep(0.05)
    finally:
        eng.stop()
    assert eng.follow_ended and eng.follow_ended[0] == ("dmr-1", "quiet")
    acts = [p for _, p in sub.drain() if p["channel_id"] == "follow:dmr-1"]
    assert acts and acts[0]["name"] == "TG 9" and 0.4 < acts[0]["duration"] < 1.2


def test_follow_out_of_band_is_refused(monkeypatch):
    monkeypatch.setattr(engine_mod, "AudioManager", _Audio)
    src = SimulatedSource([], realtime=True, noise_db=-80)
    monkeypatch.setattr(engine_mod, "make_source", lambda r: src)
    eng = Engine(AppConfig(channels=[ChannelConfig(name="A", frequency=152.0e6)]))
    eng.start()
    try:
        while src.stream_time < 0.1:
            time.sleep(0.02)
        eng.follow_start("x-1", ChannelConfig(name="far", frequency=460e6), hold=1)
        end = time.time() + 10
        while time.time() < end and not eng.follow_ended:
            time.sleep(0.05)
    finally:
        eng.stop()
    assert eng.follow_ended[0] == ("x-1", "out_of_band")


class _FakeEngine:
    def __init__(self, center, fs=2.4e6):
        self.running, self.center, self.sample_rate = True, center, fs
        self.started, self.ended = [], []
        from collections import deque
        self.follow_ended = deque()

    def follow_start(self, fid, cfg, hold):
        self.started.append((fid, cfg))

    def follow_end(self, fid):
        self.ended.append(fid)


class _FakePM:
    def __init__(self):
        self.reqs, self.ended = [], []

    def take_follow_requests(self):
        out, self.reqs = self.reqs, []
        return out

    def follow_ended(self, fid):
        self.ended.append(fid)


def _req(fid, freq=452e6, tg=None, label="call"):
    return ("start", {"id": fid, "plugin": "dmr", "frequency": freq, "mode": "FM", "bandwidth": 12500.0,
                      "label": label, "record": False, "audio_device": "", "hold": 2.0, "decoders": ["dmr"],
                      "talkgroup": tg, "source": 1})


def test_router_applies_the_talkgroup_list():
    cfg = AppConfig()
    cfg.talkgroups = TalkgroupDB([Talkgroup(100, name="Fire", priority=1, record=True, audio_device="Left"),
                                  Talkgroup(200, name="Noise", lockout=True),
                                  Talkgroup(300, name="Ops", priority=8),
                                  Talkgroup(400, name="Rcv3 only", receiver=2)])
    cfg.trunking = TrunkSettings(max_follows=1, record_unknown=True)
    e1, e2 = _FakeEngine(452e6), _FakeEngine(470e6)
    pm, msgs = _FakePM(), []
    r = FollowRouter(pm, lambda: [e1, e2], lambda: cfg, msgs.append)
    pm.reqs = [_req("a", tg=200)]
    r.tick()
    assert not e1.started and pm.ended == ["a"]                      # locked out
    pm.reqs = [_req("b", tg=300)]
    r.tick()
    assert e1.started[-1][1].name == "Ops"
    pm.reqs = [_req("c", tg=100)]                                    # higher priority: Ops makes way
    r.tick()
    assert e1.ended == ["b"] and e1.started[-1][1].name == "Fire"
    fire = e1.started[-1][1]
    assert fire.record and fire.audio_device == "Left" and fire.decoders == ["dmr"]
    pm.reqs = [_req("d", tg=555)]                                    # unknown, lower priority than Fire: refused
    r.tick()
    assert "d" in pm.ended
    unk = cfg.talkgroups.get(555)
    assert unk.unknown and unk.count == 1                            # logged (#22)
    pm.reqs = [_req("e", tg=400, freq=470.1e6)]                       # restricted to receiver 2
    r.tick()
    assert e2.started and e2.started[-1][1].name == "Rcv3 only"
    pm.reqs = [_req("f", freq=900e6, tg=100)]
    r.tick()
    assert "f" in pm.ended and any("no receiver covers" in m for m in msgs)
    pm.reqs = [("end", "c")]
    r.tick()
    assert "c" in e1.ended
    e2.follow_ended.append(("e", "quiet"))
    r.tick()
    assert "e" in pm.ended and "e" not in r.active


def test_unknown_talkgroups_are_recorded_when_asked():
    cfg = AppConfig()
    cfg.trunking = TrunkSettings(record_unknown=True)
    e = _FakeEngine(452e6)
    pm = _FakePM()
    r = FollowRouter(pm, lambda: [e], lambda: cfg, lambda t: None)
    pm.reqs = [_req("u", tg=777)]
    r.tick()
    assert e.started[0][1].record and e.started[0][1].name == "TG 777"


def test_talkgroup_csv_import():
    db = TalkgroupDB()
    text = ("Decimal,Hex,Alpha Tag,Mode,Description,Tag,Category\n"
            "1001,3e9,FD Disp,D,Fire Dispatch,Fire Dispatch,County\n"
            "1002,3ea,PD 1,DE,Police 1,Law Dispatch,County\n"
            "abc,,bad,,,,\n")
    n, problems = db.import_csv(text)
    assert n == 2 and len(problems) == 1
    assert db.get(1001).name == "FD Disp" and db.get(1001).tag == "Fire Dispatch"
    n, _ = TalkgroupDB().import_csv("9,Local\n91,Worldwide\n")
    assert n == 2
    db2 = TalkgroupDB()
    db2.import_csv("tg,name,priority,record,lockout\n5,Five,2,yes,no\n6,Six,9,0,1\n")
    assert db2.get(5).priority == 2 and db2.get(5).record and db2.get(6).lockout


# ---------------------------------------------------------------------------- DMR Tier III grants (#19)
def test_csbk_roundtrip_and_parse():
    g = C.make_grant(lpcn=7, lsn=1, target=9, source=2345678, emergency=True)
    info = C.csbk_encode(g)
    raw = C.csbk_check(info)
    assert raw == g
    p = C.parse_csbk(raw)
    assert p["grant"] == "talkgroup voice" and p["lpcn"] == 7 and p["lsn"] == 1 and p["dst"] == 9
    assert p["src"] == 2345678 and p["emergency"] and p["group"]
    bad = list(info)
    bad[20] ^= 1
    assert C.csbk_check(bad) is None
    assert C.parse_csbk(bytes((0x3E, 0x10)) + bytes(8))["vendor"].startswith("Motorola")


def test_channel_plan_parsing():
    assert parse_channel_plan("1=451.0125, 2=451.5125; x=1, 3=99999, 4=") == {1: 451012500, 2: 451512500}


class _TrunkHost(FakeHost):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.follows = []

    def follow(self, frequency, mode="FM", bandwidth=12500.0, label="", record=False, audio_device="", hold=2.0,
               decoders=(), talkgroup=None, source=None):
        self.follows.append((frequency, label, talkgroup, source))
        return f"f{len(self.follows)}"


def test_dmr_plugin_follows_tier3_grants():
    host = _TrunkHost(DmrPlugin, follow=True, channel_plan="7=451.5125")
    p = DmrPlugin(host)
    grant = C.data_burst(1, C.DT_CSBK, C.csbk_encode(C.make_grant(7, 0, 9, 3100123)), "bs_data")
    other = C.data_burst(1, C.DT_CSBK, C.csbk_encode(C.make_grant(8, 1, 91, 5)), "bs_data")
    slot1 = [grant] * 6 + [other] * 3
    feed(p, discriminator(C.repeater_symbols(slot1, [C.idle_burst(1)] * 9, cc=1), lead=3000, noise=0.1),
         name="Control")
    p.stop()
    assert host.follows == [(451512500, "TG 9 ← 3100123", 9, 3100123)]       # once, though repeated
    rows = [r for r in host.records if str(r.get("type", "")).startswith("grant")]
    assert {r["to"] for r in rows} == {9, 91}
    assert any("not in the channel plan" in r["status"] for r in rows if r["to"] == 91)


def test_dmr_grants_not_followed_unless_enabled():
    host = _TrunkHost(DmrPlugin, channel_plan="7=451.5125")
    p = DmrPlugin(host)
    grant = C.data_burst(1, C.DT_CSBK, C.csbk_encode(C.make_grant(7, 0, 9, 1)), "bs_data")
    feed(p, discriminator(C.repeater_symbols([grant] * 4, [], cc=1), lead=3000))
    p.stop()
    assert not host.follows and any(str(r.get("type")).startswith("grant") for r in host.records)


# ---------------------------------------------------------------------------- SpyServer / KiwiSDR (#12)
def _serve_once(handler):
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    got = {}

    def run():
        conn, _ = srv.accept()
        try:
            handler(conn, got)
        except OSError:
            pass
        finally:
            conn.close()
            srv.close()
    threading.Thread(target=run, daemon=True).start()
    return srv.getsockname()[1], got


def _spy_msg(mtype, body, seq=0):
    return struct.pack("<IIIII", 0x020006A4, mtype, 1, seq, len(body)) + body


def test_spyserver_client_against_a_fake_server():
    tone = (np.exp(2j * np.pi * 0.05 * np.arange(20000)) * 0.5).astype(np.complex64)
    iq16 = np.empty(2 * len(tone), "<i2")
    iq16[0::2] = (tone.real * 32767).astype("<i2")
    iq16[1::2] = (tone.imag * 32767).astype("<i2")

    def handler(conn, got):
        conn.settimeout(5)
        buf = b""
        conn.sendall(_spy_msg(0, struct.pack("<12I", 1, 1234, 6_000_000, 5_000_000, 8, 1, 21, 24_000_000,
                                             1_800_000_000, 12, 0, 0)))
        conn.sendall(_spy_msg(1, struct.pack("<9I", 1, 10, 100_000_000, 100_000_000, 0, 0, 0, 0, 0)))
        end = time.time() + 3
        while time.time() < end and b"\x01\x00\x00\x00\x01\x00\x00\x00" not in buf[-16:]:
            try:
                buf += conn.recv(4096)
            except socket.timeout:
                break
        got["commands"] = buf
        data = iq16.tobytes()
        for i in range(0, len(data), 8000):
            conn.sendall(_spy_msg(101, data[i:i + 8000], i))
        time.sleep(0.5)

    port, got = _serve_once(handler)
    src = SpyServerSource(RadioConfig(source=SOURCE_SPYSERVER, tcp_host="127.0.0.1", tcp_port=port,
                                      sample_rate=1_024_000))
    src.open(145.5e6)
    x = src.read(15000)
    src.close()
    assert src.sample_rate == 1_500_000.0                  # 6 MS/s / 2^2: the narrowest at least 1.024 MS/s
    assert src.info["type"] == 1 and src.describe().endswith("(Airspy One)")
    assert np.allclose(x, tone[:15000], atol=1e-3)
    cmds = got["commands"]
    assert cmds.startswith(spy_hello())
    assert spy_setting(101, 145_500_000) in cmds and spy_setting(102, 2) in cmds and spy_setting(100, 2) in cmds


def test_spyserver_rejects_a_non_spyserver():
    port, _ = _serve_once(lambda conn, got: conn.sendall(b"HTTP/1.1 400 Bad Request\r\n\r\n" + b"x" * 40))
    src = SpyServerSource(RadioConfig(source=SOURCE_SPYSERVER, tcp_host="127.0.0.1", tcp_port=port))
    from sdrscanner.sources import SourceError
    with pytest.raises(SourceError):
        src.open(100e6)


def _ws_server_frame(data: bytes, opcode=2) -> bytes:
    n = len(data)
    head = bytes([0x80 | opcode]) + (bytes([n]) if n < 126 else bytes([126]) + struct.pack("!H", n))
    return head + data


def test_kiwi_client_against_a_fake_server():
    tone = (np.exp(2j * np.pi * 0.01 * np.arange(6000)) * 0.5).astype(np.complex64)
    be = np.empty(2 * len(tone), ">i2")
    be[0::2] = (tone.real * 32767).astype(">i2")
    be[1::2] = (tone.imag * 32767).astype(">i2")

    def handler(conn, got):
        conn.settimeout(5)
        head = b""
        while b"\r\n\r\n" not in head:
            head += conn.recv(1)
        got["request"] = head
        conn.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\n")
        conn.sendall(_ws_server_frame(b"MSG audio_rate=12000 sample_rate=12000.000", 1))
        time.sleep(0.2)
        got["cmds"] = conn.recv(65536)
        data = be.tobytes()
        for i in range(0, len(data), 2048):
            conn.sendall(_ws_server_frame(b"SND" + b"\x08" + struct.pack("<I", i) + b"\x00\x00" + b"\x00" * 10
                                          + data[i:i + 2048]))
        time.sleep(0.5)

    port, got = _serve_once(handler)
    src = KiwiSource(RadioConfig(source=SOURCE_KIWI, tcp_host="127.0.0.1", tcp_port=port))
    src.open(7.074e6)
    x = src.read(8 * 4000)
    src.close()
    assert src.sample_rate == 96_000.0
    assert b"/SND HTTP/1.1" in got["request"]
    # Upsampled 8x: decimating back gives the tone (after the interpolation filter's delay).
    back = x[::8]
    d = 8
    assert np.allclose(back[d:3000], tone[: 3000 - d], atol=0.05)


def test_kiwi_frame_helpers():
    assert kiwi_iq(b"XYZ") is None
    payload = b"SND\x00" + bytes(6) + bytes(10) + struct.pack(">hh", 16384, -16384)
    assert np.allclose(kiwi_iq(payload), [0.5 - 0.5j])
    f = ws_client_frame("SET keepalive")
    assert f[0] == 0x81 and f[1] & 0x80                    # masked, as clients must
    up = Upsampler(8)
    y = np.concatenate([up.process(np.ones(100, np.complex64)) for _ in range(3)])
    assert abs(y[-1] - 1) < 0.01                            # continuous across blocks


def test_chunk_size_scales_for_slow_sources():
    assert chunk_size(2.4e6) == engine_mod.CHUNK_SAMPLES
    assert chunk_size(96_000) == 5120
    assert chunk_size(12_000) == 4096
