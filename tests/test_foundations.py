"""Shared foundations: the event bus, plugin API 3 (IQ input, events, positions, follow
requests, permissions) and the per-channel processing chain inside the receiver."""

from __future__ import annotations

import time

import numpy as np
import pytest

import sdrscanner.engine as engine_mod
from sdrscanner.config import AppConfig, ChannelConfig
from sdrscanner.engine import Engine
from sdrscanner.events import EventBus
from sdrscanner.plugins.api import INPUT_IQ, Plugin, valid_plugin_class
from sdrscanner.plugins.manager import PluginManager, PluginStore
from sdrscanner.tools.sim_source import SimTransmitter, SimulatedSource


class _Audio:
    def __init__(self, *a):
        self.enabled = False

    def write(self, *a):
        pass

    def close_unused(self, keep):
        pass

    def close_all(self):
        pass


# ---------------------------------------------------------------------------- event bus

def test_bus_delivers_by_topic_and_never_blocks():
    bus = EventBus()
    a = bus.subscribe(["activity"])
    b = bus.subscribe(None, maxlen=3)
    for i in range(5):
        bus.publish("activity", {"n": i})
    bus.publish("alert", {"text": "x"})
    assert [p["n"] for _, p in a.drain()] == [0, 1, 2, 3, 4]
    got = b.drain()
    assert len(got) == 3 and b.dropped == 3 and got[-1][0] == "alert"   # oldest dropped, never blocked
    assert all("time" in p for _, p in got)
    a.close()
    assert bus.subscribers == 1


def test_subscription_get_waits_and_times_out():
    bus = EventBus()
    s = bus.subscribe()
    t0 = time.monotonic()
    assert s.get(timeout=0.1) is None and time.monotonic() - t0 >= 0.09
    bus.publish("message", {"text": "hi"})
    assert s.get(timeout=1)[1]["text"] == "hi"


# ---------------------------------------------------------------------------- API 3 validation

def _plugin(**attrs):
    return type("P", (Plugin,), {"id": "p_test", "name": "P", "api_version": 3, **attrs})


def test_api3_validation():
    assert valid_plugin_class(_plugin(input=INPUT_IQ, iq_rate=250_000)) is None
    assert "api_version 3" in valid_plugin_class(_plugin(input=INPUT_IQ, api_version=2))
    assert "iq_rate" in valid_plugin_class(_plugin(input=INPUT_IQ, iq_rate=-1))
    assert "event topic" in valid_plugin_class(_plugin(events=("activity", "bogus")))
    assert "permission" in valid_plugin_class(_plugin(permissions=("root",)))
    assert valid_plugin_class(_plugin(events=("alert",), permissions=("network",))) is None
    assert "api_version" in valid_plugin_class(_plugin(api_version="3"))      # reported, not a crash


def test_api4_folder_settings_and_buttons():
    """API 4 (0.9.5): a "folder" setting and a button beside a setting that runs the plugin's own code."""
    from sdrscanner.plugins.api import API_VERSION, Setting

    def pick(parent, value):
        return value
    folder = Setting("model", "Model", "folder", "", button=("Download…", pick))
    assert API_VERSION >= 4
    assert valid_plugin_class(_plugin(api_version=4, settings=(folder,))) is None
    assert "api_version 4" in valid_plugin_class(_plugin(settings=(folder,)))          # API 3 plugin
    assert "api_version 4" in valid_plugin_class(_plugin(settings=(Setting("x", "X", button=("Go", pick)),)))
    for bad in (("Go",), ("", pick), ("Go", "not callable"), ["Go", pick]):
        msg = valid_plugin_class(_plugin(api_version=4, settings=(Setting("x", "X", button=bad),)))
        assert msg and "button" in msg, bad
    assert "invalid setting" in valid_plugin_class(_plugin(api_version=4, settings=(Setting("x", "X", "file"),)))
    assert folder.clean('  "C:\\Models\\vosk-model-small-en-us-0.15"  ') == "C:\\Models\\vosk-model-small-en-us-0.15"
    assert Setting("t", "T").clean('  "kept as typed"  ') == '  "kept as typed"  '        # text: unchanged


# ---------------------------------------------------------------------------- plugins through the engine

class IqProbe(Plugin):
    id = "iq_probe"
    name = "IQ probe"
    api_version = 3
    input = INPUT_IQ
    iq_rate = 48_000
    columns = (("n", "N"),)
    seen: list = []

    def process(self, block):
        IqProbe.seen.append((block.rate, block.iq_center, block.start, block.samples))


class EventProbe(Plugin):
    id = "event_probe"
    name = "Event probe"
    api_version = 3
    events = ("activity", "open")
    got: list = []

    def on_event(self, topic, payload):
        EventProbe.got.append((topic, payload))
        self.host.position({"id": "tx1", "lat": 51.5, "lon": -0.1, "label": "test"})


