"""P25 trunking: demodulator, frame layer, messages, the plugin (grants, following, encryption, CSV), the
voice decoder bridge, the voice-follower receiver, and RadioReference imports."""

from __future__ import annotations

import csv
import sys
import textwrap
import time

import numpy as np
import pytest

import sdrscanner.engine as engine_mod
from sdrscanner.config import AppConfig, ChannelConfig, RadioConfig
from sdrscanner.engine import Engine
from sdrscanner.plugins.api import ChannelBlock
from p25 import P25Plugin
from p25 import messages as M
from p25 import phase1 as P
from p25 import voice as V
from p25.demod import SymbolDemod, fsk4_audio, modulate, slice_dibits
from sdrscanner.receivers import ReceiverPool
from sdrscanner.tools.sim_source import SimTransmitter, SimulatedSource
from sdrscanner.trunking import FollowRouter, SiteDB, Talkgroup, TalkgroupDB, TrunkLibrary, make_lookup
from sdrscanner.plugins.testing import FakeHost

NAC = 0x2A0
BASE_TDMA, SPACING = 851_006_250.0, 6_250.0          # iden 2: Phase 2, 2 slots per carrier
BASE_FDMA = 851_012_500.0                            # iden 1: Phase 1, 12.5 kHz


def _system_blocks():
    return [M.tsbk_iden_up(2, BASE_TDMA, SPACING, tdma_type=3), M.tsbk_iden_up(1, BASE_FDMA, 12_500),
            M.tsbk_network(0xBEE00, 0x2A5, 11)]


def _cc_signal(grants, repeats=8, snr=25.0, cqpsk=True, seed=0):
    dib = []
    for i in range(repeats):
        dib += P.tsdu_dibits(NAC, _system_blocks() if i % 2 == 0 else grants)
    return modulate(np.array(dib), cqpsk=cqpsk, snr_db=snr, offset_hz=150.0, seed=seed, timing=0.3)


def _feed_iq(plugin, x, cid="cc", name="CC", freq=851.0e6, block=2400):
    for i in range(0, len(x), block):
        plugin.process(ChannelBlock(cid, name, freq, "FM", 48_000, x[i:i + block], time.time(), -40.0, True, i,
                                    True, iq_center=freq))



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
        self.follows, self.ended = [], []
        self._look = user_lookup(lookup)

    def follow(self, frequency, mode="FM", bandwidth=12500.0, label="", record=False, audio_device="", hold=2.0,
               decoders=(), talkgroup=None, source=None, system=None):
        self.follows.append({"freq": frequency, "label": label, "tg": talkgroup, "decoders": list(decoders),
                             "system": system})
        return f"p25-{len(self.follows)}"

    def end_follow(self, fid):
        self.ended.append(fid)

    def lookup(self, kind, key):
        return self._look(kind, key)


# ---------------------------------------------------------------------------- demodulator
@pytest.mark.parametrize("cqpsk", [True, False])
def test_demod_recovers_symbols_with_offset_and_timing(cqpsk):
    rng = np.random.default_rng(4)
    d = rng.integers(0, 4, 6000)
    x = modulate(d, cqpsk=cqpsk, snr_db=20, offset_hz=-250, timing=0.41)
    dm = SymbolDemod(c4fm=not cqpsk)
    s = np.concatenate([dm.push(x[i:i + 1111]) for i in range(0, len(x), 1111)])
    got = slice_dibits(s)
    lag = max(range(-20, 20), key=lambda k: np.mean(got[300 + k:3000 + k] == d[300:3000]))
    assert np.mean(got[300 + lag:5000 + lag] == d[300:5000]) > 0.995


