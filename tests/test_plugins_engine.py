"""Plugins in the receiver: data decoded from simulated radio signals, and audio a plugin replaces."""

from __future__ import annotations

import time

import numpy as np
import pytest

import sdrscanner.engine as engine_mod
from sdrscanner.config import AppConfig, ChannelConfig
from sdrscanner.engine import Engine
from sdrscanner.plugins.manager import PluginManager, PluginStore
from sdrscanner.plugins.testing import import_bundled
from sdrscanner.tools.sim_source import SimTransmitter, SimulatedSource

# Signal makers of the plugins that come with the program (plugins/<name>).
C = import_bundled("dmr").codec
morse_audio = import_bundled("cw").morse_audio
encode, fsk = import_bundled("pocsag").encode, import_bundled("pocsag").fsk


class CaptureAudio:
    """AudioManager stand-in that keeps what would have been played."""

    instances: list = []

    def __init__(self, *a):
        self.enabled = True
        self.mixes: list[np.ndarray] = []
        CaptureAudio.instances.append(self)

    def write(self, key, mix):
        self.mixes.append(mix.copy())

    def close_unused(self, keep):
        pass

    def close_all(self):
        pass


def dmr_baseband(superframes=4):
    s1 = C.voice_call_bursts(cc=1, dst=91, src=3101234, group=True, superframes=superframes, seed=1)
    s2 = [C.idle_burst(1)] * 3 + C.voice_call_bursts(cc=1, dst=5678, src=1234, group=False,
                                                       superframes=superframes - 1, seed=2)
    return C.fsk4_deviation(C.repeater_symbols(s1, s2, cc=1), 48_000)


def run_engine(monkeypatch, txs, chans, seconds, realtime=False):
    CaptureAudio.instances = []
    monkeypatch.setattr(engine_mod, "AudioManager", CaptureAudio)
    src = SimulatedSource(txs, realtime=realtime, noise_db=-75)
    monkeypatch.setattr(engine_mod, "make_source", lambda cfg: src)
    pm = PluginManager(PluginStore(persist=False))
    pm.discover()
    eng = Engine(AppConfig(channels=chans))
    eng.plugins = pm
    eng.start()
    records: dict[str, list] = {lp.id: [] for lp in pm.plugins()}
    try:
        end = time.time() + 60
        while time.time() < end and src.stream_time < seconds:
            time.sleep(0.05)
            for pid in records:
                records[pid] += pm.take_records(pid)
    finally:
        eng.stop()
    time.sleep(0.3)
    for pid in records:
        records[pid] += pm.take_records(pid)
    pm.shutdown()
    return records, CaptureAudio.instances[-1] if CaptureAudio.instances else None


def test_pager_dmr_and_morse_id_decoded_from_the_air(monkeypatch):
    pocsag = fsk(encode([(1234567, "STRUCTURE FIRE 123 MAIN ST", "alpha"), (200001, "5551234", "numeric")]),
                 1200) * 4_500.0
    dmr = dmr_baseband()
    morse = morse_audio("WR4ABC", 20, 1000.0, amplitude=1.0) * 1_500.0      # a repeater's ID on FM
    txs = [SimTransmitter(152.0075e6, -45, bursts=[(0.5, 0.65 + len(pocsag) / 48_000)], deviation=1.0,
                          baseband=pocsag, baseband_start=0.55),
           SimTransmitter(152.5e6, -50, bursts=[(0.6, 0.67 + len(dmr) / 48_000)], deviation=1.0,
                          baseband=dmr, baseband_start=0.62),
           SimTransmitter(152.3e6, -50, bursts=[(0.4, 0.5 + len(morse) / 48_000)], deviation=1.0,
                          baseband=morse, baseband_start=0.45)]
    chans = [ChannelConfig(name="Pager", frequency=152.0075e6, squelch_db=-70, decoders=["pocsag"]),
             ChannelConfig(name="DMR", frequency=152.5e6, squelch_db=-70, decoders=["dmr"]),
             ChannelConfig(name="Rpt", frequency=152.3e6, squelch_db=-70, decoders=["cw"]),
             ChannelConfig(name="Plain", frequency=152.1e6, squelch_db=-70)]
    records, _ = run_engine(monkeypatch, txs, chans, 6.5)     # the ID ends at ~5.5 s
    assert [(r["channel"], r["capcode"], r["message"]) for r in records["pocsag"]] == [
        ("Pager", "1234567", "STRUCTURE FIRE 123 MAIN ST"), ("Pager", "0200001", "5551234")]
    calls = {r["_key"]: r for r in records["dmr"]}.values()
    assert {(r["channel"], r["slot"], r["to"], r["from"], r["status"]) for r in calls} == {
        ("DMR", "1", 91, 3101234, "ended"), ("DMR", "2", 5678, 1234, "ended")}
    lines = {r["_key"]: r for r in records["cw"]}.values()
    assert [(r["channel"], r["text"]) for r in lines] == [("Rpt", "WR4ABC")]


