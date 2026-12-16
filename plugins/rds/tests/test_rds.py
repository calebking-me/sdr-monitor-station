"""RDS: block check words."""

from __future__ import annotations

from rds.rds import block_ok, check_word


def test_rds_checkwords_detect_errors():
    w = (0xC201 << 10) | (check_word(0xC201) ^ 0x0FC)
    assert block_ok(w) == "A"
    assert block_ok(w ^ (1 << 13)) is None