def test_phase2_rate_and_clean_fsk4_rebuild():
    d = np.random.default_rng(1).integers(0, 4, 3000)
    dm = SymbolDemod(48_000, 6000)
    got = slice_dibits(dm.push(modulate(d, baud=6000, snr_db=25)))
    lag = max(range(-20, 20), key=lambda k: np.mean(got[200 + k:1500 + k] == d[200:1500]))
    assert np.mean(got[200 + lag:2500 + lag] == d[200:2500]) > 0.99
    a = fsk4_audio(np.array([1, 0, 2, 3]), 8)
    assert len(a) == 32 and a[0] == pytest.approx(0.6) and a[-1] == pytest.approx(-0.6)


# ---------------------------------------------------------------------------- frame layer
def test_nid_bch_corrects_errors():
    w = P.nid_encode(NAC, P.DUID_TSDU)
    assert P.nid_decode(w)[:2] == (NAC, P.DUID_TSDU)
    rng = np.random.default_rng(2)
    for _ in range(5):
        bad = w
        for b in rng.choice(64, 9, replace=False):
            bad ^= 1 << int(b)
        assert P.nid_decode(bad)[:2] == (NAC, P.DUID_TSDU)


def test_trellis_corrects_errors_and_crc_checks():
    data = bytes(range(10))
    dib = P.encode_tsbk(data)
    assert len(dib) == 98
    bad = list(dib)
    for i in (3, 30, 60, 90):
        bad[i] ^= 2
    assert P.decode_tsbk(bad)[:10] == data
    junk = list(np.random.default_rng(3).integers(0, 4, 98))
    assert P.decode_tsbk(junk) is None


def test_status_symbols_and_tsdu_frame():
    blocks = [M.tsbk_grant(0x2062, 17500, 1234567), M.tsbk_rfss(0x2A5, 1, 10, 11)]
    dib = P.tsdu_dibits(NAC, blocks)
    got = []
    fr = P.FrameReceiver(lambda k, i: got.append((k, i)))
    fr.push(np.array([P.DIBIT_LEVEL[d] for d in dib * 2], np.float32))
    kinds = [M.parse_tsbk(i["tsbk"])["kind"] for k, i in got if k == "tsbk"]
    assert kinds == ["grant", "rfss", "grant", "rfss"]
    # Inverted signal (spectrum flipped): still found.
    got.clear()
    fr = P.FrameReceiver(lambda k, i: got.append((k, i)))
    fr.push(-np.array([P.DIBIT_LEVEL[d] for d in dib], np.float32))
    assert fr.inverted and sum(k == "tsbk" for k, _ in got) == 2


def test_golay24_and_link_control():
    lc = bytes([0x42, 0x20, 0x62, 0x44, 0x5C, 0x20, 0x63, 0x43, 0xFA])     # group voice channel update
    words = [M.golay24_encode(int.from_bytes(lc, "big") >> (60 - 12 * i) & 0xFFF) for i in range(6)]
    words[2] ^= 0b101                                                       # 2 bit errors
    back, errs = M.golay24_words_to_lc(words)
    assert back == lc and errs == 2
    msg = M.parse_lc(back)
    assert msg["kind"] == "grant_update"
    assert [(u["channel"], u["talkgroup"]) for u in msg["updates"]] == [(0x2062, 17500), (0x2063, 17402)]


def test_tsbk_messages_and_band_plans():
    t = M.IdenTable()
    t.update(M.parse_tsbk(M.tsbk_iden_up(2, BASE_TDMA, SPACING, tdma_type=3)))
    t.update(M.parse_tsbk(M.tsbk_iden_up(1, BASE_FDMA, 12_500)))
    assert t.lookup(0x2062) == (BASE_TDMA + 49 * SPACING, 0)      # Phase 2: carrier 49, slot 1
    assert t.lookup(0x2063) == (BASE_TDMA + 49 * SPACING, 1)
    assert t.lookup(0x1005) == (BASE_FDMA + 5 * 12_500, None)
    assert t.lookup(0x7001) is None
    g = M.parse_tsbk(M.tsbk_grant(0x2062, 17500, 1234567, M.OPTS_ENCRYPTED | M.OPTS_EMERGENCY))
    assert (g["talkgroup"], g["source"], g["encrypted"], g["emergency"]) == (17500, 1234567, True, True)
    n = M.parse_tsbk(M.tsbk_network(0xBEE00, 0x2A5, 11))
    assert (n["wacn"], n["sysid"], n["channel"]) == (0xBEE00, 0x2A5, 11)
    patch = M.parse_tsbk(M.build_tsbk(0x02, bytes([0, 0x20, 0x62, 0xFF, 0x01, 0, 0, 1]), mfid=0x90))
    assert patch["kind"] == "grant" and patch["patch"] and patch["talkgroup"] == 0xFF01