@pytest.mark.parametrize("decoders,silenced", [(["dmr"], True), ([], False)])
def test_dmr_buzz_is_silenced(monkeypatch, decoders, silenced):
    dmr = dmr_baseband(superframes=12)                       # ~4.6 s of repeater signal
    txs = [SimTransmitter(152.5e6, -45, bursts=[(0.3, 0.35 + len(dmr) / 48_000)], deviation=1.0,
                          baseband=dmr, baseband_start=0.32)]
    chans = [ChannelConfig(name="DMR", frequency=152.5e6, squelch_db=-70, decoders=decoders)]
    _, audio = run_engine(monkeypatch, txs, chans, 3.5, realtime=True)
    played = np.concatenate(audio.mixes)[:, 0]
    middle = played[int(1.5 * 48_000):int(3.0 * 48_000)]   # well inside the transmission
    rms = float(np.sqrt(np.mean(middle ** 2)))
    assert (rms < 0.01) if silenced else (rms > 0.05), rms


def test_second_receiver_does_not_drop_the_first_receivers_plugin_channels(monkeypatch):
    """With an extra dongle, each receiver reported only its own channels and the plugin manager
    took that as the whole list: the other receiver's channels were 'removed' at every block (a P25
    control channel lost its band plan, calls were ended and followed again all the time)."""
    from sdrscanner.plugins.api import INPUT_AUDIO, Plugin

    class Watch(Plugin):
        id = "watchch"
        name = "Watch"
        api_version = 3
        input = INPUT_AUDIO
        removed: list = []
        blocks: list = []

        def process(self, block):
            Watch.blocks.append(block.channel_id)

        def channel_removed(self, cid):
            Watch.removed.append(cid)

    monkeypatch.setattr(engine_mod, "AudioManager", CaptureAudio)
    srcs = [SimulatedSource([SimTransmitter(152.0e6, -40, bursts=[(0.0, 30.0)])], realtime=True, noise_db=-75),
            SimulatedSource([], realtime=True, noise_db=-75)]
    pm = PluginManager(PluginStore(persist=False), builtins=[Watch])
    pm.discover()
    ch = ChannelConfig(name="A", frequency=152.0e6, decoders=["watchch"], squelch_db=-60)
    main = Engine(AppConfig(channels=[ch]))
    extra = Engine(AppConfig(channels=[]), bus=main.bus, name="Receiver 2")
    for e, src in zip((main, extra), srcs):
        e.plugins = pm
        e.source_factory = lambda cfg, src=src: src
    main.start()
    extra.start()
    try:
        end = time.time() + 20
        while time.time() < end and (srcs[0].stream_time < 1.5 or srcs[1].stream_time < 1.5):
            time.sleep(0.05)
    finally:
        extra.stop()
        time.sleep(0.3)
        removed_while_running = list(Watch.removed)
        main.stop()
        pm.shutdown()
    assert Watch.blocks.count(ch.id) > 10
    assert removed_while_running == []                 # the idle receiver never dropped it
    assert Watch.removed == [ch.id]                    # ...only its own receiver did, when it stopped


