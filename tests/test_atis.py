"""ATIS decoder: the M.493 symbol layer, the AFSK modem and end-to-end decoding."""

from __future__ import annotations

import numpy as np
import pytest

from sdrscanner.plugins.builtin.atis import code, framer, receiver, signal
from sdrscanner.plugins.builtin.atis.plugin import AtisPlugin
from plugin_helpers import FakeHost, feed


# ---------------------------------------------------------------------------- symbol code

def test_symbol_code_round_trips_and_checks():
    for v in range(128):
        bits = code.symbol_bits(v)
        assert len(bits) == 10
        info, ok = code.decode_bits(bits)
        assert info == v and ok
    # A flipped information bit fails the check.
    bits = code.symbol_bits(42)
    bits[0] ^= 1
    _, ok = code.decode_bits(bits)
    assert not ok


def test_check_value_is_the_count_of_zero_bits():
    assert code.check_value(0b1111111) == 0
    assert code.check_value(0b0000000) == 7
    assert code.check_value(0b1010101) == 3


def test_message_chars_and_ecc():
    chars = code.message_chars("9211234567")
    assert chars[0] == code.FORMAT_ATIS and chars[6] == code.EOS
    assert chars[-1] == code.ecc(chars[:-1])          # ECC is the parity of the message characters


# ---------------------------------------------------------------------------- end to end

def test_decode_clean_identity():
    ident = "9211234567"
    res = framer.decode(*receiver.demodulate(signal.atis_signal(ident)))
    assert res is not None
    assert res.identity == ident and res.mid == "211" and res.country == "Germany"
    assert res.certain and res.ecc_ok and res.doubtful == []


@pytest.mark.parametrize("snr", [12, 8, 6])
def test_decodes_through_noise(snr):
    ident = "9244012345"
    ok = 0
    for seed in range(10):
        res = framer.decode(*receiver.demodulate(signal.atis_signal(ident, snr_db=snr, seed=seed)))
        ok += res is not None and res.identity == ident
    assert ok == 10


def test_tolerates_moderate_mistuning():
    ident = "9265987654"
    res = framer.decode(*receiver.demodulate(signal.atis_signal(ident, snr_db=12, freq_offset=150)))
    assert res is not None and res.identity == ident and res.country == "Sweden"


def test_no_telegram_from_noise():
    rng = np.random.default_rng(7)
    for _ in range(50):
        x = rng.standard_normal(4000).astype(np.float32) * 0.5
        assert framer.decode(*receiver.demodulate(x)) is None


def test_unknown_mid_reports_the_number():
    # MID 199 is not in the table.
    res = framer.decode(*receiver.demodulate(signal.atis_signal("9199000000")))
    assert res is not None and res.mid == "199" and res.country is None


# ---------------------------------------------------------------------------- plugin

def test_plugin_lists_a_decoded_burst():
    host = FakeHost(AtisPlugin)
    p = AtisPlugin(host)
    ident = "9205112233"                       # MID 205 = Belgium
    burst = signal.atis_signal(ident, snr_db=12, lead_s=0.05)
    x = np.concatenate([burst, np.zeros(4800, dtype=np.float32)])
    feed(p, x, name="Rhine", squelch=lambda i: i < len(burst))    # carrier falls after the burst -> decode
    rows = host.final()
    assert any(r.get("identity") == ident and r.get("country") == "Belgium" for r in rows)


def test_plugin_marks_uncertain_digits():
    host = FakeHost(AtisPlugin)
    p = AtisPlugin(host)
    x = signal.atis_signal("9211234567", snr_db=5, seed=2, lead_s=0.05)
    feed(p, x, name="R")
    p.channel_removed("ch1")
    # Either a clean decode or an uncertain one, but never a silent wrong answer without the mark.
    for r in host.final():
        if r.get("identity") and r.get("quality") != "ok":
            assert "_marks" in r
