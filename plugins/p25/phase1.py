"""P25 Phase 1 (TIA-102.BAAA) frame layer: frame sync, NID, status symbols, TSBK trellis decoding.

Implemented from the standard's definitions: the BCH(63,16) code of the NID is
generated from its roots in GF(64), the 1/2-rate trellis code from its state
table, and the CRC from its polynomial.

Frame layout (dibits): 24 sync, 32 NID, then the frame's data. Every 36th dibit
of the frame, counting the sync's first as 1, is a status symbol that is not
part of the data (the first one sits inside the NID).
"""

from __future__ import annotations

from typing import Optional, Sequence

import numpy as np

FRAME_SYNC = 0x5575F5FF77FF
SYNC_DIBITS = np.array([(FRAME_SYNC >> (46 - 2 * i)) & 3 for i in range(24)], np.uint8)
DIBIT_LEVEL = {0: 1.0, 1: 3.0, 2: -1.0, 3: -3.0}
SYNC_LEVELS = np.array([DIBIT_LEVEL[int(d)] for d in SYNC_DIBITS], np.float32)

DUID_HDU, DUID_TDU, DUID_LDU1, DUID_TSDU, DUID_LDU2, DUID_PDU, DUID_TDULC = 0, 3, 5, 7, 10, 12, 15
DUID_NAMES = {0: "HDU", 3: "TDU", 5: "LDU1", 7: "TSDU", 10: "LDU2", 12: "PDU", 15: "TDULC"}
STATUS_PERIOD = 36


# ---------------------------------------------------------------------------- BCH(63,16) for the NID

def _gf64():
    exp, log = [0] * 126, [0] * 64
    v = 1
    for i in range(63):
        exp[i] = v
        log[v] = i
        v <<= 1
        if v & 0x40:
            v ^= 0x43                     # x^6 + x + 1
    for i in range(63, 126):
        exp[i] = exp[i - 63]
    return exp, log


def _minpoly(i: int, exp) -> int:
    """Minimal polynomial (bit mask, bit k = x^k) of alpha^i over GF(2)."""
    conj, j = [], i % 63
    while j not in conj:
        conj.append(j)
        j = (2 * j) % 63
    # Product of (x - alpha^c) with GF(64) coefficients.
    poly = [1]                           # coefficients as field elements, lowest first
    log = {v: k for k, v in enumerate(exp[:63])}

    def mul(a, b):
        return 0 if a == 0 or b == 0 else exp[log[a] + log[b]]
    for c in conj:
        root = exp[c]
        new = [0] * (len(poly) + 1)
        for k, a in enumerate(poly):
            new[k + 1] ^= a
            new[k] ^= mul(a, root)
        poly = new
    mask = 0
    for k, a in enumerate(poly):
        assert a in (0, 1)
        mask |= a << k
    return mask


def _pmul(a: int, b: int) -> int:
    r = 0
    while b:
        if b & 1:
            r ^= a
        a <<= 1
        b >>= 1
    return r


def _bch_generator() -> int:
    exp, _ = _gf64()
    g, seen = 1, set()
    for i in range(1, 23):                # designed distance 23: roots alpha^1 .. alpha^22
        m = _minpoly(i, exp)
        if m not in seen:
            seen.add(m)
            g = _pmul(g, m)
    return g


BCH_GEN = _bch_generator()                # degree 47


def _pmod(v: int, g: int, deg: int) -> int:
    for i in range(v.bit_length() - 1, deg - 1, -1):
        if v >> i & 1:
            v ^= g << (i - deg)
    return v


def nid_encode(nac: int, duid: int) -> int:
    """64-bit NID: 16 data bits, 47 BCH parity bits, an even parity bit."""
    info = ((nac & 0xFFF) << 4) | (duid & 0xF)
    cw = (info << 47) | _pmod(info << 47, BCH_GEN, 47)
    return (cw << 1) | (bin(cw).count("1") & 1)


_NID_TABLE: Optional[np.ndarray] = None


def _nid_table() -> np.ndarray:
    global _NID_TABLE
    if _NID_TABLE is None:
        _NID_TABLE = np.array([nid_encode(i >> 4, i & 15) >> 1 for i in range(65536)], np.uint64)
    return _NID_TABLE


def _popcount64(a: np.ndarray) -> np.ndarray:
    a = a - ((a >> np.uint64(1)) & np.uint64(0x5555555555555555))
    a = (a & np.uint64(0x3333333333333333)) + ((a >> np.uint64(2)) & np.uint64(0x3333333333333333))
    a = (a + (a >> np.uint64(4))) & np.uint64(0x0F0F0F0F0F0F0F0F)
    return ((a * np.uint64(0x0101010101010101)) >> np.uint64(56)).astype(np.int32)


