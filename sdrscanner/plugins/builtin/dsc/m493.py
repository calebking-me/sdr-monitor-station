"""The ITU-R M.493 10-bit character code (7 information bits LSB first, then the count of zero bits)."""

from __future__ import annotations

INFO_BITS = 7


def check_value(info: int) -> int:
    return INFO_BITS - bin(info & 0x7F).count("1")


def symbol_bits(info: int) -> list[int]:
    info &= 0x7F
    c = check_value(info)
    return [(info >> i) & 1 for i in range(INFO_BITS)] + [(c >> 2) & 1, (c >> 1) & 1, c & 1]


def decode_bits(bits) -> tuple[int, bool]:
    info = 0
    for i in range(INFO_BITS):
        info |= (int(bits[i]) & 1) << i
    c = ((int(bits[7]) & 1) << 2) | ((int(bits[8]) & 1) << 1) | (int(bits[9]) & 1)
    return info, c == check_value(info)


def ecc(chars) -> int:
    """Error-check character: XOR of the information bits of the message characters."""
    v = 0
    for c in chars:
        v ^= c & 0x7F
    return v
