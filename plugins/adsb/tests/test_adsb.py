"""ADS-B decoding: published examples."""

from __future__ import annotations

from adsb.modes import cpr_global, parse as adsb_parse
from sdrscanner.plugins.toolkit import int_to_bits


def _hex_bits(h: str) -> list[int]:
    return int_to_bits(int(h, 16), 112)


def test_adsb_published_examples():
    """Examples from 'The 1090 MHz Riddle'."""
    assert adsb_parse(_hex_bits("8D4840D6202CC371C32CE0576098"))["callsign"] == "KLM1023"
    e = adsb_parse(_hex_bits("8D40621D58C382D690C8AC2863A7"))
    o = adsb_parse(_hex_bits("8D40621D58C386435CC412692AD6"))
    assert e["alt_ft"] == 38000
    assert cpr_global(e["cpr"], o["cpr"], latest_odd=False) == (52.2572, 3.91937)
    v = adsb_parse(_hex_bits("8D485020994409940838175B284F"))
    assert v["speed_kt"] == 159 and v["track"] == 183 and v["vrate_fpm"] == -832
    bad = _hex_bits("8D4840D6202CC371C32CE0576099")
    assert adsb_parse(bad) is None                          # CRC catches a flipped bit