# ---------------------------------------------------------------------------- the plugin
def test_plugin_logs_grants_follows_and_writes_csv(tmp_path):
    host = _Host(data_dir=tmp_path, call_timeout=1.0,
                 lookup={("talkgroup", 17500): {"name": "THP D7", "lockout": False}})
    p = P25Plugin(host)
    _feed_iq(p, _cc_signal([M.tsbk_grant(0x2062, 17500, 1234567)]))
    assert host.follows and host.follows[0]["freq"] == BASE_TDMA + 49 * SPACING
    assert host.follows[0]["tg"] == 17500 and host.follows[0]["decoders"] == ["p25"]
    assert "THP D7" in host.follows[0]["label"]
    # What the control channel is, at the top of the plugin's tab (not in Messages); the voice line says
    # why the calls are silent.
    line = host.status_lines["cc"]
    assert line.startswith("CC (851.0000 MHz): P25 control channel (CQPSK), system 2A5 (WACN BEE00)")
    assert "NAC" in line and "System configuration: System" in line
    assert "Set the DSD-FME program in the Settings tab" in host.status_lines["voice"]
    assert not any("system 2A5" in m for m in host.messages)
    rows = [r for r in host.final() if r.get("talkgroup") == 17500]
    assert rows and rows[-1]["tg_name"] == "THP D7" and rows[-1]["slot"] == "TDMA 1"
    assert rows[-1]["source"] == 1234567 and rows[-1]["status"] == "following"
    for _ in range(2):              # (the first may still finish a grant frame left from the last feed)
        time.sleep(1.1)
        _feed_iq(p, _cc_signal([M.tsbk_rfss(0x2A5, 1, 10, 11)], repeats=2))     # no more grants: the call ends
    assert host.ended == ["p25-1"]
    assert host.final()[-1]["status"] == "ended" or any(r["status"] == "ended" for r in host.final())
    p.stop()
    files = list(tmp_path.glob("p25-calls-*.csv"))
    assert len(files) == 1
    rows = list(csv.DictReader(files[0].open(encoding="utf-8")))
    assert rows[0]["talkgroup"] == "17500" and rows[0]["talkgroup_name"] == "THP D7"
    assert rows[0]["system"] == "BEE00.2A5" and rows[0]["slot"] == "1" and rows[0]["encrypted"] == "no"


def test_encrypted_calls_are_ignored_or_muted(tmp_path):
    enc = [M.tsbk_grant(0x2062, 17402, 99, M.OPTS_ENCRYPTED)]
    host = _Host(data_dir=tmp_path, encrypted="ignore", csv=False)
    p = P25Plugin(host)
    _feed_iq(p, _cc_signal(enc))
    assert not host.follows
    assert any(r.get("status") == "encrypted (ignored)" and "ENCRYPTED" in r["flags"] for r in host.final())
    host = _Host(data_dir=tmp_path, encrypted="mute", csv=False)
    p = P25Plugin(host)
    _feed_iq(p, _cc_signal(enc))
    assert len(host.follows) == 1
    f = p._follows["p25-1"]
    assert f.muted and p.wants_audio_for("follow:p25-1")         # the channel is silenced...
    p._decoded("p25-1", np.ones((160, 2), np.float32) * 0.1)
    assert not host.audio                                          # ...and decoded audio is not played


