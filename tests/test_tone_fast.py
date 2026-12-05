"""Faster tone squelch: quick check of the channel's own tone/code, pre-buffered start, wrong tones."""

import time

import numpy as np
import pytest
from scipy.io import wavfile

import sdrscanner.engine as engine_mod
from sdrscanner.config import CTCSS_TONES, AppConfig, ChannelConfig
from sdrscanner.dsp import ChannelBank, Channelizer
from sdrscanner.engine import Engine
from sdrscanner.tools.gen_iq import AUDIO_FS, dcs_waveform, voice_like
from sdrscanner.tools.sim_source import SimTransmitter, SimulatedSource

FS = 2_400_000.0
OFF = 300_000.0


def fm(seconds, key_at, level_db=-68.0, ctcss=None, dcs=None, seed=0):
    """Voice-modulated FM at +300 kHz with a CTCSS tone or DCS code, keyed up at `key_at`."""
    rng = np.random.default_rng(seed)
    n = int(seconds * FS)
    t = np.arange(n) / FS
    ta = np.arange(int(seconds * AUDIO_FS) + 2) / AUDIO_FS
    voice = 0.8 * voice_like(ta, 140.0, rng)
    if ctcss:
        a = 0.85 * voice + 0.15 * np.sin(2 * np.pi * ctcss * ta)
    else:
        a = 0.8 * voice + dcs_waveform(dcs, False, ta + rng.uniform(0, 1))
    ph = np.cumsum(2 * np.pi * (OFF + 2500 * np.interp(t, ta, a)) / FS)
    x = (rng.standard_normal(n) + 1j * rng.standard_normal(n)) * (1e-3 / np.sqrt(2))
    x += (t >= key_at) * 10 ** (level_db / 20) * np.exp(1j * ph)
    return x.astype(np.complex64)


def first(x, cfg, pred):
    """Seconds into the stream when pred(frame) first holds, or None."""
    chz = Channelizer(FS, 0.0)
    bank = ChannelBank(chz, [cfg])
    for i, X in chz.frames(x):
        if pred(bank.process(X, i)):
            return (i + 1) * chz.frame_seconds
    return None


def opens(f):
    return f.open[0]


@pytest.mark.parametrize("tone", [67.0, 100.0, 156.7, 250.3])
def test_ctcss_opens_quickly_when_the_scanner_arrives(tone):
    # Carrier already up when the bank starts (what a scanner sees on arrival): ~0.3 s, was 0.64 s.
    t = first(fm(1.5, 0.0, ctcss=tone, seed=int(tone)), ChannelConfig(frequency=OFF, squelch_db=-95,
                                                                       ctcss_hz=tone), opens)
    assert t is not None and t <= 0.4
    # Keyed up while listening: ~0.25 s after key-up (was 0.49 s).
    t = first(fm(1.8, 0.6, ctcss=tone, seed=int(tone) + 1), ChannelConfig(frequency=OFF, squelch_db=-95,
                                                                           ctcss_hz=tone), opens)
    assert t is not None and t - 0.6 <= 0.35


@pytest.mark.parametrize("code", ["023", "754", "131"])
def test_dcs_opens_quickly_when_the_scanner_arrives(code):
    t = first(fm(1.5, 0.0, dcs=code, seed=7), ChannelConfig(frequency=OFF, squelch_db=-95, dcs_code=code), opens)
    assert t is not None and t <= 0.55                     # was 0.93 s


def test_adjacent_tones_and_codes_never_open_and_are_flagged_wrong():
    rng = np.random.default_rng(5)
    for k in range(10):
        j = int(rng.integers(1, len(CTCSS_TONES) - 1))
        want, sent = CTCSS_TONES[j], CTCSS_TONES[j + (1 if k % 2 else -1)]
        cfg = ChannelConfig(frequency=OFF, squelch_db=-95, ctcss_hz=want)
        x = fm(1.5, 0.0, level_db=-70 if k % 2 else -45, ctcss=sent, seed=100 + k)
        assert first(x, cfg, opens) is None, (want, sent)
        t = first(x, cfg, lambda f: f.tone_state[0] == -1)
        assert t is not None and t <= 0.5
    for want, sent in (("023", "025"), ("131", "132"), ("023", "047")):    # 047N is 023 inverted
        cfg = ChannelConfig(frequency=OFF, squelch_db=-95, dcs_code=want)
        x = fm(1.5, 0.0, dcs=sent, seed=200)
        assert first(x, cfg, opens) is None, (want, sent)
        assert first(x, cfg, lambda f: f.tone_state[0] == -1) is not None
    # The right tone is never reported as wrong.
    cfg = ChannelConfig(frequency=OFF, squelch_db=-95, ctcss_hz=100.0)
    assert first(fm(1.5, 0.0, ctcss=100.0, seed=300), cfg, lambda f: f.tone_state[0] == -1) is None