def nid_decode(word64: int, expect_nac: Optional[int] = None) -> Optional[tuple[int, int, int]]:
    """(NAC, DUID, bit errors) of a received NID, or None if it is too damaged (BCH corrects 11)."""
    word64 = int(word64)
    cw = np.uint64((word64 >> 1) & ((1 << 63) - 1))
    info = (word64 >> 48) & 0xFFFF
    # Fast path: the received data bits are right.
    t = _nid_table()
    errs = bin(int(t[info]) ^ int(cw)).count("1")
    if errs <= 4:
        return info >> 4, info & 15, errs
    if expect_nac is not None:
        cands = (expect_nac << 4) + np.arange(16)
        d = _popcount64(t[cands] ^ cw)
        k = int(np.argmin(d))
        if d[k] <= 11:
            return expect_nac, k, int(d[k])
    d = _popcount64(t ^ cw)
    k = int(np.argmin(d))
    if d[k] > 11:
        return None
    return k >> 4, k & 15, int(d[k])


# ---------------------------------------------------------------------------- CRC

def crc_ccitt(bits: Sequence[int]) -> int:
    """CRC-CCITT (x^16 + x^12 + x^5 + 1), initial 0, inverted, of a bit sequence."""
    reg = 0
    for b in bits:
        fb = ((reg >> 15) & 1) ^ (b & 1)
        reg = (reg << 1) & 0xFFFF
        if fb:
            reg ^= 0x1021
    return reg ^ 0xFFFF


# ---------------------------------------------------------------------------- 1/2-rate trellis

# Constellation point for (state = previous input dibit, input dibit), and the dibit pair
# (4 bits, first dibit high) each constellation point is sent as.
TRELLIS_STATE = ((0, 15, 12, 3), (4, 11, 8, 7), (13, 2, 1, 14), (9, 6, 5, 10))
CONSTELLATION = (0x2, 0xE, 0x7, 0xF, 0xA, 0x6, 0xB, 0x3, 0xD, 0x5, 0x8, 0x0, 0x1, 0x9, 0x4, 0xC)
_OUT = np.array([[CONSTELLATION[TRELLIS_STATE[s][i]] for i in range(4)] for s in range(4)], np.int64)
_POP4 = np.array([bin(i).count("1") for i in range(16)], np.int64)


def _interleave_order() -> list[int]:
    """Where each of the 49 4-bit trellis symbols of a 98-dibit block is sent.

    The block is written in four columns of 13, 12, 12 and 12 symbols and read row by
    row: trellis symbol j is sent at position POSITION[j] = 0, 13, 25, 37, 1, 14, ...
    """
    order = []
    for j in range(13):
        for k in range(4):
            if k == 0:
                order.append(j)
            elif j < 12:
                order.append(13 + 12 * (k - 1) + j)
    return order


POSITION = _interleave_order()


def trellis_encode(dibits_in: Sequence[int]) -> list[int]:
    """48 data dibits -> 98 dibits (with the flushing 0 and the interleaving)."""
    syms, st = [], 0
    for d in list(dibits_in) + [0]:
        syms.append(int(_OUT[st][d]))
        st = d
    tx = [0] * 49
    for j, p in enumerate(POSITION):
        tx[p] = syms[j]
    out = []
    for s in tx:
        out += [s >> 2, s & 3]
    return out


def trellis_decode(dibits98: Sequence[int]) -> tuple[list[int], int]:
    """98 received dibits -> (48 data dibits, path metric = bit errors corrected). Viterbi."""
    rx = np.zeros(49, np.int64)
    d = list(dibits98)
    for j, p in enumerate(POSITION):
        rx[j] = (int(d[2 * p]) << 2) | int(d[2 * p + 1])
    INF = 1 << 30
    metric = np.array([0, INF, INF, INF], np.int64)
    back = np.zeros((49, 4), np.int64)
    for t in range(49):
        cost = metric[:, None] + _POP4[_OUT ^ rx[t]]      # [prev state, input]
        prev = np.argmin(cost, axis=0)
        metric = cost[prev, np.arange(4)]
        back[t] = prev
    st = 0                                  # the flushing dibit ends in state 0
    out = []
    for t in range(48, -1, -1):
        out.append(st)
        st = int(back[t][st])
    out.reverse()
    return out[:48], int(metric[0])


