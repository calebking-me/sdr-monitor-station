"""Error correction for the metadata of P25 Phase 1 voice frames (TIA-102.BAAA).

The header (HDU) and the link control and encryption sync carried in voice frames (LDU1, LDU2)
are sent as 6-bit "hex words", protected twice: each word by a short code (Golay (18,6,8) in the
header, Hamming (10,6,3) in the voice frames), and the words together by a Reed-Solomon code over
GF(64): RS(36,20,17) for the header, RS(24,12,13) for link control, RS(24,16,9) for encryption sync.

The Reed-Solomon decoder is the usual Berlekamp-Massey / Chien / Forney one. GF(64) is built on
x^6 + x + 1, as the NID's BCH code is.
"""

from __future__ import annotations

from typing import Optional, Sequence

PRIM = 0x43                       # x^6 + x + 1
N_FIELD = 63

EXP = [0] * (2 * N_FIELD)
LOG = [0] * 64
_v = 1
for _i in range(N_FIELD):
    EXP[_i] = _v
    LOG[_v] = _i
    _v <<= 1
    if _v & 0x40:
        _v ^= PRIM
for _i in range(N_FIELD, 2 * N_FIELD):
    EXP[_i] = EXP[_i - N_FIELD]


def gmul(a: int, b: int) -> int:
    return 0 if a == 0 or b == 0 else EXP[LOG[a] + LOG[b]]


def gdiv(a: int, b: int) -> int:
    if b == 0:
        raise ZeroDivisionError
    return 0 if a == 0 else EXP[(LOG[a] - LOG[b]) % N_FIELD]


def gpow(e: int) -> int:
    return EXP[e % N_FIELD]


def _eval_low(poly: Sequence[int], x: int) -> int:
    """poly[0] + poly[1] x + ... (lowest degree first)."""
    y = 0
    for c in reversed(poly):
        y = gmul(y, x) ^ c
    return y


class ReedSolomon:
    """A shortened RS(n, k) code over GF(64): k data words then n - k parity words, the first word sent
    being the highest power; generator roots alpha^fcr ... alpha^(fcr + n - k - 1)."""

    def __init__(self, n: int, k: int, fcr: int = 1):
        self.n, self.k, self.fcr, self.nroots = n, k, fcr, n - k
        gen = [1]                                     # highest degree first
        for i in range(self.nroots):
            root = gpow(fcr + i)
            out = gen + [0]
            for j, c in enumerate(gen):
                out[j + 1] ^= gmul(c, root)
            gen = out
        self.gen = gen

    def encode(self, data: Sequence[int]) -> list[int]:
        if len(data) != self.k:
            raise ValueError("wrong number of data words")
        rem = [0] * self.nroots
        for d in data:
            fb = (d & 0x3F) ^ rem[0]
            rem = rem[1:] + [0]
            if fb:
                for j in range(self.nroots):
                    rem[j] ^= gmul(fb, self.gen[j + 1])
        return [d & 0x3F for d in data] + rem

    def syndromes(self, word: Sequence[int]) -> list[int]:
        out = []
        for j in range(self.nroots):
            x = gpow(self.fcr + j)
            y = 0
            for c in word:                            # Horner, highest power first
                y = gmul(y, x) ^ c
            out.append(y)
        return out

    def decode(self, word: Sequence[int], max_errors: Optional[int] = None) -> Optional[tuple[list[int], int]]:
        """(the k data words, words corrected) or None if it can't be corrected (or needs more than
        max_errors corrections)."""
        if len(word) != self.n:
            return None
        r = [w & 0x3F for w in word]
        s = self.syndromes(r)
        if not any(s):
            return r[:self.k], 0
        # Berlekamp-Massey: the error locator (lowest degree first).
        c, b, length, m, bb = [1], [1], 0, 1, 1
        for nn in range(self.nroots):
            d = s[nn]
            for i in range(1, length + 1):
                if i < len(c):
                    d ^= gmul(c[i], s[nn - i])
            if d == 0:
                m += 1
                continue
            coef = gdiv(d, bb)
            shifted = [0] * m + [gmul(coef, x) for x in b]
            t = c[:]
            c = [(c[i] if i < len(c) else 0) ^ (shifted[i] if i < len(shifted) else 0)
                 for i in range(max(len(c), len(shifted)))]
            if 2 * length <= nn:
                length, b, bb, m = nn + 1 - length, t, d, 1
            else:
                m += 1
        while len(c) > 1 and c[-1] == 0:
            c.pop()
        if length > self.nroots // 2 or (max_errors is not None and length > max_errors):
            return None
        # Chien search: the powers p (symbol index n-1-p) where Lambda(alpha^-p) = 0.
        powers = [p for p in range(self.n) if _eval_low(c, gpow(-p)) == 0]
        if len(powers) != length:
            return None
        # Forney: magnitudes from Omega = S * Lambda mod x^nroots.
        omega = [0] * self.nroots
        for i, si in enumerate(s):
            for j, cj in enumerate(c):
                if i + j < self.nroots:
                    omega[i + j] ^= gmul(si, cj)
        deriv = [c[i] if i % 2 == 1 else 0 for i in range(1, len(c))]     # formal derivative
        for p in powers:
            xinv = gpow(-p)
            den = _eval_low(deriv, xinv)
            if den == 0:
                return None
            mag = gmul(gpow(p * (1 - self.fcr)), gdiv(_eval_low(omega, xinv), den))
            r[self.n - 1 - p] ^= mag
        if any(self.syndromes(r)):
            return None
        return r[:self.k], length


RS_HDU = ReedSolomon(36, 20)
RS_LC = ReedSolomon(24, 12)
RS_ESS = ReedSolomon(24, 16)


def words_to_bits(words: Sequence[int], width: int = 6) -> int:
    v = 0
    for w in words:
        v = (v << width) | (w & ((1 << width) - 1))
    return v


def decode_rs(code: ReedSolomon, words: Sequence[int], max_errors: int) -> Optional[list[int]]:
    """Decode with the roots P25 decoders use (alpha^1...), and the alpha^0... convention as a fallback:
    a received word is a codeword of at most one of them, so this can't mistake one for the other."""
    got = code.decode(words, max_errors)
    if got is None and code.fcr == 1:
        alt = _ALTERNATES.setdefault((code.n, code.k), ReedSolomon(code.n, code.k, fcr=0))
        got = alt.decode(words, max_errors)
    return None if got is None else got[0]


_ALTERNATES: dict = {}