def test_master_mute_and_volume_reach_extra_receivers_while_running(monkeypatch):
    """The toolbar mute (and the volume) only reached a second dongle's audio after a stop and
    restart: extra receivers worked from a copy of those settings taken when reception started."""
    from sdrscanner.config import RadioConfig
    from sdrscanner.receivers import ReceiverPool
    monkeypatch.setattr(engine_mod, "AudioManager", CaptureAudio)
    CaptureAudio.instances = []
    cfg = AppConfig(channels=[ChannelConfig(name="far", frequency=460.0e6, squelch_db=-60)])
    cfg.receivers = [RadioConfig(device_index=1, auto_center=True)]
    main = Engine(cfg)
    pool = ReceiverPool(main, cfg)
    pool.sync()
    extra = pool.extra[0]
    assert extra.mute_until is main.mute_until and extra.replay is main.replay
    src = SimulatedSource([SimTransmitter(460.0e6, -35, bursts=[(0.0, 30.0)])], realtime=True, noise_db=-75)
    extra.source_factory = lambda c: src
    extra.start()
    try:
        def level(after):
            end = time.time() + 15
            while time.time() < end and src.stream_time < after:
                time.sleep(0.05)
            audio = [a for a in CaptureAudio.instances if a.mixes]
            assert audio, "the extra receiver played nothing"
            return float(np.abs(np.concatenate(audio[-1].mixes[-5:])).max())
        loud = level(1.0)
        cfg.master_mute = True                         # the toolbar button, while receiving
        time.sleep(0.4)
        muted = level(src.stream_time + 0.6)
        cfg.master_mute, cfg.master_volume = False, 0.25
        time.sleep(0.4)
        quieter = level(src.stream_time + 0.6)
    finally:
        extra.stop()
    assert loud > 0.01 and muted == 0.0 and 0.1 * loud < quieter < 0.5 * loud


def test_adsb_preset_decodes_aircraft_in_the_receiver(monkeypatch):
    import_bundled("adsb")
    from adsb.modes import encode_ident, encode_position, modulate
    from sdrscanner.presets import PRESETS_BY_KEY
    from sdrscanner.sources import IQSource

    icao = 0xABC123
    burst = modulate([encode_ident(icao, "PRESET1"), encode_position(icao, 36.1, -86.7, 12000, False),
                      encode_position(icao, 36.1, -86.7, 12000, True)])
    gap = np.zeros(240_000, np.complex64)
    loop = np.concatenate((burst.astype(np.complex64), gap))

    class AdsbSource(IQSource):
        def __init__(self):
            super().__init__()
            self.pos = 0
            self.rng = np.random.default_rng(0)

        def open(self, center):
            self.center, self.sample_rate = center, 2.4e6

        def read(self, n):
            idx = (self.pos + np.arange(n)) % len(loop)
            self.pos += n
            time.sleep(n / 2.4e6 * 0.2)
            noise = (self.rng.standard_normal(n) + 1j * self.rng.standard_normal(n)) * 0.003
            return (loop[idx] + noise).astype(np.complex64)

        def close(self):
            pass

        def set_center(self, c):
            self.center = c

        def set_gain(self, agc, g):
            pass

        def set_ppm(self, p):
            pass

        def set_bias_tee(self, on):
            pass
    monkeypatch.setattr(engine_mod, "AudioManager", CaptureAudio)
    monkeypatch.setattr(engine_mod, "make_source", lambda cfg: AdsbSource())
    pm = PluginManager(PluginStore(persist=False))
    pm.discover()
    eng = Engine(AppConfig(channels=PRESETS_BY_KEY["adsb"].make_channels()))
    eng.plugins = pm
    eng.start()
    rows = []
    try:
        end = time.time() + 30
        while time.time() < end and not any(r.get("callsign") == "PRESET1" and r.get("position") for r in rows):
            time.sleep(0.2)
            rows += pm.take_records("adsb")
    finally:
        eng.stop()
        pm.shutdown()
    hit = [r for r in rows if r.get("callsign") == "PRESET1"]
    assert hit and str(hit[-1].get("position", "")).startswith("36.1")