# ---------------------------------------------------------------------------- frames

def strip_status(dibits: Sequence[int], start_index: int) -> list[int]:
    """Remove the status symbols; dibits[0] is frame dibit number start_index (0 = sync's first)."""
    return [d for k, d in enumerate(dibits, start_index) if (k + 1) % STATUS_PERIOD]


def frame_dibits(n_data: int, start_index: int = 56) -> int:
    """How many raw dibits hold n_data data dibits starting at frame position start_index."""
    k, got = start_index, 0
    while got < n_data:
        if (k + 1) % STATUS_PERIOD:
            got += 1
        k += 1
    return k - start_index


def bits_of_dibits(dibits: Sequence[int]) -> list[int]:
    out = []
    for d in dibits:
        out += [(d >> 1) & 1, d & 1]
    return out


def value(bits: Sequence[int]) -> int:
    v = 0
    for b in bits:
        v = (v << 1) | (int(b) & 1)
    return v


def decode_tsbk(dibits98: Sequence[int]) -> Optional[bytes]:
    """12 bytes of a TSBK (with its CRC checked), or None."""
    data, _ = trellis_decode(dibits98)
    bits = bits_of_dibits(data)
    if crc_ccitt(bits[:80]) != value(bits[80:96]):
        return None
    return bytes(value(bits[i:i + 8]) for i in range(0, 96, 8))


def encode_tsbk(tsbk10: bytes) -> list[int]:
    """10 bytes of a TSBK (without CRC) -> 98 dibits (test signals)."""
    bits = []
    for b in tsbk10:
        bits += [(b >> (7 - i)) & 1 for i in range(8)]
    c = crc_ccitt(bits)
    bits += [(c >> (15 - i)) & 1 for i in range(16)]
    dib = [(bits[i] << 1) | bits[i + 1] for i in range(0, 96, 2)]
    return trellis_encode(dib)


def insert_status(data: Sequence[int], start_index: int, status: int = 2) -> list[int]:
    out, k = [], start_index
    for d in data:
        while (k + 1) % STATUS_PERIOD == 0:
            out.append(status)
            k += 1
        out.append(d)
        k += 1
    return out


def tsdu_dibits(nac: int, blocks: Sequence[bytes]) -> list[int]:
    """A whole TSDU frame (sync, NID, TSBKs with the last-block flag set on the last)."""
    nid = nid_encode(nac, DUID_TSDU)
    nid_d = [(nid >> (62 - 2 * i)) & 3 for i in range(32)]
    data = []
    for i, b in enumerate(blocks):
        b = bytes([(b[0] & 0x7F) | (0x80 if i == len(blocks) - 1 else 0)]) + bytes(b[1:10])
        data += encode_tsbk(b)
    body = insert_status(nid_d + data, 24)
    return list(SYNC_DIBITS) + body + [0] * ((-(24 + len(body))) % 4)


# ---------------------------------------------------------------------------- voice-frame metadata
# An LDU carries, after the NID: 9 IMBE voice frames of 144 bits, and between voice frames 2..8 six
# 40-bit blocks of 4 Hamming (10,6,3) hex words (LDU1: link control, LDU2: encryption sync), then 32
# bits of low-speed data before the last voice frame. The HDU is 36 Golay (18,6,8) hex words.

LDU_DATA = 784                       # data dibits after the NID (1568 bits)
HDU_DATA = 324                       # (648 bits)
LDU_HEX_AT = (288, 472, 656, 840, 1024, 1208)
MAX_RS_ERRORS = {"hdu": 3, "lc": 3, "ess": 2}      # fewer than the codes can fix: no chance decodes


def ldu_hex_words(bits: Sequence[int]) -> list[int]:
    """The 24 hex words of an LDU (6 data bits of each Hamming word, in the order sent)."""
    out = []
    for at in LDU_HEX_AT:
        for w in range(4):
            out.append(value(bits[at + 10 * w:at + 10 * w + 6]))
    return out


def ldu1_lc(bits: Sequence[int]) -> Optional[bytes]:
    """The 9-byte link control of an LDU1, or None."""
    from .fec import RS_LC, decode_rs, words_to_bits
    data = decode_rs(RS_LC, ldu_hex_words(bits), MAX_RS_ERRORS["lc"])
    return None if data is None else words_to_bits(data).to_bytes(9, "big")