def test_two_slots_share_one_follow_and_only_clear_slot_is_heard(tmp_path):
    host = _Host(data_dir=tmp_path, csv=False)
    p = P25Plugin(host)
    grants = [M.tsbk_grant(0x2062, 17500, 1), M.tsbk_grant(0x2063, 17402, 2, M.OPTS_ENCRYPTED)]
    _feed_iq(p, _cc_signal(grants))
    assert len(host.follows) == 1                                  # both slots are on one carrier
    f = p._follows["p25-1"]
    assert f.play_slots == {0} and f.mute_slots == {1} and not f.muted
    stereo = np.zeros((160, 2), np.float32)
    stereo[:, 0], stereo[:, 1] = 0.25, 0.5
    p._decoded("p25-1", stereo)
    cid, audio, rate = host.audio[-1]
    assert cid == "follow:p25-1" and rate == 8000 and np.allclose(audio, 0.25)


def test_locked_out_private_and_unknown_band_plan(tmp_path):
    host = _Host(data_dir=tmp_path, csv=False, lookup={("talkgroup", 300): {"name": "Noise", "lockout": True}})
    p = P25Plugin(host)
    grants = [M.tsbk_grant(0x2062, 300, 1), M.build_tsbk(0x04, bytes([0x10, 0x05, 0, 0, 7, 0, 0, 9])),
              M.tsbk_grant(0x7001, 500, 1)]
    _feed_iq(p, _cc_signal(grants))
    st = {r["talkgroup"]: r["status"] for r in host.final()}
    assert not host.follows
    assert st[300] == "locked out" and "private" in st[7] and "band plan" in st[500]


def test_plugin_self_test_passes():
    from sdrscanner.selftest import _runner
    from sdrscanner.plugins.manager import PluginManager, PluginStore
    pm = PluginManager(PluginStore(persist=False), builtins=[P25Plugin])
    pm.discover()
    try:
        assert "TG 17500" in P25Plugin.self_test(_runner(pm, pm.get("p25")))
    finally:
        pm.shutdown()


# ---------------------------------------------------------------------------- the voice decoder bridge
FAKE_DSD = textwrap.dedent("""
    import socket, sys, struct
    args = sys.argv[1:]
    tcp = args[args.index("-i") + 1].split(":")
    udp = args[args.index("-o") + 1].split(":")
    s = socket.create_connection((tcp[1], int(tcp[2])))
    u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    got = 0
    while got < 9600:
        d = s.recv(65536)
        if not d:
            break
        got += len(d)
    stereo = "-f2" in args
    n = 160 * (2 if stereo else 1)
    u.sendto(struct.pack("<%dh" % n, *([1000] * n)), (udp[1], int(udp[2])))
    x = args[args.index("-X") + 1] if "-X" in args else ""
    u.sendto(x.encode().ljust(32, b" "), (udp[1], int(udp[2])))
    s.close()
""")


def test_voice_decoder_bridge_talks_to_a_program(tmp_path, monkeypatch):
    script = tmp_path / "fake_dsd.py"
    script.write_text(FAKE_DSD)
    real = V.build_args

    def args(exe, extra, phase, tp, up, p2=None):
        return [sys.executable, str(script)] + real("x", extra, phase, tp, up, p2)[1:]
    monkeypatch.setattr(V, "build_args", args)
    got = []
    dec = V.VoiceDecoder("dsd", "", 2, (0xBEE00, 0x2A5, 0x2A0), got.append)
    try:
        end = time.time() + 15
        while time.time() < end and not dec.connected:
            time.sleep(0.05)
        for _ in range(10):
            dec.feed(np.zeros(480, np.float32))
        while time.time() < end and len(got) < 2:
            time.sleep(0.05)
    finally:
        dec.close()
    assert got and got[0].shape == (160, 2) and got[0][0, 0] == pytest.approx(1000 / 32768)
    assert V.build_args("dsd", "-N", 2, 1, 2, (0xBEE00, 0x2A5, 0x2A0))[-3:] == ["-X", "BEE002A52A0", "-N"]
    assert "-f1" in V.build_args("dsd", "", 1, 1, 2) and "-X" not in V.build_args("dsd", "", 1, 1, 2)