def _extra_receiver_level(monkeypatch, cfg_changes, during=None):
    """Run only the extra receiver (channel 'far' at 460 MHz) and return its loudest output before and after
    `cfg_changes(cfg, main)` is applied; `during(main)` is called while measuring the second level."""
    from sdrscanner.config import RadioConfig
    from sdrscanner.receivers import ReceiverPool
    monkeypatch.setattr(engine_mod, "AudioManager", CaptureAudio)
    CaptureAudio.instances = []
    near = ChannelConfig(name="near", frequency=151.0e6, squelch_db=-60)
    far = ChannelConfig(name="far", frequency=460.0e6, squelch_db=-60)
    far2 = ChannelConfig(name="far2", frequency=460.1e6, squelch_db=-60)     # the extra takes the busier band
    cfg = AppConfig(channels=[near, far, far2])
    cfg.receivers = [RadioConfig(device_index=1, auto_center=True)]
    main = Engine(cfg)
    pool = ReceiverPool(main, cfg)
    pool.sync()
    extra = pool.extra[0]
    assert extra.config.receiver_filter == {far.id, far2.id} and cfg.receiver_filter == {near.id}
    src = SimulatedSource([SimTransmitter(460.0e6, -35, bursts=[(0.0, 30.0)])], realtime=True, noise_db=-75)
    extra.source_factory = lambda c: src
    extra.start()
    try:
        def level(after, active=False):
            end = time.time() + 15
            while time.time() < end and src.stream_time < after:
                if active and during is not None:
                    during(main)
                time.sleep(0.05)
            audio = [a for a in CaptureAudio.instances if a.mixes]
            return float(np.abs(np.concatenate(audio[-1].mixes[-5:])).max())
        before = level(1.0)
        cfg_changes(cfg, main)
        extra.channels_changed()
        time.sleep(0.4)
        after = level(src.stream_time + 0.8, active=True)
    finally:
        extra.stop()
    return before, after


def test_solo_on_one_dongle_silences_the_others(monkeypatch):
    """Solo on a channel of the main receiver only silenced that receiver's other channels: a second
    dongle's channels kept playing."""
    def solo_near(cfg, main):
        cfg.channels[0].solo = True
    before, after = _extra_receiver_level(monkeypatch, solo_near)
    assert before > 0.01 and after == 0.0


def test_priority_on_one_dongle_ducks_the_others(monkeypatch):
    """A priority channel on air on the main receiver turns down the channels of the extra receivers too."""
    import time as _t
    before, after = _extra_receiver_level(monkeypatch, lambda cfg, main: None,
                                          during=lambda main: main.shared_audio.note_priority("", True, _t.time()))
    duck = 10 ** (-15 / 20)
    assert before > 0.01 and 0.5 * duck * before < after < 2 * duck * before


def test_streams_carry_every_receivers_audio():
    """A stream used to carry only the main receiver's channels; an extra dongle's audio is mixed in now."""
    from sdrscanner.prefs import StreamConfig
    from sdrscanner.streaming import SIDE_MAX, AudioStreamer
    s = AudioStreamer(StreamConfig(kind="udp", enabled=True, host="127.0.0.1", port=9))
    s.stop()                                                 # only the mixing is tested
    s.push(np.full(100, 0.25, np.float32), source="Receiver 2")
    s.push(np.full(60, 0.5, np.float32), source="Receiver 2")
    s.push(np.full(120, 0.1, np.float32))                     # the main receiver sets the pace
    got = s.q.get_nowait()
    assert len(got) == 120 and np.allclose(got[:100], 0.35) and np.allclose(got[100:], 0.6)
    s.push(np.full(120, 0.1, np.float32))
    got = s.q.get_nowait()
    assert np.allclose(got[:40], 0.6) and np.allclose(got[40:], 0.1)          # what was left, then silence
    s.push(np.full(120, 0.9, np.float32), source="Receiver 2")
    s.push(np.full(120, 0.9, np.float32))
    assert s.q.get_nowait().max() == 1.0                      # clipped
    for _ in range(5):
        s.push(np.zeros(SIDE_MAX // 2, np.float32), source="Receiver 3")
    assert s._side_n["Receiver 3"] <= SIDE_MAX                  # an unread receiver doesn't pile up


def test_extra_receivers_share_streams_solo_and_audio_state():
    from sdrscanner.config import RadioConfig
    from sdrscanner.receivers import ReceiverPool
    from sdrscanner.streaming import StreamHub
    cfg = AppConfig(channels=[ChannelConfig(name="a", frequency=151e6)])
    cfg.receivers = [RadioConfig(device_index=1), RadioConfig(device_index=2, role="voice")]
    main = Engine(cfg)
    main.streams = StreamHub()
    pool = ReceiverPool(main, cfg)
    pool.sync()
    for n, e in enumerate(pool.extra):
        assert e.streams is main.streams and e.stream_source == f"Receiver {n + 2}"
        assert e.shared_audio is main.shared_audio and e.mute_until is main.mute_until
    assert main.stream_source is None
    assert [c.name for c in pool.extra[0].config.monitored_channels(all_receivers=True)] == ["a"]