class Capture:
    """AudioManager stand-in that keeps what each device would play."""

    def __init__(self, *a):
        self.enabled = True
        self.written: dict[str, list[np.ndarray]] = {}

    def write(self, key, stereo):
        self.written.setdefault(key, []).append(stereo.copy())

    def close_unused(self, keys):
        pass

    def close_all(self):
        pass


def run_tx(monkeypatch, tmp_path, prebuffer, seconds=3.2):
    holder = {}

    def make(*a):
        holder["audio"] = Capture()
        return holder["audio"]
    monkeypatch.setattr(engine_mod, "AudioManager", make)
    src = SimulatedSource([SimTransmitter(146.52e6, -40, ctcss=100.0, bursts=[(1.0, 2.5)], audio_hz=700)])
    monkeypatch.setattr(engine_mod, "make_source", lambda cfg: src)
    ch = ChannelConfig(name="Rpt", frequency=146.52e6, squelch_db=-60, ctcss_hz=100.0, hang_time=0.2,
                       hold_time=0.0, record=True)
    cfg = AppConfig(channels=[ch], recordings_dir=str(tmp_path / ("pre" if prebuffer else "plain")))
    cfg.tone_prebuffer = prebuffer
    eng = Engine(cfg)
    eng.start()
    events = []
    end = time.time() + seconds
    while time.time() < end:
        events += eng.poll().events
        time.sleep(0.05)
    eng.stop()
    events += eng.poll().events
    out = np.concatenate(holder["audio"].written[""])
    return events, out


def test_prebuffer_keeps_the_start_of_the_transmission(monkeypatch, tmp_path):
    events, out = run_tx(monkeypatch, tmp_path, prebuffer=True)
    assert len(events) == 1
    ev = events[0]
    assert ev.duration == pytest.approx(1.5 + 0.2, abs=0.25)          # starts at key-up, not at decode
    rate, wav = wavfile.read(ev.recording)
    assert len(wav) / rate == pytest.approx(ev.duration, abs=0.25)
    # Everything was played, a little later (the squelch hang adds some noise at the end).
    played = (np.abs(out[:, 0]) > 0.05).sum() / 48_000
    assert played >= 1.5
    plain_events, plain_out = run_tx(monkeypatch, tmp_path, prebuffer=False)
    plain_played = (np.abs(plain_out[:, 0]) > 0.05).sum() / 48_000
    assert plain_events[0].duration < ev.duration - 0.15             # the first ~0.3 s were lost
    assert 0.15 < played - plain_played < 0.8


def test_scanner_remembers_a_wrong_tone_carrier(monkeypatch):
    class Silent(Capture):
        enabled = False
    monkeypatch.setattr(engine_mod, "AudioManager", Silent)
    src = SimulatedSource([SimTransmitter(462.5625e6, -40, ctcss=131.8)])        # never stops
    monkeypatch.setattr(engine_mod, "make_source", lambda cfg: src)
    chans = [ChannelConfig(name="A", frequency=146.52e6, squelch_db=-60),
             ChannelConfig(name="Wrong", frequency=462.5625e6, squelch_db=-60, ctcss_hz=100.0)]
    cfg = AppConfig(channels=chans)
    cfg.scan.enabled, cfg.scan.listen_time = True, 0.15
    eng = Engine(cfg)
    eng.start()
    visits, last = [], None
    try:
        end = time.time() + 4.0
        while time.time() < end:
            s = eng.poll()
            if s.scan and s.scan.state != "single":
                if last is None or last[0] != s.scan.index:
                    visits.append([s.scan.index, time.time()])
                last = visits[-1] if visits else None
            time.sleep(0.01)
    finally:
        eng.stop()
    assert chans[1].id in eng._wrong_tone
    stays = [b[1] - a[1] for a, b in zip(visits, visits[1:]) if a[0] == 1]
    assert len(stays) >= 3
    # The first visit waits for the tone decision (~0.3 s); later ones only the listen time.
    assert max(stays[1:]) < 0.4 and min(stays[1:]) < stays[0] + 0.05
