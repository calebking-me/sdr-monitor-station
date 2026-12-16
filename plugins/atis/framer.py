"""Find and decode an ATIS telegram in a demodulated bit stream.

Locks onto the word-sync run of phasing characters, de-interleaves the 4-slot
Dx/Rx time diversity (taking whichever copy passes its M.493 check), verifies
the error-check character, and extracts the 10-digit identity and its country.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import numpy as np

from .code import (
    BITS, DIVERSITY, EOS, FORMAT_ATIS, PHASING_DX, decode_bits, ecc, mid_country, two_digits,
)
from .signal import SYNC_REPEAT

BODY_CHARS = 8                # format, 5 identity characters, EOS, ECC
CONTENT_SYMBOLS = 2 * (BODY_CHARS + DIVERSITY)   # Dx+Rx for each slot, with the flush slots


@dataclass
class Atis:
    identity: str                     # 10 digits
    mid: str                          # the 3 Maritime Identification Digits
    country: Optional[str]
    certain: bool                     # every character trusted and the ECC matched
    ecc_ok: bool
    doubtful: list = field(default_factory=list)      # identity character indices that are uncertain


def _symbol(bits: np.ndarray, rels: np.ndarray, pos: int):
    """(info, check-ok, reliability) for the 10-bit symbol at bit `pos`, or None if out of range."""
    if pos < 0 or pos + BITS > len(bits):
        return None
    info, ok = decode_bits([int(b) for b in bits[pos:pos + BITS]])
    rel = float(np.mean(rels[pos:pos + BITS])) if len(rels) >= pos + BITS else 0.0
    return info, ok, rel


def _find_sync(bits: np.ndarray, rels: np.ndarray) -> Optional[int]:
    """Bit index where the first content character (the format specifier) begins, or None."""
    best_pos, best_score = None, 1
    limit = len(bits) - BITS * (SYNC_REPEAT + 1)
    for p in range(max(0, limit)):
        score = 0
        for k in range(SYNC_REPEAT):
            sym = _symbol(bits, rels, p + k * BITS)
            if sym is not None and sym[1] and sym[0] == PHASING_DX:
                score += 1
        if score > best_score:
            best_score, best_pos = score, p
    if best_pos is None:
        return None
    # Skip the run of phasing (125) characters; content starts at the first non-125 character.
    pos = best_pos
    for _ in range(SYNC_REPEAT + 2):
        sym = _symbol(bits, rels, pos)
        if sym is not None and sym[1] and sym[0] == PHASING_DX:
            pos += BITS
        else:
            break
    return pos


def _choose(dx, rx) -> tuple[Optional[int], bool]:
    """Pick the better of the Dx and Rx copies of a character. Returns (value, certain)."""
    cands = [c for c in (dx, rx) if c is not None]
    if not cands:
        return None, False
    passing = [c for c in cands if c[1]]
    if passing:
        if len(passing) == 2:
            if passing[0][0] == passing[1][0]:
                return passing[0][0], True          # both copies agree and check out
            return max(passing, key=lambda c: c[2])[0], False
        return passing[0][0], True                  # exactly one copy is valid
    best = max(cands, key=lambda c: c[2])            # neither checks out: least unreliable, uncertain
    return best[0], False


def decode(bits: np.ndarray, rels: np.ndarray) -> Optional[Atis]:
    """The ATIS telegram in this bit stream, or None if no plausible one is found."""
    bits = np.asarray(bits, dtype=np.int8)
    rels = np.asarray(rels, dtype=np.float64)
    start = _find_sync(bits, rels)
    if start is None:
        return None

    def content(symbol_index: int):
        return _symbol(bits, rels, start + symbol_index * BITS)

    body: list[Optional[int]] = []
    certain_flags: list[bool] = []
    for i in range(BODY_CHARS):
        dx = content(2 * i)                          # the Dx copy of character i
        rx = content(2 * (i + DIVERSITY) + 1)        # its Rx repeat, 4 slots later
        value, certain = _choose(dx, rx)
        body.append(value)
        certain_flags.append(certain)
    if body[0] != FORMAT_ATIS or any(v is None for v in body):
        return None                                  # not an ATIS self-ID telegram

    identity_chars = body[1:1 + 5]
    recv_eos, recv_ecc = body[6], body[7]
    computed_ecc = ecc([v for v in body[:7]])
    ecc_ok = (recv_ecc == computed_ecc) and (recv_eos == EOS)

    identity = "".join(two_digits(v) for v in identity_chars)
    doubtful = []
    for ci, certain in enumerate(certain_flags[1:6]):     # the 5 identity characters -> 10 digits
        if not certain:
            doubtful.extend([ci * 2, ci * 2 + 1])
    mid = identity[1:4]
    certain = ecc_ok and all(certain_flags[1:7])
    return Atis(identity=identity, mid=mid, country=mid_country(mid), certain=certain,
                ecc_ok=ecc_ok, doubtful=sorted(set(doubtful)))
