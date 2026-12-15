"""The faster DSP paths give the same results as the straightforward ones they replaced."""

from __future__ import annotations

import numpy as np
import pytest
import scipy.fft as sfft
from scipy import ndimage, signal

from sdrscanner import chain
from sdrscanner.dsp import Channelizer, IqTap


def _reference_tap(fs, center, freq, want, chunks):
    """IqTap as it was: mix every sample, low-pass every sample, keep one in `decim`."""
    decim = max(1, int(fs // want))
    rate = fs / decim
    ntaps = min(511, 8 * decim + 1) | 1
    h = signal.firwin(ntaps, 0.42 * rate, fs=fs).astype(np.float32)
    zi = np.zeros(ntaps - 1, dtype=np.complex64)
    phase, skip, out = 0.0, 0, []
    for x in chunks:
        n = len(x)
        step = -2 * np.pi * (freq - center) / fs
        ph = phase + step * np.arange(n)
        phase = float((phase + step * n) % (2 * np.pi))
        y, zi = signal.lfilter(h, 1.0, x * np.exp(1j * ph).astype(np.complex64), zi=zi)
        out.append(y[skip::decim])
        skip = (skip - n) % decim
    return np.concatenate(out)


@pytest.mark.parametrize("fs,want", [(2.4e6, 48_000.0), (2.048e6, 48_000.0), (2.4e6, 250_000.0), (1e6, 999_000.0)])
def test_iq_tap_equals_filter_then_decimate(fs, want):
    rng = np.random.default_rng(1)
    n = int(fs * 0.4)
    x = ((rng.standard_normal(n) + 1j * rng.standard_normal(n)) * 0.1).astype(np.complex64)
    x += (0.3 * np.exp(2j * np.pi * 120e3 * np.arange(n) / fs)).astype(np.complex64)
    cuts = [0, 7, 1000, 1001, n // 3, n // 3 + 13, n]          # odd chunk sizes, an empty-ish one
    chunks = [x[a:b] for a, b in zip(cuts, cuts[1:])]
    tap = IqTap(fs, 851e6, 851e6 + 120e3, want)
    got = np.concatenate([tap.process(c) for c in chunks])
    ref = _reference_tap(fs, 851e6, 851e6 + 120e3, want, chunks)
    assert got.shape == ref.shape and got.dtype == np.complex64
    assert np.max(np.abs(got - ref)) < 1e-5 * np.max(np.abs(ref))
    assert len(tap.process(np.zeros(0, np.complex64))) == 0


def test_channelizer_batched_frames_equal_one_by_one():
    rng = np.random.default_rng(2)
    x = (rng.standard_normal(400_000) + 1j * rng.standard_normal(400_000)).astype(np.complex64)
    for fs in (2.4e6, 2.048e6):
        new, old = Channelizer(fs, 0.0), Channelizer(fs, 0.0)
        got, ref = [], []
        buf = old._buf
        for a, b in ((0, 999), (999, 131_072), (131_072, 131_073), (131_073, 400_000)):
            got += [(i, X.copy()) for i, X in new.frames(x[a:b])]
            buf = np.concatenate((buf, x[a:b]))
            pos = 0
            while pos + old.n <= len(buf):
                ref.append((len(ref), sfft.fft(buf[pos:pos + old.n])))
                pos += old.hop
            buf = buf[pos:]
        assert [i for i, _ in got] == [i for i, _ in ref]
        assert all(np.array_equal(g, r) for (_, g), (_, r) in zip(got, ref))
        assert np.array_equal(new._buf, buf)


def _reference_stft(n, complex_input, x_chunks, frame_fn):
    """The STFT as it was: one frame at a time."""
    hop, win = n // 2, chain._sqrt_hann(n)
    dt = np.complex128 if complex_input else np.float64
    inbuf, tail, outbuf, out = np.zeros(0, dt), np.zeros(hop, dt), np.zeros(n, dt), []
    for x in x_chunks:
        inbuf = np.concatenate((inbuf, x))
        produced = []
        while len(inbuf) >= n:
            spec = np.fft.fft(inbuf[:n] * win) if complex_input else np.fft.rfft(inbuf[:n] * win)
            spec = frame_fn(spec)
            y = (np.fft.ifft(spec) if complex_input else np.fft.irfft(spec, n)) * win
            produced.append(tail + y[:hop])
            tail = y[hop:].copy()
            inbuf = inbuf[hop:]
        if produced:
            outbuf = np.concatenate((outbuf, *produced))
        out.append(outbuf[:len(x)])
        outbuf = outbuf[len(x):]
    return np.concatenate(out)


@pytest.mark.parametrize("complex_input", [False, True])
def test_batched_stft_equals_frame_by_frame(complex_input):
    rng = np.random.default_rng(3)
    x = rng.standard_normal(20_000) + (1j * rng.standard_normal(20_000) if complex_input else 0)
    chunks = [x[i:i + 768] for i in range(0, len(x), 768)]
    state = {"k": 0}

    def fn(spec):                       # stateful, like the noise reduction
        state["k"] += 1
        return spec * (0.5 + 0.5 * np.cos(state["k"] * 0.1))
    ref = _reference_stft(256, complex_input, chunks, fn)
    state["k"] = 0
    st = chain._Stft(256, complex_input)
    got = np.concatenate([st.run(c, fn) for c in chunks])
    assert np.allclose(got, ref, rtol=0, atol=1e-12)


def test_median_helpers_equal_numpy_and_ndimage():
    rng = np.random.default_rng(4)
    for n in (1, 2, 7, 256, 257):
        v = rng.standard_normal(n)
        assert chain._median(v) == pytest.approx(float(np.median(v)), abs=0)
    v = rng.random(256)
    fast = np.partition(v[chain._window_index(256, 9)], 4, axis=1)[:, 4]
    assert np.array_equal(fast, ndimage.median_filter(v, size=9, mode="wrap"))
    assert np.array_equal(v[chain._shift_index(256, 3)], np.roll(v, 3))
    assert np.array_equal(v[chain._shift_index(256, -1)], np.roll(v, -1))


def test_auto_notch_running_statistics_match_full_recompute():
    """The notch keeps running sums of its history; the decisions match recomputing every frame."""
    rng = np.random.default_rng(5)
    sp = chain.SpectralProcessor()
    hist = np.zeros_like(sp.hist)
    for k in range(300):
        p = rng.random(257) * (10.0 if k % 50 < 3 else 1.0)       # bursts make big swings
        p[40] = 50.0                                               # a steady carrier
        sp._notch_gain(p)
        hist[k % len(hist)] = p
        if k >= len(hist):
            assert np.allclose(sp._sum, hist.sum(axis=0), rtol=1e-9)
            assert np.allclose(sp._sumsq, np.square(hist).sum(axis=0), rtol=1e-9)
    assert sp.notch_gain[40] < 0.1 and sp.notch_gain[100] > 0.9