def test_voice_sockets_listen_on_localhost_only():
    dec = None
    try:
        dec = V.VoiceDecoder(sys.executable, "", 1, None, lambda a: None)
        assert dec._lsock.getsockname()[0] == "127.0.0.1" and dec._usock.getsockname()[0] == "127.0.0.1"
    finally:
        if dec is not None:
            dec.close()


# ---------------------------------------------------------------------------- voice-follower receiver
class _FakeEngine:
    def __init__(self, center, tune=False, fs=2.4e6):
        from collections import deque
        self.running, self.center, self.sample_rate, self.follow_tune = True, center, fs, tune
        self.started, self.ended, self.follow_ended = [], [], deque()

    def follow_start(self, fid, cfg, hold):
        self.started.append((fid, cfg))

    def follow_end(self, fid):
        self.ended.append(fid)


class _PM:
    def __init__(self):
        self.reqs, self.ended = [], []

    def take_follow_requests(self):
        out, self.reqs = self.reqs, []
        return out

    def follow_ended(self, fid):
        self.ended.append(fid)


def _req(fid, freq, tg):
    return ("start", {"id": fid, "plugin": "p25", "frequency": freq, "mode": "FM", "bandwidth": 12500.0,
                      "label": "c", "record": False, "audio_device": "", "hold": 1.0, "decoders": ["p25"],
                      "talkgroup": tg, "source": 1})


def test_router_sends_calls_to_the_voice_receiver_by_priority():
    cfg = AppConfig()
    cfg.trunk_systems = TrunkLibrary.single("p25", [Talkgroup(1, name="Fire", priority=1),
                                                    Talkgroup(2, name="Ops", priority=6)])
    main, voice = _FakeEngine(851e6), _FakeEngine(146e6, tune=True)
    pm = _PM()
    r = FollowRouter(pm, lambda: [main, voice], lambda: cfg, lambda t: None)
    pm.reqs = [_req("a", 851.3e6, 2)]                     # covered by the control channel's receiver
    r.tick()
    assert main.started and not voice.started
    pm.reqs = [_req("b", 769.4e6, 2)]                     # elsewhere: the voice receiver retunes
    r.tick()
    assert voice.started[-1][0] == "b"
    pm.reqs = [_req("c", 772.0e6, 2)]                     # busy with an equal call: refused
    r.tick()
    assert "c" in pm.ended
    pm.reqs = [_req("d", 772.0e6, 1)]                     # more important: takes over
    r.tick()
    assert voice.ended == ["b"] and voice.started[-1][0] == "d"


def test_engine_voice_receiver_retunes_to_its_call(monkeypatch):
    class _Audio:
        def __init__(self, *a):
            self.enabled = False

        def write(self, *a):
            pass

        def close_unused(self, keep):
            pass

        def close_all(self):
            pass
    monkeypatch.setattr(engine_mod, "AudioManager", _Audio)
    src = SimulatedSource([SimTransmitter(460.5e6, -40, bursts=[(0.0, 30.0)])], realtime=True, noise_db=-80)
    monkeypatch.setattr(engine_mod, "make_source", lambda r: src)
    eng = Engine(AppConfig(channels=[]))
    eng.follow_tune = True
    eng.start()
    try:
        while src.stream_time < 0.1:
            time.sleep(0.02)
        eng.follow_start("p25-1", ChannelConfig(name="TG", frequency=460.5e6, squelch_db=-60), hold=2.0)
        end = time.time() + 15
        while time.time() < end and abs(eng.center - 460.5e6) > 1.2e6:
            time.sleep(0.05)
        assert abs(eng.center - 460.5e6) <= 1.2e6
        while time.time() < end and not any(f["id"] == "p25-1" for f in eng.following()):
            time.sleep(0.05)
        time.sleep(0.5)
        assert any(f["id"] == "p25-1" for f in eng.following())        # received, not dropped as out of band
    finally:
        eng.stop()