def test_iq_plugin_and_events_through_the_engine(monkeypatch):
    IqProbe.seen, EventProbe.got = [], []
    monkeypatch.setattr(engine_mod, "AudioManager", _Audio)
    # A transmitter 1 kHz above the channel frequency: the IQ plugin should see a 1 kHz tone.
    src = SimulatedSource([SimTransmitter(152.5e6 + 1000, -40, bursts=[(0.3, 1.2)], deviation=0.0)],
                          realtime=True, noise_db=-75)
    monkeypatch.setattr(engine_mod, "make_source", lambda cfg: src)
    pm = PluginManager(PluginStore(persist=False), builtins=[IqProbe, EventProbe])
    pm.discover()
    pm.set_enabled("event_probe", True)
    eng = Engine(AppConfig(channels=[ChannelConfig(name="Probe", frequency=152.5e6, squelch_db=-70,
                                                   decoders=["iq_probe"], hold_time=0.0)]))
    eng.plugins = pm
    pm.attach_bus(eng.bus)
    eng.start()
    try:
        end = time.time() + 30
        while time.time() < end and src.stream_time < 2.2:
            time.sleep(0.05)
    finally:
        eng.stop()
    pm.wait_idle("iq_probe")
    pm.wait_idle("event_probe")
    time.sleep(0.3)
    pm.shutdown()
    rates = {r for r, *_ in IqProbe.seen}
    assert rates == {48_000}
    assert all(abs(c - 152.5e6) < 1 for _, c, _, _ in IqProbe.seen)
    starts = [s for _, _, s, _ in IqProbe.seen]
    lens = [len(x) for *_, x in IqProbe.seen]
    # Continuous, except where samples were really lost (the simulator outruns the DSP), which is
    # flagged the usual way: the next block starts at least a second's worth of samples later.
    assert all(b == a + n or b >= a + n + 48_000 for a, b, n in zip(starts, starts[1:], lens))
    y = np.concatenate([x for *_, x in IqProbe.seen])[int(0.5 * 48_000):int(1.1 * 48_000)]
    f = np.fft.fftfreq(len(y), 1 / 48_000)
    assert abs(f[np.argmax(np.abs(np.fft.fft(y)))] - 1000) < 5
    topics = [t for t, _ in EventProbe.got]
    assert "open" in topics and "activity" in topics
    act = next(p for t, p in EventProbe.got if t == "activity")
    # 0.9 s burst + the 0.5 s squelch hang, closed by the signal (the run lasts past it).
    assert act["name"] == "Probe" and 0.8 < act["duration"] < 1.6
    pos = pm.positions_snapshot()
    assert pos and pos[0]["lat"] == 51.5 and pos[0]["plugin"] == "event_probe"


def test_follow_requests_are_validated_and_bounded():
    pm = PluginManager(PluginStore(persist=False), builtins=[EventProbe])
    pm.discover()
    pm.set_enabled("event_probe", True)
    host = pm.get("event_probe").host
    fid = host.follow(453.1e6, "FM", 12_500, "TG 1234", record=True)
    assert fid and host.follow(1e12) == "" and host.follow(453e6, "XYZ") == ""
    reqs = pm.take_follow_requests()
    assert reqs[0][0] == "start" and reqs[0][1]["frequency"] == 453.1e6 and reqs[0][1]["record"]
    host.end_follow(fid)
    assert pm.take_follow_requests() == [("end", fid)]
    ids = [host.follow(453e6 + i * 12_500) for i in range(40)]
    assert sum(bool(i) for i in ids) == 16                               # MAX_FOLLOWS
    pm.shutdown()


def test_positions_are_validated():
    pm = PluginManager(PluginStore(persist=False), builtins=[EventProbe])
    pm.discover()
    pm.set_enabled("event_probe", True)
    host = pm.get("event_probe").host
    for bad in ({"id": "a", "lat": 95, "lon": 0}, {"id": "a", "lat": "x", "lon": 0}, {"lat": 1, "lon": 1},
                {"id": "a", "lat": 0, "lon": 0}, "nope"):
        host.position(bad)
    assert pm.positions_snapshot() == []
    for i in range(3):
        host.position({"id": "ship", "lat": 50 + i * 0.01, "lon": 1.0, "label": "x" * 999})
    (p,) = pm.positions_snapshot()
    assert len(p["track"]) == 3 and len(p["label"]) == 200
    pm.shutdown()


# ---------------------------------------------------------------------------- processing in the receiver

def test_channel_processing_runs_in_the_bank_and_keeps_decoders_raw():
    from sdrscanner.dsp import AUDIO_RATE, Channelizer, ChannelBank
    fs, off = 2_400_000, 300_000.0
    t = np.arange(fs) / fs
    x = (0.05 * np.exp(1j * 2 * np.pi * np.cumsum(off + 2500 * np.sin(2 * np.pi * 1000 * t)) / fs)
         ).astype(np.complex64)
    cfg = ChannelConfig(frequency=off, squelch_db=-60, deemphasis_us=0, notches=[[1000, 40, 40]])
    chz = Channelizer(fs, 0)
    bank = ChannelBank(chz, [cfg])
    heard, raw = [], []
    for i, X in chz.frames(x):
        f = bank.process(X, i)
        heard.append(f.pre[0])
        raw.append(f.raw[0])
    heard, raw = np.concatenate(heard)[AUDIO_RATE // 2:], np.concatenate(raw)[AUDIO_RATE // 2:]
    assert np.std(heard) < 0.05 * np.std(raw)          # the listener's 1 kHz tone is notched out...
    assert np.std(raw) > 0.1                            # ...while decoders still get it untouched


@pytest.mark.parametrize("threshold", [8.0])
def test_noise_blanker_in_the_engine_config(threshold):
    cfg = AppConfig.from_dict({"noise_blanker": threshold, "channels": []})
    assert cfg.noise_blanker == threshold
    assert AppConfig.from_dict({"noise_blanker": 999}).noise_blanker == 50.0