def ldu2_ess(bits: Sequence[int]) -> Optional[dict]:
    """The encryption sync of an LDU2: message indicator, algorithm and key IDs."""
    from .fec import RS_ESS, decode_rs, words_to_bits
    data = decode_rs(RS_ESS, ldu_hex_words(bits), MAX_RS_ERRORS["ess"])
    if data is None:
        return None
    v = words_to_bits(data)                         # 96 bits: MI (72), ALGID (8), KID (16)
    return {"mi": v >> 24, "algid": (v >> 16) & 0xFF, "kid": v & 0xFFFF}


def hdu_fields(bits: Sequence[int]) -> Optional[dict]:
    """The header: message indicator, MFID, algorithm, key and talkgroup IDs."""
    from .fec import RS_HDU, decode_rs, words_to_bits
    from .messages import golay24_decode
    words = []
    for i in range(36):
        r = golay24_decode(value(bits[18 * i:18 * i + 18]))       # Golay (24,12) with 6 leading zeros
        if r is None or r[0] >> 6:
            words.append(0)                         # left to the Reed-Solomon code
        else:
            words.append(r[0])
    data = decode_rs(RS_HDU, words, MAX_RS_ERRORS["hdu"])
    if data is None:
        return None
    v = words_to_bits(data)                         # 120 bits: MI 72, MFID 8, ALGID 8, KID 16, TGID 16
    return {"mi": v >> 48, "mfid": (v >> 40) & 0xFF, "algid": (v >> 32) & 0xFF, "kid": (v >> 16) & 0xFFFF,
            "talkgroup": v & 0xFFFF}


def _words_bits(words: Sequence[int], width: int) -> list[int]:
    out = []
    for w in words:
        out += [(w >> (width - 1 - i)) & 1 for i in range(width)]
    return out


def ldu_dibits(nac: int, duid: int, hex_words: Sequence[int], voice_bit: int = 0) -> list[int]:
    """A whole LDU frame with these 24 hex words (already Reed-Solomon encoded) and silent voice (tests).
    The Hamming parity bits are left at 0: the receiver relies on the Reed-Solomon code."""
    bits = [voice_bit] * (2 * LDU_DATA)
    for i, at in enumerate(LDU_HEX_AT):
        for w in range(4):
            bits[at + 10 * w:at + 10 * w + 10] = _words_bits([hex_words[4 * i + w]], 6) + [0, 0, 0, 0]
    return _frame_of(nac, duid, bits)


def hdu_dibits(nac: int, hex_words36: Sequence[int]) -> list[int]:
    """A whole HDU frame with these 36 hex words (Reed-Solomon encoded) (tests)."""
    from .messages import golay24_encode
    bits = []
    for w in hex_words36:
        bits += _words_bits([golay24_encode(w & 0x3F) & 0x3FFFF], 18)
    return _frame_of(nac, DUID_HDU, bits)


def _frame_of(nac: int, duid: int, bits: Sequence[int]) -> list[int]:
    nid = nid_encode(nac, duid)
    nid_d = [(nid >> (62 - 2 * i)) & 3 for i in range(32)]
    data = [(bits[i] << 1) | bits[i + 1] for i in range(0, len(bits), 2)]
    body = insert_status(nid_d + data, 24)
    return list(SYNC_DIBITS) + body + [0] * ((-(24 + len(body))) % 4)


# ---------------------------------------------------------------------------- streaming receiver

TSBK_RAW = 101                          # raw dibits that always hold a TSBK's 98 (with status symbols)
TDULC_DATA = 144


