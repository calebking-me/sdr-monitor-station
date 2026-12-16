"""POCSAG code words, and decoding them with soft decisions.

A code word is 32 bits: BCH(31,21) (bit 31 = the flag, 0 address / 1 message; 20 data
bits; 10 check bits) and an even parity bit. The code's minimum distance is 6, so a
decoder can correct 2 errors, or fill in up to 5 erased (unknown) bits, or 1 error
and 3 erasures - in general e errors and f erasures with 2e + f < 6.

The decoder works with a reliability alpha (0..1) for every bit, from the receiver.
Forney's generalized distance of a code word c from what was received is

    GD(c) = sum over bits where c agrees with the hard decision of (1 - alpha)
          + sum over bits where it disagrees of (1 + alpha)

and at most one code word can have GD < 6 (two such would be closer than the minimum
distance). With every alpha = 1 this is ordinary 2-error correction; a bit with
alpha = 0 is an erasure. A code word found with GD < 6 is therefore trusted.

Candidates come from a Chase search: every combination of flips of the least reliable
bits, each followed by ordinary 2-error correction. That covers errors-and-erasures
decoding with those bits as erasures, and finds the other plausible code words when
none is that close; the caller then picks one by content (valid characters) and marks
it as uncertain.
"""

from __future__ import annotations

from dataclasses import dataclass, field

SYNC = 0x7CD215D8
IDLE = 0x7A89C197
BCH_POLY = 0x769                  # x^10 + x^9 + x^8 + x^6 + x^5 + x^3 + 1
MIN_DISTANCE = 6
TRUST = 6.0                       # generalized distance below which a code word is trusted
FLAG = 1 << 31                    # set in message code words
CHASE_BITS = 6                    # least reliable bits tried flipped: 64 test patterns
IDLE_NEAR = 4                     # an otherwise uncertain word this close to the idle word is idle


def remainder(word31: int) -> int:
    """BCH(31,21) remainder of a 31-bit word (bits 30..0)."""
    r = word31
    for i in range(30, 9, -1):
        if r >> i & 1:
            r ^= BCH_POLY << (i - 10)
    return r & 0x3FF


def encode_codeword(data21: int) -> int:
    """The 32-bit code word for 21 bits (flag + 20 data bits): check bits and even parity."""
    word31 = (data21 << 10) | remainder(data21 << 10)
    cw = word31 << 1
    return cw | (cw.bit_count() & 1)


def syndrome(word: int) -> int:
    """11 bits: the BCH remainder of bits 31..1 and the overall parity. 0 for a code word."""
    return (remainder(word >> 1) << 1) | (word.bit_count() & 1)


_BIT_SYNDROME = [syndrome(1 << i) for i in range(32)]


def _error_table() -> dict[int, int]:
    """Syndrome -> error pattern, for every pattern of at most 2 bit errors (all distinct)."""
    table = {0: 0}
    for i in range(32):
        table[_BIT_SYNDROME[i]] = 1 << i
    for i in range(32):
        for j in range(i + 1, 32):
            table[_BIT_SYNDROME[i] ^ _BIT_SYNDROME[j]] = (1 << i) | (1 << j)
    return table


_ERRORS = _error_table()


def hard_decode(word: int) -> tuple[int | None, int]:
    """(code word, bits corrected), or (None, 0) if more than 2 bits are wrong."""
    e = _ERRORS.get(syndrome(word))
    if e is None:
        return None, 0
    return word ^ e, e.bit_count()


def generalized_distance(candidate: int, hard: int, alphas: list[float], base: float) -> float:
    """GD of a code word; `base` = sum(1 - alpha) over all bits (the GD of the hard decision)."""
    d = candidate ^ hard
    total = base
    while d:
        low = d & -d
        total += 2.0 * alphas[low.bit_length() - 1]
        d ^= low
    return total


@dataclass
class Decoded:
    hard: int                      # the received word (hard decisions)
    word: int                      # the best code word, or `hard` when none was found
    found: bool                    # a code word was found
    certain: bool                  # GD < 6: the only code word that close
    gd: float = 99.0
    fixed: int = 0                 # bits that differ from the hard decision
    alternatives: list = field(default_factory=list)   # [(gd, word)], best first, when not certain
    alphas: list = field(default_factory=list)

    @property
    def is_message(self) -> bool:
        return bool(self.word & FLAG)


def decode(hard: int, alphas: list[float] | None = None, soft: bool = True,
           chase_bits: int = CHASE_BITS) -> Decoded:
    """Decode one received word. `alphas[i]` is the reliability of bit i (bit 0 = parity, the
    last bit sent); without them (or with soft=False) only ordinary 2-error correction is used."""
    if alphas is None or not soft:
        fixed, n = hard_decode(hard)
        if fixed is None:
            return Decoded(hard, hard, False, False, alphas=list(alphas or []))
        return Decoded(hard, fixed, True, True, 2.0 * n, n, alphas=list(alphas or []))
    base = sum(1.0 - a for a in alphas)
    fixed, n = hard_decode(hard)
    if fixed is not None:
        g = generalized_distance(fixed, hard, alphas, base)
        if g < TRUST - 1e-9:
            return Decoded(hard, fixed, True, True, g, n, alphas=alphas)
    # Chase search over the least reliable bits (Gray code: one bit changes per step).
    order = sorted(range(32), key=alphas.__getitem__)[:chase_bits]
    candidates: dict[int, float] = {}
    if fixed is not None:
        candidates[fixed] = generalized_distance(fixed, hard, alphas, base)
    s = syndrome(hard)
    flips = 0
    for k in range(1, 1 << len(order)):
        bit = order[(k & -k).bit_length() - 1]          # the bit that changes between Gray codes
        flips ^= 1 << bit
        s ^= _BIT_SYNDROME[bit]
        e = _ERRORS.get(s)
        if e is not None:
            c = hard ^ flips ^ e
            if c not in candidates:
                candidates[c] = generalized_distance(c, hard, alphas, base)
    if (hard ^ IDLE).bit_count() <= IDLE_NEAR and IDLE not in candidates:
        candidates[IDLE] = generalized_distance(IDLE, hard, alphas, base)
    if not candidates:
        return Decoded(hard, hard, False, False, alphas=alphas)
    ranked = sorted((g, c) for c, g in candidates.items())
    g, best = ranked[0]
    certain = g < TRUST - 1e-9
    return Decoded(hard, best, True, certain, g, (best ^ hard).bit_count(),
                   [] if certain else ranked, alphas)