def test_pool_gives_voice_receivers_no_channels():
    main = Engine(AppConfig(channels=[ChannelConfig(name="a", frequency=851e6),
                                      ChannelConfig(name="b", frequency=769e6)]))
    cfg = main.config
    cfg.receivers = [RadioConfig(role="voice", device_index=1)]
    pool = ReceiverPool(main, cfg)
    pool.sync()
    assert pool.extra[0].follow_tune and not pool.extra[0].config.receiver_filter
    assert RadioConfig.from_dict({"role": "voice"}).role == "voice"
    assert RadioConfig.from_dict({"role": "evil"}).role == "channels"


# ---------------------------------------------------------------------------- RadioReference
RR_TG = ("DEC\tHEX\tMode\tAlpha Tag\tDescription\tTag\n"
         "Statewide Law Enforcement\n"
         "17500\t445c\tD\tTHP D7 Disp\tHighway Patrol District 7\tLaw Dispatch\n"
         "17402\t43fa\tDE\tTBI Ops\tTBI Operations\tLaw Tac\n"
         "DEC\tHEX\tMode\tAlpha Tag\tDescription\tTag\n"
         "52261\tcc25\tTE\tEMA 7\tDistrict 7 EMA\tEmergency Ops\n")

RR_SITES = ("RFSS\tSite\tName\tCounty\tFreqs\n"
            "1 (1)\t010 (A)\tKnoxville Simulcast\tKnox\t851.0125c\t851.2625\t852.1125a\n"
            "\t\t\t\t853.0125\t854.5000\n"
            "1 (1)\t028 (1C)\tMorristown\tHamblen\t769.40625c\t770.15625\n")


def test_radioreference_talkgroups_paste():
    db = TalkgroupDB()
    n, problems = db.import_csv(RR_TG)
    assert n == 3 and not problems
    assert db.get(17500).name == "THP D7 Disp" and db.get(17500).category == "Statewide Law Enforcement"
    assert db.get(17402).encrypted and db.get(52261).encrypted and not db.get(17500).encrypted
    n, _ = db.import_csv("Decimal,Hex,Alpha Tag,Mode,Description,Tag,Category\n,4d2,X,D,y,z,Cat\n")
    assert n == 1 and db.get(1234).name == "X" and db.get(1234).category == "Cat"


def test_radioreference_sites_and_lookup():
    sd = SiteDB()
    n, problems = sd.import_text(RR_SITES, "TACN", 0x2A5)
    assert n == 2 and not problems
    k = sd.lookup(0x2A5, 1, 10)
    assert k.name == "Knoxville Simulcast" and k.control == [851_012_500, 852_112_500]
    assert len(k.freqs) == 5 and sd.lookup(0x2A5, 1, 99) is None
    assert sd.by_frequency(769_406_250).name == "Morristown"
    n, _ = sd.import_text(RR_SITES.replace("Morristown", "Morristown East"), "TACN", 0x2A5)
    assert [s.name for s in sd.sites].count("Morristown East") == 1 and len(sd.sites) == 2   # replaced
    cfg = AppConfig()
    cfg.trunk_systems = TrunkLibrary.single("p25", [Talkgroup(17500, name="THP", lockout=True)], sd.sites, "TACN")
    look = make_lookup(lambda: cfg)
    assert look("site", (0x2A5, 1, 10), "p25")["name"] == "Knoxville Simulcast"
    assert look("talkgroup", 17500, "p25") == {"name": "THP", "tag": "", "category": "", "priority": 5,
                                               "lockout": True, "encrypted": False}
    assert look("talkgroup", 17500, "nxdn") is None                 # another plugin's lists
    assert look("talkgroup", "x", "p25") is None and look("site", "bad", "p25") is None
    back = AppConfig.from_dict(cfg.to_dict())
    assert back.trunk_systems.find_site("p25", sysid=0x2A5, rfss=1, site=28).county == "Hamblen"
    assert SiteDB.from_list([{"site": "x"}, {"site": 3, "freqs": [1e20, 851e6]}]).sites[0].freqs == [851e6]


