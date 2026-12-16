"""AIS: class B reports and unavailable positions."""

from __future__ import annotations

from ais.messages import encode_position, parse as ais_parse
from sdrscanner.plugins.toolkit import int_to_bits


def test_ais_class_b_and_unavailable_position():
    from ais.messages import bits_payload
    b = int_to_bits(18, 6) + [0, 0] + int_to_bits(244123456, 30) + [0] * 8 + int_to_bits(50, 10) + [0]
    b += int_to_bits(round(4.3 * 600000), 28) + int_to_bits(round(52.1 * 600000), 27)
    b += int_to_bits(900, 12) + int_to_bits(90, 9) + [0] * (168 - len(b) - 21)
    m = ais_parse(bits_payload(b))
    assert m["type"] == 18 and m["lat"] == 52.1 and m["lon"] == 4.3 and m["status"] == "class B"
    assert m["speed"] == 5.0 and m["course"] == 90.0
    na = ais_parse(encode_position(244123456, 91.0, 181.0))
    assert na["lat"] is None and na["lon"] is None
