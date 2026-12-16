"""ACARS (ARINC 618) character layer: parity, the block check sequence and the block format.

An ACARS block, as transmitted (each character 7-bit ASCII plus a parity bit in
bit 7, sent least-significant bit first):

    pre-key (all ones)  "+" "*"  SYN SYN  SOH
    mode (1)  address (7)  technical ack (1)  label (2)  block id (1)
    [STX  text (up to 220)]  ETX or ETB
    BCS (2 bytes, no parity, low byte first)  DEL

The BCS is CRC-16/KERMIT (CCITT polynomial, reflected, initial value 0) over
everything from the mode character to the suffix (ETX/ETB). Downlinks (aircraft
to ground) have a digit as block id, and their text starts with a 4-character
message number and a 6-character flight id.

Implemented from published descriptions of the format; the CRC table is
generated from its polynomial. Imports nothing from the host.
"""

from __future__ import annotations

SOH, STX, ETX, ETB, SYN, NAK, DEL = 0x01, 0x02, 0x03, 0x17, 0x16, 0x15, 0x7F
PREKEY_BITS = 128                 # all-ones bits before the bit/char sync (the "pre-key")
MAX_TEXT = 220
HEADER = 12                       # mode, address (7), ack, label (2), block id
MAX_BLOCK = HEADER + 1 + MAX_TEXT + 1        # mode .. suffix
POLY = 0x8408                     # CRC-16/CCITT, reflected


def _table() -> list[int]:
    t = []
    for i in range(256):
        c = i
        for _ in range(8):
            c = (c >> 1) ^ POLY if c & 1 else c >> 1
        t.append(c)
    return t


_T = _table()


def crc16(data: bytes | bytearray | list[int], crc: int = 0) -> int:
    """CRC-16/KERMIT (reflected CCITT, init 0, no final xor)."""
    for b in data:
        crc = (crc >> 8) ^ _T[(crc ^ b) & 0xFF]
    return crc


def _single_bit_syndromes(nbits: int) -> list[int]:
    """syn[d]: the CRC residue left by a single bit error d bits before the end of the checked data."""
    out, c = [], 0x8408                       # the error being the last bit processed
    for _ in range(nbits):
        out.append(c)
        c = (c >> 1) ^ POLY if c & 1 else c >> 1
    return out


MAX_BITS = (MAX_BLOCK + 2) * 8
SYNDROMES = _single_bit_syndromes(MAX_BITS)
SYNDROME_AT = {}
for _d, _s in enumerate(SYNDROMES):
    SYNDROME_AT.setdefault(_s, _d)            # unique: the CRC's period is far longer than a block


def with_parity(c: int, odd: bool = True) -> int:
    c &= 0x7F
    ones = bin(c).count("1")
    return c | (0x80 if (ones % 2 == 0) == odd else 0)


def parity_ok(byte: int, odd: bool = True) -> bool:
    return (bin(byte & 0xFF).count("1") % 2 == 1) == odd


def build_block(mode: str, address: str, label: str, block_id: str, text: str = "",
                ack: str = "\x15", suffix: int = ETX) -> bytes:
    """The transmitted bytes from SOH's successor (mode) through DEL, with parity and BCS."""
    addr = address[-7:].rjust(7, ".")
    body = [ord(mode[0]), *map(ord, addr), ord(ack[0]), *map(ord, label[:2].ljust(2)), ord(block_id[0])]
    if text:
        body += [STX, *(ord(ch) for ch in text[:MAX_TEXT])]
    body.append(suffix)
    framed = bytes(with_parity(c) for c in body)
    bcs = crc16(framed)
    return framed + bytes((bcs & 0xFF, bcs >> 8)) + bytes((with_parity(DEL),))


def transmitted_bytes(blocks: list[bytes]) -> list[int]:
    """Bytes as sent on air after the pre-key: '+' '*' SYN SYN SOH and each block (one burst each)."""
    out: list[int] = []
    for b in blocks:
        out += [with_parity(c) for c in (ord("+"), ord("*"), SYN, SYN, SOH)] + list(b)
    return out


def bits_lsb_first(data: list[int] | bytes) -> list[int]:
    return [(b >> i) & 1 for b in data for i in range(8)]


# Well-known message labels (ARINC 620). Others are shown as the bare label.
LABELS = {
    "_\x7f": "General response / no information",
    "H1": "Message to/from terminal",
    "Q0": "Link test",
    "SA": "Media advisory",
    "SQ": "Squitter (ground station)",
    "5Z": "Airline designated",
}


def label_text(label: str) -> str:
    shown = "_d" if label == "_\x7f" else label
    desc = LABELS.get(label)
    return f"{shown} {desc}" if desc else shown