def test_call_granted_before_the_band_plan_is_followed_once_it_arrives(tmp_path):
    host = _Host(data_dir=tmp_path, csv=False)
    p = P25Plugin(host)
    dib = []
    for _ in range(3):
        dib += P.tsdu_dibits(NAC, [M.tsbk_grant(0x2062, 17500, 5)])
    for i in range(6):
        dib += P.tsdu_dibits(NAC, _system_blocks() if i % 2 == 0 else [M.tsbk_grant(0x2062, 17500, 5)])
    _feed_iq(p, modulate(np.array(dib), snr_db=25, offset_hz=100.0))
    assert len(host.follows) == 1 and host.follows[0]["freq"] == BASE_TDMA + 49 * SPACING
    assert host.final()[-1]["status"] == "following"


# ---------------------------------------------------------------------------- 0.9.1 fixes
def _p1_call(tmp_path, **settings):
    host = _Host(data_dir=tmp_path, csv=False, **settings)
    p = P25Plugin(host)
    _feed_iq(p, _cc_signal([M.tsbk_grant(0x1005, 700, 9)]))       # Phase 1 channel (iden 1)
    assert host.follows
    return host, p


def test_leftover_terminators_do_not_end_a_new_call(tmp_path):
    host, p = _p1_call(tmp_path)
    p._voice_frame("p25-1", "tdu", {"nac": NAC})                    # the previous call's hang
    p._voice_frame("p25-1", "lc", {"nac": NAC, "lc": bytes([0x4F]) + bytes(8)})    # call termination LC
    assert not host.ended and "p25-1" in p._follows
    p._voice_frame("p25-1", "voice", {"nac": NAC, "duid": P.DUID_LDU1})
    p._voice_frame("p25-1", "tdu", {"nac": NAC})                    # now it's this call's end
    assert host.ended == ["p25-1"]


def test_call_turning_encrypted_mid_call(tmp_path):
    host, p = _p1_call(tmp_path, encrypted="mute")
    site = next(iter(p._sites.values()))
    call = site.calls[(True, 700)]
    p._set_encrypted(site, call, True)
    assert call.status == "encrypted (muted)" and p._follows["p25-1"].muted
    host, p = _p1_call(tmp_path, encrypted="ignore")
    site = next(iter(p._sites.values()))
    call = site.calls[(True, 700)]
    p._set_encrypted(site, call, True)
    assert call.status == "encrypted (ignored)" and host.ended == ["p25-1"] and not p._follows


def test_phase2_decoder_waits_for_the_system_ids(tmp_path, monkeypatch):
    started = []

    class FakeDecoder:
        def __init__(self, exe, args, phase, p2, on_audio, msg):
            started.append(p2)
            self.alive, self.closing, self.key, self.on_audio = True, False, None, on_audio

        def feed(self, x):
            pass

        def close(self):
            self.alive = False
    import p25.plugin as PL
    monkeypatch.setattr(PL, "VoiceDecoder", FakeDecoder)
    exe = tmp_path / "dsd-fme"
    exe.write_text("")
    host = _Host(data_dir=tmp_path, csv=False, decoder=str(exe))
    p = P25Plugin(host)
    _feed_iq(p, _cc_signal([M.tsbk_grant(0x2062, 17500, 1)]))
    f = p._follows["p25-1"]
    site = p._sites[f.site_cid]
    wacn = site.wacn
    site.wacn = None
    assert p._decoder_for(f) is None and not started                  # no WACN yet: don't start blind
    site.wacn = wacn
    d1 = p._decoder_for(f)
    assert d1 is not None and started == [(0xBEE00, 0x2A5, NAC)]
    # The call ends: its decoder waits for the next call instead of being restarted.
    p._end_call(site, site.calls[(True, 17500)], time.time())
    assert p._idle and p._idle[0][2] is d1
    _feed_iq(p, _cc_signal([M.tsbk_grant(0x2064, 17402, 2)]))
    f2 = p._follows[sorted(p._follows)[-1]]
    assert p._decoder_for(f2) is d1 and len(started) == 1 and not p._idle


