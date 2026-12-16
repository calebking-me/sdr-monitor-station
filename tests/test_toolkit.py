"""The plugin toolkit (shared helpers of the plugin API)."""

from __future__ import annotations

from sdrscanner.plugins.toolkit import crc16_x25


def test_crc16_x25_check_value():
    assert crc16_x25(b"123456789") == 0x906E
