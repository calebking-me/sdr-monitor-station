"""Calibration (#8): frequency error, DC and IQ correction; spurs (#9)."""

from __future__ import annotations

import time

import numpy as np

import sdrscanner.engine as engine_mod
from sdrscanner.calibrate import IqCorrector, clean_spurs, find_spurs, image_rejection_db, measure_peak
from sdrscanner.config import AppConfig, ChannelConfig
from sdrscanner.dsp import Channelizer, ChannelBank
from sdrscanner.engine import Engine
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


def test_measure_peak_is_sub_hz_accurate():
    rate = 12_000
    t = np.arange(rate * 2) / rate
    rng = np.random.default_rng(0)
    iq = np.exp(2j * np.pi * 137.3 * t) + 0.1 * (rng.standard_normal(len(t)) + 1j * rng.standard_normal(len(t)))
    off, snr = measure_peak(iq, rate, 1000)
    assert abs(off - 137.3) < 0.2 and snr > 30
    assert measure_peak(0.1 * rng.standard_normal(len(t)) + 0j, rate, 1000) is None     # no carrier
    dc = np.ones(len(t)) + 0.05 * (rng.standard_normal(len(t)) + 1j * rng.standard_normal(len(t)))
    assert abs(measure_peak(dc, rate, 1000)[0]) < 0.1                 # a carrier exactly on frequency


def _measure(eng, freq, timeout=30):
    eng.measure_reference(freq, 1.5)
    end = time.time() + timeout
    while eng.measure_result is None and time.time() < end:
        time.sleep(0.05)
    return eng.measure_result


def test_ppm_is_measured_and_correcting_it_removes_the_error(monkeypatch):
    monkeypatch.setattr(engine_mod, "AudioManager", _Audio)
    ref = 162.55e6
    src = SimulatedSource([SimTransmitter(ref, -30, deviation=0.0)], realtime=False, noise_db=-80, xtal_ppm=30.0)
    monkeypatch.setattr(engine_mod, "make_source", lambda cfg: src)
    cfg = AppConfig(channels=[ChannelConfig(name="WX", frequency=162.40e6)])
    eng = Engine(cfg)
    eng.start()
    try:
        first = _measure(eng, ref)
        assert "error" not in first, first
        assert abs(first["ppm"] + 30) < 1.0          # a fast crystal makes signals appear low
        assert first["suggested_ppm"] == 30
        cfg.radio.ppm = first["suggested_ppm"]
        eng.radio_changed()
        time.sleep(0.3)
        second = _measure(eng, ref)
        assert abs(second["ppm"]) < 1.0, second       # corrected
        missing = _measure(eng, 500e6)
        assert "outside" in missing["error"]
    finally:
        eng.stop()


def test_dc_and_iq_correction():
    rate = 2_400_000
    t = np.arange(rate // 4) / rate
    tone = np.exp(2j * np.pi * 200e3 * t)
    i, q = tone.real, tone.imag
    bad = (1.0 * i + 1j * (1.15 * (q * np.cos(0.08) + i * np.sin(0.08)))) + (0.05 + 0.03j)   # gain, phase, DC
    bad = bad.astype(np.complex64)
    assert image_rejection_db(bad, rate, 200e3) < 30
    fix = IqCorrector()
    for k in range(0, len(bad), 50_000):
        out = fix.process(bad[k:k + 50_000], True, True)
    out = fix.process(bad, True, True)
    assert abs(np.mean(out)) < 0.005                               # DC gone
    assert image_rejection_db(out, rate, 200e3) > 40               # mirror image suppressed
    assert fix.process(bad, False, False) is bad                    # off: untouched


def test_spur_notch_in_the_channel_filter():
    fs, f0 = 2_400_000, 300_000.0
    t = np.arange(fs // 2) / fs
    spur = f0 + 1_200.0                                            # a birdie inside an AM channel
    x = (0.05 * np.exp(2j * np.pi * spur * t)).astype(np.complex64)
    out = {}
    for spurs in ((), ([spur, 600.0],)):
        chz = Channelizer(fs, 0)
        bank = ChannelBank(chz, [ChannelConfig(frequency=f0, mode="AM", bandwidth=8000, squelch_db=-120)],
                           spurs=spurs)
        levels = [float(bank.process(X, i).rssi[0]) for i, X in chz.frames(x)]
        out[bool(spurs)] = float(np.median(levels[3:]))       # steady state (not the switch-on frame)
    assert out[False] > -35 and out[True] < out[False] - 30         # the birdie no longer reaches the channel


def test_find_spurs_and_cleaning():
    f = np.linspace(100e6, 102.4e6, 4096, endpoint=False)
    s = np.random.default_rng(1).normal(-100, 1.0, len(f))
    s[1000] += 25
    s[3000] += 15
    s[2000] += 4                                                    # too small to count
    spurs = find_spurs(s, f)
    assert [round(x[0]) for x in spurs] == [round(f[1000]), round(f[3000])]
    assert clean_spurs([[100e6, 1], ["x"], [1e3, 100], [200e6, 1e9]]) == [[100_000_000, 50.0], [200_000_000, 50_000.0]]
    cfg = AppConfig.from_dict({"spurs": [[145e6, 2000]], "radio": {"dc_correction": True}})
    assert cfg.spurs == [[145_000_000, 2000.0]] and cfg.radio.dc_correction
    assert AppConfig.from_dict(cfg.to_dict()).spurs == cfg.spurs