def test_call_is_followed_again_when_its_follow_ended_early(tmp_path):
    host, p = _p1_call(tmp_path)
    p.channel_removed("follow:p25-1")                               # e.g. a more important call took it
    site = next(iter(p._sites.values()))
    call = site.calls[(True, 700)]
    assert not call.fid and call.status == "following"
    call.unfollowed_at -= 3.0
    p._grant(site, {"group": True, "talkgroup": 700, "channel": 0x1005, "source": 9}, time.time())
    assert len(host.follows) == 2 and call.fid == "p25-2"


def test_plugin_audio_resampled_smoothly_across_packets():
    """Decoder voice comes in 20 ms packets at 8 kHz; resampling each on its own put a step at every
    packet boundary (a 50 Hz buzz)."""
    from sdrscanner.plugins.manager import PluginManager, PluginStore
    pm = PluginManager(PluginStore(persist=False))
    x = np.sin(2 * np.pi * 440 * np.arange(16_000) / 8000).astype(np.float32)
    for i in range(0, len(x), 160):
        pm._play("c", x[i:i + 160], 8000)
    y = np.concatenate(list(pm._audio["c"]))
    assert abs(len(y) - 96_000) <= 6
    assert np.max(np.abs(y - np.sin(2 * np.pi * 440 * np.arange(len(y)) / 48_000))) < 0.03


def test_plugin_audio_is_safe_between_threads():
    import threading
    from sdrscanner.plugins.manager import PluginManager, PluginStore
    pm = PluginManager(PluginStore(persist=False))
    errors, stop = [], threading.Event()

    def produce():
        try:
            while not stop.is_set():
                pm._play("c", np.zeros(160, np.float32), 8000)
        except Exception as e:                      # "deque mutated during iteration" before the lock
            errors.append(e)
    t = threading.Thread(target=produce)
    t.start()
    try:
        end = time.time() + 1.0
        while time.time() < end:
            pm.take_audio("c", 768)
    finally:
        stop.set()
        t.join()
    assert not errors


def test_csv_log_problem_names_the_file_and_header_written_once(tmp_path):
    blocker = tmp_path / "not-a-folder"
    blocker.write_text("x")
    host = _Host(data_dir=tmp_path, csv_folder=str(blocker), call_timeout=1.0)
    p = P25Plugin(host)
    _feed_iq(p, _cc_signal([M.tsbk_grant(0x2062, 17500, 1)]))
    p.stop()
    assert any("cannot write the CSV call log" in m and "not-a-folder" in m for m in host.messages)
    assert "not-a-folder" in host.status_lines["csv"]                 # and on the tab
    host = _Host(data_dir=tmp_path, csv_folder=f'"{tmp_path / "logs"}"')   # pasted with quotes
    for _ in range(2):
        p = P25Plugin(host)
        _feed_iq(p, _cc_signal([M.tsbk_grant(0x2062, 17500, 1)]))
        p.stop()
    lines = next((tmp_path / "logs").glob("p25-calls-*.csv")).read_text(encoding="utf-8").splitlines()
    assert lines[0].startswith("start,") and sum(ln.startswith("start,") for ln in lines) == 1 and len(lines) == 3
