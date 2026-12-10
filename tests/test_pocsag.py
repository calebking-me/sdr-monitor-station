"""POCSAG decoder plugin."""

from __future__ import annotations

import csv

import numpy as np
import pytest
from plugin_helpers import FakeHost, feed

from sdrscanner.plugins.builtin import pocsag as P

PAGES = [(1234567, "STRUCTURE FIRE 123 MAIN ST", "alpha"), (200001, "5551234", "numeric"),
         (300002, "", "tone")]


def signal(pages=PAGES, baud=1200, noise=0.3, dc=0.2, invert=False, seed=0):
    x = P.fsk(P.encode(pages), baud) * 1.8 + dc
    x = np.concatenate((np.zeros(4800), x, np.zeros(9600)))
    if invert:
        x = -x
    return x + np.random.default_rng(seed).normal(0, noise, len(x))


def run(x, tmp_path=None, **settings):
    host = FakeHost(P.PocsagPlugin, tmp_path, **settings)
    p = P.PocsagPlugin(host)
    feed(p, x)
    p.stop()
    return host


def test_bch_corrects_up_to_two_errors():
    rng = np.random.default_rng(1)
    for _ in range(200):
        data = int(rng.integers(0, 1 << 21))
        cw = P.encode_codeword(data)
        flips = rng.choice(32, size=int(rng.integers(0, 3)), replace=False)
        bad = cw
        for f in flips:
            bad ^= 1 << int(f)
        fixed, n = P.correct(bad)
        assert fixed == cw and n == len(flips)
    assert P.correct(P.SYNC)[0] == P.SYNC and P.correct(P.IDLE)[0] == P.IDLE


@pytest.mark.parametrize("baud", P.BAUDS)
def test_pages_are_decoded_at_every_speed(baud):
    host = run(signal(baud=baud))
    got = [(r["capcode"], r["type"], r["message"], r["baud"]) for r in host.records]
    assert got == [("1234567", "Alpha", "STRUCTURE FIRE 123 MAIN ST", baud),
                   ("0200001", "Numeric", "5551234", baud),
                   ("0300002", "Tone", "", baud)]


def test_inverted_signal_and_function_codes():
    host = run(signal(invert=True))
    assert [r["capcode"] for r in host.records] == ["1234567", "0200001", "0300002"]
    assert [r["function"] for r in host.records] == ["3", "0", "1"]


def test_alerts_on_capcodes_and_keywords():
    host = run(signal(), alert_capcodes="200000-200010", alert_keywords="fire, flood")
    assert [r["alert"] for r in host.records] == [True, True, False]
    assert len(host.alerts) == 2 and "1234567" in host.alerts[0] and "STRUCTURE FIRE" in host.alerts[0]
    assert P.parse_capcodes("12, 30-20, x, 1-2-3") == [(12, 12), (20, 30)]


def test_csv_output_is_daily_and_formula_safe(tmp_path):
    pages = [(1234567, "=HYPERLINK(1)", "alpha")]
    run(signal(pages), tmp_path / "pocsag", csv=True)
    files = list((tmp_path / "pocsag").glob("pocsag_*.csv"))
    assert len(files) == 1
    rows = list(csv.reader(files[0].open(encoding="utf-8")))
    assert rows[0][4] == "capcode" and rows[1][4] == "1234567"
    assert rows[1][-1].startswith("'=")                       # not a formula in a spreadsheet


def test_noise_and_closed_squelch_give_nothing():
    noise = np.random.default_rng(3).normal(0, 1.0, 48_000 * 20)
    host = run(noise, ignore_squelch=True)
    assert host.records == []
    host = FakeHost(P.PocsagPlugin)
    p = P.PocsagPlugin(host)
    feed(p, signal(), squelch=lambda i: False)
    assert host.records == []