class FrameReceiver:
    """Soft symbols in; calls on_frame(kind, info) for every frame decoded. Streaming.

    kinds: "nid" (every frame: nac, duid, errors), "tsbk" (12 bytes), "lc" (9 bytes, from a TDULC),
    "tdu" (end of a transmission), "voice" (an LDU or HDU), "data" (a PDU header block); and the metadata
    of voice frames: "ldu_lc" (9 bytes of link control, from an LDU1), "ess" (encryption sync: mi, algid,
    kid; from an LDU2) and "hdu" (mi, mfid, algid, kid, talkgroup).
    """

    def __init__(self, on_frame, expect_nac: Optional[int] = None):
        self.on_frame = on_frame
        self.expect_nac = expect_nac
        self._s = np.zeros(0, np.float32)
        self._pos = 0                       # stream index of _s[0]
        self._searched = 0                  # stream index up to which syncs were searched
        self.syncs = 0
        self.inverted = False
        self.last_sync = -1

    def push(self, soft: np.ndarray) -> None:
        if len(soft):
            self._s = np.concatenate((self._s, np.asarray(soft, np.float32)))
        while True:
            s = self._s
            start = max(0, self._searched - self._pos)
            if len(s) - start < 24 + 57 + 2:
                break
            seg = s[start:]
            num = np.correlate(seg, SYNC_LEVELS, "valid")
            den = np.sqrt(np.convolve(seg * seg, np.ones(24, np.float32), "valid")) * np.linalg.norm(SYNC_LEVELS)
            c = num / (den + 1e-9)
            usable = len(c) - 57                       # need the NID after the sync
            if usable <= 0:
                break
            hits = np.nonzero(np.abs(c[:usable]) > 0.82)[0]
            if not len(hits):
                self._searched = self._pos + start + usable
                break
            h = int(hits[0])
            # The best peak among neighbours.
            k = h + int(np.argmax(np.abs(c[h:h + 3])))
            at = start + k
            sign = 1.0 if c[k] > 0 else -1.0
            done = self._frame(at, sign)
            if done is None:                           # need more symbols for this frame
                self._searched = self._pos + at
                break
            self._searched = self._pos + at + max(24, done)
        # Keep a little history; drop what has been searched.
        drop = max(0, min(len(self._s) - 600, self._searched - self._pos - 30))
        if drop > 0:
            self._s = self._s[drop:]
            self._pos += drop

    def _dibits(self, a: int, n: int, sign: float) -> Optional[list[int]]:
        x = self._s[a:a + n]
        if len(x) < n:
            return None
        x = x * sign
        return [1 if v >= 2 else 0 if v >= 0 else 2 if v >= -2 else 3 for v in x]

    def _frame(self, at: int, sign: float) -> Optional[int]:
        """Decode the frame whose sync starts at buffer index `at`; returns dibits consumed or None."""
        raw = self._dibits(at + 24, 33, sign)
        if raw is None:
            return None
        nid = nid_decode(value(bits_of_dibits(strip_status(raw, 24)[:32])), self.expect_nac)
        if nid is None:
            return 24
        nac, duid, errs = nid
        self.syncs += 1
        self.inverted = sign < 0
        self.last_sync = self._pos + at
        if duid == DUID_TSDU:
            pos, k, blocks = at + 57, 57, []
            for _ in range(3):
                need = frame_dibits(98, k)
                blk = self._dibits(pos, need, sign)
                if blk is None:
                    return None                        # wait for the rest of the frame
                t = decode_tsbk(strip_status(blk, k))
                pos, k = pos + need, k + need
                blocks.append(t)
                if t is None or t[0] & 0x80:           # the last block (or one that didn't decode)
                    break
            self.on_frame("nid", {"nac": nac, "duid": duid, "errors": errs})
            for t in blocks:
                if t is not None:
                    self.on_frame("tsbk", {"nac": nac, "tsbk": t})
            return pos - at
        if duid == DUID_TDULC:
            need = frame_dibits(TDULC_DATA, 57)
            blk = self._dibits(at + 57, need, sign)
            if blk is None:
                return None
            self.on_frame("nid", {"nac": nac, "duid": duid, "errors": errs})
            bits = bits_of_dibits(strip_status(blk, 57))
            from .messages import golay24_words_to_lc
            lc = golay24_words_to_lc([value(bits[i:i + 24]) for i in range(0, 288, 24)])
            if lc is not None:
                self.on_frame("lc", {"nac": nac, "lc": lc[0]})
            self.on_frame("tdu", {"nac": nac})
            return 57 + need
        if duid in (DUID_LDU1, DUID_LDU2, DUID_HDU):
            need = frame_dibits(HDU_DATA if duid == DUID_HDU else LDU_DATA, 57)
            blk = self._dibits(at + 57, need, sign)
            if blk is None:
                return None                            # wait for the whole frame
            self.on_frame("nid", {"nac": nac, "duid": duid, "errors": errs})
            self.on_frame("voice", {"nac": nac, "duid": duid})
            bits = bits_of_dibits(strip_status(blk, 57))
            if duid == DUID_LDU1:
                lc = ldu1_lc(bits)
                if lc is not None:
                    self.on_frame("ldu_lc", {"nac": nac, "lc": lc})
            elif duid == DUID_LDU2:
                ess = ldu2_ess(bits)
                if ess is not None:
                    self.on_frame("ess", {"nac": nac, **ess})
            else:
                hdu = hdu_fields(bits)
                if hdu is not None:
                    self.on_frame("hdu", {"nac": nac, **hdu})
            return 57 + need
        self.on_frame("nid", {"nac": nac, "duid": duid, "errors": errs})
        if duid == DUID_TDU:
            self.on_frame("tdu", {"nac": nac})
        return 57
