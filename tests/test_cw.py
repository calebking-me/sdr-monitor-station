"""Morse (CW) decoder plugin."""

from __future__ import annotations

import numpy as np
import pytest
from plugin_helpers import FakeHost, feed

from sdrscanner.plugins.builtin.cw import MORSE, CwPlugin, morse_audio

TEXT = "CQ CQ DE W1AW W1AW K"


def decode(text, wpm, pitch=700.0, noise=0.0, tail=3.0, **settings):
    x = np.concatenate((morse_audio(text, wpm, pitch), np.zeros(int(tail * 48_000), dtype=np.float32)))
    if noise:
        x = x + np.random.default_rng(1).normal(0, noise, len(x)).astype(np.float32)
    host = FakeHost(CwPlugin, **settings)
    feed(CwPlugin(host), x, mode="USB", freq=7.03e6)
    return host.final()


@pytest.mark.parametrize("wpm", [5, 8, 12, 20, 30, 40, 50, 60])
def test_speeds_from_5_to_60_wpm(wpm):
    rows = decode(TEXT, wpm)
    assert [r["text"] for r in rows] == [TEXT]
    assert rows[0]["wpm"] == pytest.approx(wpm, rel=0.15)
    assert rows[0]["pitch"] == pytest.approx(700, abs=5)


@pytest.mark.parametrize("text,wpm", [("E", 20), ("T", 20), ("EEEE", 20), ("TTTT", 20), ("55555", 15),
                                      ("00000", 15), ("VVV TEST", 5), ("TEST DE N0CALL", 5), ("SOS SOS", 25)])
def test_starts_and_characters_made_of_one_element(text, wpm):
    assert [r["text"] for r in decode(text, wpm)] == [text]


def test_repeater_id_with_the_pitch_found_or_fixed_and_in_noise():
    rows = decode("WR4ABC", 20, pitch=1000.0)
    assert [r["text"] for r in rows] == ["WR4ABC"] and rows[0]["pitch"] == pytest.approx(1000, abs=5)
    host = FakeHost(CwPlugin, pitch=1000)                     # pitch setting: no search
    feed(CwPlugin(host), np.concatenate((morse_audio("WR4ABC", 20, 1000.0), np.zeros(96_000, np.float32))))
    assert [r["text"] for r in host.final()] == ["WR4ABC"] and host.final()[0]["pitch"] == 1000
    # -5 dB in the whole 24 kHz band is still copied perfectly.
    noise = 0.5 / np.sqrt(2) / 10 ** (-5 / 20)
    assert [r["text"] for r in decode(TEXT, 20, noise=noise)] == [TEXT]


def test_pauses_start_new_lines_and_noise_alone_prints_nothing():
    x = np.concatenate((morse_audio("TEST", 20), np.zeros(4 * 48_000, np.float32), morse_audio("DE K1ABC", 20),
                        np.zeros(96_000, np.float32)))
    host = FakeHost(CwPlugin)
    feed(CwPlugin(host), x)
    assert [r["text"] for r in host.final()] == ["TEST", "DE K1ABC"]
    host = FakeHost(CwPlugin)
    feed(CwPlugin(host), np.random.default_rng(5).normal(0, 0.1, 48_000 * 20).astype(np.float32))
    assert host.records == []


def test_morse_table_is_unambiguous():
    assert len(set(MORSE.values())) == len(MORSE)
    assert all(set(code) <= {".", "-"} for code in MORSE)
