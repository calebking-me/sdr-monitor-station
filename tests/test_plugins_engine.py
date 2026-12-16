"""Plugins in the receiver: data decoded from simulated radio signals, and audio a plugin replaces."""

from __future__ import annotations

import time

import numpy as np
import pytest

import sdrscanner.engine as engine_mod
from sdrscanner.config import AppConfig, ChannelConfig
from sdrscanner.engine import Engine
from sdrscanner.plugins.builtin.dmr import codec as C
from sdrscanner.plugins.builtin.cw import morse_audio
from sdrscanner.plugins.builtin.pocsag import encode, fsk
from sdrscanner.plugins.manager import PluginManager, PluginStore
from sdrscanner.tools.sim_source import SimTransmitter, SimulatedSource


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
