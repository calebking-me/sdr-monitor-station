"""The per-channel processors (#1-#7) and the noise blanker (#5), measured."""

from __future__ import annotations

import numpy as np
import pytest

from sdrscanner.chain import (
    RATE, ChannelChain, Equalizer, IfNoiseReduction, Leveller, NoiseBlanker, PeakNotch, SpectralProcessor,
    VoiceDetector, _Stft,
)

HOP = 768
rng = np.random.default_rng(7)
T = np.arange(RATE * 4) / RATE
VOICE = sum(np.sin(2 * np.pi * 120 * k * T) / k for k in range(1, 25)) * \
    (0.5 + 0.5 * np.sign(np.sin(2 * np.pi * 4 * T))) * 0.05          # voiced, syllabic on/off at 4 Hz
NOISE = rng.standard_normal(len(T)) * 0.02


def stream(fn, x, *args):
    return np.concatenate([fn(x[i:i + HOP], *args) for i in range(0, len(x) - HOP + 1, HOP)])


def band_db(x, f):
    seg = x[-RATE:]
    X = np.abs(np.fft.rfft(seg * np.hanning(len(seg))))
    return 20 * np.log10(X[np.argmin(np.abs(np.fft.rfftfreq(len(seg), 1 / RATE) - f))] + 1e-12)


def test_stft_reconstructs_exactly():
    x = rng.standard_normal(RATE)
    s = _Stft(512)
    y = stream(lambda b: s.run(b, lambda S: S), x)
    assert np.max(np.abs(y[2048:] - x[2048 - 512:len(y) - 512])) < 1e-9


@pytest.mark.parametrize("strength,gain", [(0.3, 5.0), (1.0, 7.0)])
def test_noise_reduction_improves_snr(strength, gain):
    out = stream(SpectralProcessor().process, VOICE + NOISE, strength, False)[512:]
    ref = VOICE[:len(out)]

    def snr(a):
        return 10 * np.log10(np.sum(ref[-2 * RATE:] ** 2) / np.sum((a[-2 * RATE:] - ref[-2 * RATE:]) ** 2))
    assert snr(out) > snr((VOICE + NOISE)[:len(out)]) + gain


def test_auto_notch_removes_a_carrier_but_not_speech():
    tone = 0.3 * np.sin(2 * np.pi * 1000 * T)
    out = stream(SpectralProcessor().process, VOICE + tone, 0.0, True)
    assert band_db(VOICE + tone, 1000) - band_db(out, 1000) > 30
    assert abs(band_db(VOICE + tone, 360) - band_db(out, 360)) < 1          # a voice harmonic survives


def test_manual_notch_and_eq():
    tone = 0.3 * np.sin(2 * np.pi * 1000 * T)
    n = PeakNotch()
    n.configure(1000, 50, 40)
    out = stream(lambda b: n.run(b), tone + VOICE)
    assert band_db(tone + VOICE, 1000) - band_db(out, 1000) > 35
    assert abs(band_db(tone + VOICE, 2400) - band_db(out, 2400)) < 0.5
    eq = Equalizer()
    w = rng.standard_normal(len(T)) * 0.05
    out = stream(lambda b: eq.process(b, 0.0, 0.0, -9.0), w)
    assert band_db(w, 6000) - band_db(out, 6000) > 6 and abs(band_db(w, 150) - band_db(out, 150)) < 2


def test_if_noise_reduction_keeps_carriers():
    noise = ((rng.standard_normal(len(T)) + 1j * rng.standard_normal(len(T))) * 0.02).astype(np.complex64)
    carrier = (0.05 * np.exp(2j * np.pi * 700 * T)).astype(np.complex64)
    on = stream(IfNoiseReduction().process, noise, 0.8)
    assert 10 * np.log10(np.mean(np.abs(noise[-RATE:]) ** 2) / np.mean(np.abs(on[-RATE:]) ** 2)) > 8
    out = stream(IfNoiseReduction().process, carrier + noise, 0.8)

    def bin_db(x, f):
        X = np.fft.fft(x[-RATE:] * np.hanning(RATE))
        return 20 * np.log10(abs(X[np.argmin(np.abs(np.fft.fftfreq(RATE, 1 / RATE) - f))]))
    assert abs(bin_db(out, 700) - bin_db(carrier + noise, 700)) < 0.5        # AM needs its carrier


def test_leveller_brings_quiet_and_loud_together():
    quiet, loud = Leveller(), Leveller()
    a = stream(lambda b: quiet.process(b, True), VOICE * 0.3)
    b = stream(lambda b: loud.process(b, True), VOICE * 3)
    ra, rb = np.sqrt(np.mean(a[-RATE:] ** 2)), np.sqrt(np.mean(b[-RATE:] ** 2))
    assert 0.5 < ra / rb < 2.0                      # were 20 dB apart (the boost is capped at +18 dB)


def test_voice_detector():
    def rate(x):
        v = VoiceDetector()
        r = [v.update(x[i:i + HOP], HOP / RATE, 0.6) for i in range(0, len(x) - HOP, HOP)]
        return np.mean(r[30:])
    afsk = 0.3 * np.sin(2 * np.pi * np.cumsum(np.where((T * 1200).astype(int) % 2, 1200, 2200)) / RATE)
    assert rate(VOICE + NOISE) > 0.9
    assert rate(rng.standard_normal(len(T)) * 0.05) < 0.05
    assert rate(0.3 * np.sin(2 * np.pi * 1000 * T)) < 0.05
    assert rate(afsk) < 0.05


def test_chain_is_idle_when_everything_is_off():
    from sdrscanner.config import ChannelConfig
    c = ChannelConfig()
    assert not ChannelChain.audio_active(c) and not ChannelChain.if_active(c)
    c.eq_mid_db = 3
    assert ChannelChain.audio_active(c)


def test_noise_blanker():
    w = ((rng.standard_normal(240_000) + 1j * rng.standard_normal(240_000)) * 0.01).astype(np.complex64)
    w[::20_000] += 2.0
    nb = NoiseBlanker()
    out = nb.process(w, 8.0)
    assert np.abs(out).max() < 0.1 and 0 < nb.blanked < 200
    assert nb.process(w, 0.0) is w
