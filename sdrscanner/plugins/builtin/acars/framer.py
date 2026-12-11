"""Find ACARS blocks in a demodulated bit stream, check and correct them, and split their fields.

Published descriptions of ACARS disagree on how the MSK tones map to bits. The
demodulator's bits (b) give every reading the sources describe, by XOR:

    "1200 Hz = bit changed"   b, or not b
    "2400 Hz = bit changed"   b XOR 0101..., or its inverse
    "1200 Hz = 1" (absolute)  b[k] XOR b[k-1], or its inverse

Each is searched for SYN SYN SOH; a block is only accepted when its BCS
(CRC-16) checks out, so a wrong reading never produces a message. The reading
that works is remembered and tried first.

Errors: a CRC residue that matches a single bit error is corrected when that
leaves every character with good parity; two bit errors are corrected when both
sit in characters with bad parity (or in the BCS). Anything else is reported as
damaged (if the user wants to see damaged blocks), with the characters whose
parity failed underlined.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from .code import (
    DEL, ETB, ETX, HEADER, MAX_BLOCK, SOH, STX, SYN, SYNDROME_AT, SYNDROMES, bits_lsb_first, crc16,
    parity_ok,
)

SYNC_BITS = np.array(bits_lsb_first([SYN, SYN, SOH]), dtype=np.int8)
SYNC_ERRORS = 1                 # bits of SYN SYN SOH that may be wrong
READINGS = ("1200=changed", "1200=changed inverted", "2400=changed", "2400=changed inverted",
            "absolute", "absolute inverted")
_W = 1 << np.arange(8)


@dataclass
class Block:
    mode: str
    address: str                  # registration without the leading dots
    ack: str
    label: str
    block_id: str
    text: str                     # 7-bit text (control characters kept)
    more: bool                    # ETB: more blocks of this message follow
    corrected: int                # bits corrected (0, 1, 2); -1 = damaged (BCS failed)
    reading: str
    start_bit: int                # first SYN bit, in the demodulator's bit numbering
    end_bit: int                  # bit after the BCS
    doubtful_text: list = field(default_factory=list)   # text indices whose parity failed (damaged only)

    @property
    def downlink(self) -> bool:
        return self.block_id.isdigit()

    @property
    def msg_no(self) -> str:
        return self.text[:4] if self.downlink and len(self.text) >= 10 else ""

    @property
    def flight(self) -> str:
        return self.text[4:10].strip() if self.downlink and len(self.text) >= 10 else ""

    @property
    def body(self) -> str:
        return self.text[10:] if self.downlink and len(self.text) >= 10 else self.text

    @property
    def body_offset(self) -> int:
        return 10 if self.downlink and len(self.text) >= 10 else 0


def readings(b: np.ndarray) -> list[tuple[str, np.ndarray]]:
    b = np.asarray(b, dtype=np.int8)
    alt = (np.arange(len(b)) & 1).astype(np.int8)
    diff = np.concatenate(([0], b[1:] ^ b[:-1])).astype(np.int8)
    return list(zip(READINGS, (b, 1 - b, b ^ alt, 1 - (b ^ alt), diff, 1 - diff)))


def _printable(c: int) -> bool:
    return 0x20 <= c <= 0x7E


def _header_ok(frame: list[int]) -> bool:
    h = [c & 0x7F for c in frame[:HEADER]]
    label_ok = _printable(h[9]) and (_printable(h[10]) or h[10] == DEL)
    return (_printable(h[0]) and all(_printable(c) for c in h[1:8]) and label_ok and _printable(h[11])
            and (len(frame) == HEADER + 1 or frame[HEADER] & 0x7F == STX)
            and frame[-1] & 0x7F in (ETX, ETB))


def _parity_sense(frame: list[int]) -> bool:
    return sum(parity_ok(c, True) for c in frame) * 2 >= len(frame)        # True = odd


def _check_plain(frame: list[int], lo: int, hi: int) -> bool:
    """Valid as received, under any of the CRC conventions the descriptions allow."""
    if crc16(bytes(frame) + bytes((lo, hi))) == 0:                         # 8-bit chars, BCS low byte first
        return True
    if crc16(bytes(c & 0x7F for c in frame)) == lo | hi << 8:             # parity bits excluded
        return True
    return crc16(bytes(frame)) == hi | lo << 8                             # BCS high byte first


def _correct(frame: list[int], lo: int, hi: int) -> Optional[tuple[list[int], int, int, int]]:
    """Correct up to two bit errors (8-bit chars, BCS low byte first). (frame, lo, hi, bits) or None."""
    data = list(frame) + [lo, hi]
    nbits = len(data) * 8
    s = crc16(bytes(data))
    if s == 0:
        return None
    odd = _parity_sense(frame)
    bad = [i for i, c in enumerate(frame) if not parity_ok(c, odd)]
    if len(bad) > 4:
        return None

    def where(d: int) -> tuple[int, int]:                 # distance from the end -> (byte, bit)
        return len(data) - 1 - d // 8, 7 - d % 8

    def accept(fixes) -> Optional[tuple[list[int], int, int, int]]:
        out = list(data)
        for i, j in fixes:
            out[i] ^= 1 << j
        f = out[:-2]
        if all(parity_ok(c, odd) for c in f) and _header_ok(f):
            return f, out[-2], out[-1], len(fixes)
        return None

    d = SYNDROME_AT.get(s)
    if d is not None and d < nbits:
        i, j = where(d)
        if i >= len(frame) or i in bad:
            got = accept([(i, j)])
            if got:
                return got
    bcs_bytes = (len(data) - 2, len(data) - 1)
    for i in list(bad) + list(bcs_bytes):
        for j in range(8):
            d1 = (len(data) - 1 - i) * 8 + (7 - j)
            d2 = SYNDROME_AT.get(s ^ SYNDROMES[d1])
            if d2 is None or d2 >= nbits or d2 == d1:
                continue
            i2, j2 = where(d2)
            if (i2 in bad or i2 in bcs_bytes) and (i2 != i or i in bcs_bytes):
                got = accept([(i, j), (i2, j2)])
                if got:
                    return got
    return None


def _make(frame: list[int], corrected: int, reading: str, start_bit: int, end_bit: int,
          doubtful: Optional[set] = None) -> Block:
    h = [c & 0x7F for c in frame]
    text_codes = h[HEADER + 1:-1] if len(h) > HEADER + 1 else []
    return Block(mode=chr(h[0]), address="".join(map(chr, h[1:8])).lstrip("."), ack=chr(h[8]),
                 label=chr(h[9]) + chr(h[10]), block_id=chr(h[11]), text="".join(map(chr, text_codes)),
                 more=h[-1] == ETB, corrected=corrected, reading=reading, start_bit=start_bit,
                 end_bit=end_bit,
                 doubtful_text=sorted(i - HEADER - 1 for i in (doubtful or ()) if HEADER < i < len(h) - 1))


def _block_at(s: np.ndarray, start: int, reading: str, allow_damaged: bool) -> Optional[Block]:
    """The block whose SOH ends at bit `start` (sync begins 24 bits earlier)."""
    nbytes = min(MAX_BLOCK + 3, (len(s) - start) // 8)
    if nbytes < HEADER + 3:
        return None
    by = (s[start:start + nbytes * 8].reshape(nbytes, 8) * _W).sum(axis=1).astype(int).tolist()
    ends = [i for i in range(HEADER, nbytes - 2)
            if by[i] & 0x7F in (ETX, ETB) or (i + 3 < nbytes and by[i + 3] & 0x7F == DEL)]
    sync_bit = start - len(SYNC_BITS)
    for i in ends:
        frame, lo, hi = by[:i + 1], by[i + 1], by[i + 2]
        if _check_plain(frame, lo, hi) and _header_ok(frame):
            odd = _parity_sense(frame)
            if sum(parity_ok(c, odd) for c in frame) >= 0.9 * len(frame):
                return _make(frame, 0, reading, sync_bit, start + (i + 3) * 8)
        got = _correct(frame, lo, hi)
        if got:
            return _make(got[0], got[3], reading, sync_bit, start + (i + 3) * 8)
    if not allow_damaged or not ends:
        return None
    with_del = [i for i in ends if i + 3 < nbytes and by[i + 3] & 0x7F == DEL]
    i = (with_del or ends)[0]
    frame = by[:i + 1]
    odd = _parity_sense(frame)
    head_good = sum(parity_ok(c, odd) for c in frame[:HEADER])
    if head_good < HEADER - 1 or sum(_printable(c & 0x7F) for c in frame[:HEADER]) < HEADER - 1:
        return None
    doubtful = {k for k, c in enumerate(frame) if not parity_ok(c, odd)}
    return _make(frame, -1, reading, sync_bit, start + (i + 3) * 8, doubtful)


def find_blocks(bits: np.ndarray, prefer: Optional[str] = None, damaged: bool = False) -> list[Block]:
    """Every ACARS block in the bit stream, in order. `prefer`: the reading to try first; damaged
    blocks are only reported for that reading (another reading's damaged guess would be noise)."""
    found: list[Block] = []
    order = readings(bits)
    if prefer in READINGS:
        order.sort(key=lambda r: r[0] != prefer)
    trusted = prefer or READINGS[0]
    for name, s in order:
        if len(s) < len(SYNC_BITS) + (HEADER + 3) * 8:
            continue
        w = sliding_window_view(s, len(SYNC_BITS))
        hits = np.flatnonzero((w != SYNC_BITS).sum(axis=1) <= SYNC_ERRORS)
        next_free = 0
        for h in hits.tolist():
            if h < next_free or any(b.start_bit - 8 <= h < b.end_bit for b in found):
                continue
            blk = _block_at(s, h + len(SYNC_BITS), name, damaged and name == trusted)
            if blk is not None:
                found.append(blk)
                next_free = blk.end_bit
    found.sort(key=lambda b: b.start_bit)
    return found
