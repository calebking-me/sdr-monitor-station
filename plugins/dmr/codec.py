"""DMR (ETSI TS 102 361-1) air-interface coding: everything a receiver needs except the vocoder.

Bits are numbered from 0 in transmission order. A burst is 264 bits (132
4FSK symbols, 27.5 ms) and, on a repeater's output, is preceded by a 24-bit
CACH. Burst layout: bits 0-97 info, 98-107 slot type (or voice), 108-155 sync
or EMB + embedded signalling, 156-165 slot type (or voice), 166-263 info.

Implemented from the standard; the codes are generated from their
polynomials and parity equations, so there are no copied tables.
"""

from __future__ import annotations

from typing import Optional, Sequence

import numpy as np

# 48-bit synchronisation patterns.
SYNC = {
    "bs_voice": 0x755FD7DF75F7, "bs_data": 0xDFF57D75DF5D,
    "ms_voice": 0x7F7D5DD57DFD, "ms_data": 0xD5D7F77FD757,
    "ts1_voice": 0x5D577F7757FF, "ts1_data": 0xF7FDD5DDFD55,
    "ts2_voice": 0x7DFFD5F55D5F, "ts2_data": 0xD7557F5FF7F5,
}

# Data types (slot type field).
DT_PI_HEADER, DT_VOICE_LC_HEADER, DT_TERMINATOR, DT_CSBK = 0, 1, 2, 3
DT_DATA_HEADER, DT_IDLE = 6, 9
DATA_TYPE_NAMES = {0: "PI header", 1: "voice header", 2: "terminator", 3: "CSBK", 4: "MBC header",
                   5: "MBC continuation", 6: "data header", 7: "rate 1/2 data", 8: "rate 3/4 data",
                   9: "idle", 10: "rate 1 data"}
FLCO_GROUP, FLCO_PRIVATE = 0, 3
# Talker alias (the operator's name/callsign, sent as text in the voice superframe's embedded LC)
# and GPS, ETSI TS 102 361-2. A header plus up to three continuation blocks.
FLCO_TA_HEADER, FLCO_TA_B1, FLCO_TA_B2, FLCO_TA_B3, FLCO_GPS = 4, 5, 6, 7, 8
TA_FLCOS = (FLCO_TA_HEADER, FLCO_TA_B1, FLCO_TA_B2, FLCO_TA_B3)
TA_FORMATS = {0: "7-bit", 1: "8-bit", 2: "UTF-8", 3: "UTF-16BE"}
HEADER_MASK = bytes((0x96, 0x96, 0x96))
TERMINATOR_MASK = bytes((0x99, 0x99, 0x99))

# 4FSK: dibit -> symbol (+3 = +1944 Hz, +1 = +648 Hz, -1 = -648 Hz, -3 = -1944 Hz).
DIBIT_SYMBOL = {0b01: 3, 0b00: 1, 0b10: -1, 0b11: -3}
SYMBOL_DIBIT = {v: k for k, v in DIBIT_SYMBOL.items()}
SYMBOL_RATE = 4800
DEVIATION_PER_UNIT = 648.0        # Hz per symbol unit


def bits_of(value: int, n: int) -> list[int]:
    return [(value >> (n - 1 - i)) & 1 for i in range(n)]


def value_of(bits: Sequence[int]) -> int:
    v = 0
    for b in bits:
        v = (v << 1) | (b & 1)
    return v


def bits_to_symbols(bits: Sequence[int]) -> list[int]:
    return [DIBIT_SYMBOL[(bits[i] << 1) | bits[i + 1]] for i in range(0, len(bits), 2)]


def symbols_to_bits(symbols: Sequence[int]) -> list[int]:
    out = []
    for s in symbols:
        d = SYMBOL_DIBIT[s]
        out += [d >> 1, d & 1]
    return out


def sync_symbols(name: str) -> np.ndarray:
    return np.array(bits_to_symbols(bits_of(SYNC[name], 48)), dtype=np.float64)


# ---------------------------------------------------------------------------- cyclic codes

def _poly_mod(value: int, nbits: int, gen: int, deg: int) -> int:
    for i in range(nbits - 1, deg - 1, -1):
        if value >> i & 1:
            value ^= gen << (i - deg)
    return value & ((1 << deg) - 1)


def _error_table(nbits: int, gen: int, deg: int, max_errors: int) -> dict[int, int]:
    table: dict[int, int] = {}
    positions = range(nbits)
    patterns = [1 << i for i in positions]
    if max_errors >= 2:
        patterns += [(1 << i) | (1 << j) for i in positions for j in positions if j > i]
    if max_errors >= 3:
        patterns += [(1 << i) | (1 << j) | (1 << k) for i in positions for j in positions if j > i
                     for k in positions if k > j]
    for e in patterns:
        table.setdefault(_poly_mod(e, nbits, gen, deg), e)
    return table


GOLAY_POLY = 0xC75               # Golay(20,8) slot type: shortened Golay(23,12) + parity
QR_POLY = 0x139                  # QR(16,7,6) EMB
_GOLAY_ERRORS = _error_table(19, GOLAY_POLY, 11, 3)
_QR_ERRORS = _error_table(15, QR_POLY, 8, 2)


def golay2087_encode(data8: int) -> int:
    word = (data8 << 11) | _poly_mod(data8 << 11, 19, GOLAY_POLY, 11)
    return (word << 1) | (bin(word).count("1") & 1)


def golay2087_decode(word20: int) -> Optional[int]:
    """The 8 data bits (colour code << 4 | data type), or None if uncorrectable."""
    word = word20 >> 1
    s = _poly_mod(word, 19, GOLAY_POLY, 11)
    if s:
        e = _GOLAY_ERRORS.get(s)
        if e is None:
            return None
        word ^= e
    return word >> 11


def qr1676_encode(data7: int) -> int:
    word = (data7 << 8) | _poly_mod(data7 << 8, 15, QR_POLY, 8)
    return (word << 1) | (bin(word).count("1") & 1)


def qr1676_decode(word16: int) -> Optional[int]:
    """The 7 EMB bits (colour code << 3 | PI << 2 | LCSS), or None."""
    word = word16 >> 1
    s = _poly_mod(word, 15, QR_POLY, 8)
    if s:
        e = _QR_ERRORS.get(s)
        if e is None:
            return None
        word ^= e
    return word >> 8


# ---------------------------------------------------------------------------- Hamming codes

# Row code of BPTC(196,96): Hamming(15,11,3); data d0..d10, parity at 11..14.
H15_11 = ((0, 1, 2, 3, 5, 7, 8), (1, 2, 3, 4, 6, 8, 9), (2, 3, 4, 5, 7, 9, 10), (0, 1, 2, 4, 6, 7, 10))
# Column code of BPTC(196,96): Hamming(13,9,3); data d0..d8, parity at 9..12.
H13_9 = ((0, 1, 3, 5, 6), (0, 1, 2, 4, 6, 7), (0, 1, 2, 3, 5, 7, 8), (0, 2, 4, 5, 8))
# Embedded LC rows: Hamming(16,11,4); data d0..d10, check bits at 11..15.
H16_11 = ((0, 1, 2, 3, 5, 7, 8), (1, 2, 3, 4, 6, 8, 9), (2, 3, 4, 5, 7, 9, 10), (0, 1, 2, 4, 6, 7, 10),
          (0, 2, 5, 6, 8, 9, 10))


def _hamming_parity(data: Sequence[int], eqs) -> list[int]:
    return [sum(data[i] for i in eq) & 1 for eq in eqs]


def _syndrome_map(ndata: int, eqs) -> dict[int, int]:
    """Syndrome -> position of the single bit error (data or parity)."""
    m = {}
    for pos in range(ndata):
        s = sum(1 << k for k, eq in enumerate(eqs) if pos in eq)
        m[s] = pos
    for k in range(len(eqs)):
        m[1 << k] = ndata + k
    return m


_SYN15 = _syndrome_map(11, H15_11)
_SYN13 = _syndrome_map(9, H13_9)
_SYN16 = _syndrome_map(11, H16_11)


def _hamming_fix(word: list[int], ndata: int, eqs, syn_map) -> Optional[bool]:
    """Correct one error in place. True if fixed, False if clean, None if uncorrectable."""
    calc = _hamming_parity(word[:ndata], eqs)
    s = sum(1 << k for k in range(len(eqs)) if calc[k] != word[ndata + k])
    if not s:
        return False
    pos = syn_map.get(s)
    if pos is None:
        return None
    word[pos] ^= 1
    return True


# ---------------------------------------------------------------------------- BPTC(196,96)

INFO_POSITIONS = [i for r, (lo, hi) in enumerate([(4, 11)] + [(16 + 15 * k, 26 + 15 * k) for k in range(8)])
                  for i in range(lo, hi + 1)]
assert len(INFO_POSITIONS) == 96


def bptc_encode(info: Sequence[int]) -> list[int]:
    """96 info bits -> 196 interleaved bits (raw, in transmission order)."""
    m = [0] * 196
    for pos, b in zip(INFO_POSITIONS, info):
        m[pos] = b & 1
    for r in range(9):                                   # row parity, Hamming(15,11)
        base = 1 + 15 * r
        row = m[base:base + 11]
        m[base + 11:base + 15] = _hamming_parity(row, H15_11)
    for c in range(15):                                  # column parity, Hamming(13,9)
        col = [m[1 + 15 * r + c] for r in range(9)]
        for k, p in enumerate(_hamming_parity(col, H13_9)):
            m[1 + 15 * (9 + k) + c] = p
    raw = [0] * 196
    for a in range(196):
        raw[(a * 181) % 196] = m[a]
    return raw


def bptc_decode(raw: Sequence[int]) -> tuple[Optional[list[int]], int]:
    """196 raw bits -> (96 info bits or None if the code check fails, bits corrected)."""
    m = [raw[(a * 181) % 196] for a in range(196)]
    fixed = 0
    for _ in range(5):
        changed = False
        for c in range(15):
            idx = [1 + 15 * r + c for r in range(13)]
            col = [m[i] for i in idx]
            res = _hamming_fix(col, 9, H13_9, _SYN13)
            if res:
                for i, v in zip(idx, col):
                    m[i] = v
                fixed += 1
                changed = True
        for r in range(9):
            base = 1 + 15 * r
            row = m[base:base + 15]
            res = _hamming_fix(row, 11, H15_11, _SYN15)
            if res:
                m[base:base + 15] = row
                fixed += 1
                changed = True
        if not changed:
            break
    for r in range(9):                                   # still inconsistent: give up
        base = 1 + 15 * r
        if _hamming_parity(m[base:base + 11], H15_11) != m[base + 11:base + 15]:
            return None, fixed
    return [m[i] for i in INFO_POSITIONS], fixed


def burst_info_bits(burst: Sequence[int]) -> list[int]:
    """The 196 BPTC bits of a data burst (bits 0-97 and 166-263)."""
    return list(burst[0:98]) + list(burst[166:264])


def slot_type_bits(burst: Sequence[int]) -> int:
    return value_of(list(burst[98:108]) + list(burst[156:166]))


# ---------------------------------------------------------------------------- RS(12,9)

def _gf_tables():
    exp = [0] * 512
    log = [0] * 256
    x = 1
    for i in range(255):
        exp[i] = x
        log[x] = i
        x <<= 1
        if x & 0x100:
            x ^= 0x11D
    for i in range(255, 512):
        exp[i] = exp[i - 255]
    return exp, log


_EXP, _LOG = _gf_tables()


def _gmul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _EXP[_LOG[a] + _LOG[b]]


def rs129_parity(msg: bytes) -> bytes:
    """3 parity bytes for 9 message bytes; g(x) = x^3 + 0x0E x^2 + 0x38 x + 0x40 over GF(2^8)/0x11D."""
    p2 = p1 = p0 = 0
    for byte in msg[:9]:
        fb = byte ^ p2
        p2 = p1 ^ _gmul(0x0E, fb)
        p1 = p0 ^ _gmul(0x38, fb)
        p0 = _gmul(0x40, fb)
    return bytes((p2, p1, p0))


def bits_to_bytes(bits: Sequence[int]) -> bytes:
    return bytes(value_of(bits[i:i + 8]) for i in range(0, len(bits), 8))


def bytes_to_bits(data: bytes) -> list[int]:
    out = []
    for b in data:
        out += bits_of(b, 8)
    return out


def full_lc_check(info96: Sequence[int], mask: bytes) -> Optional[bytes]:
    """The 9 LC bytes of a voice header / terminator if the RS(12,9) check (with its mask) passes."""
    data = bits_to_bytes(info96)
    parity = bytes(a ^ b for a, b in zip(data[9:12], mask))
    return data[:9] if rs129_parity(data[:9]) == parity else None


def full_lc_encode(lc: bytes, mask: bytes) -> list[int]:
    parity = bytes(a ^ b for a, b in zip(rs129_parity(lc), mask))
    return bytes_to_bits(bytes(lc[:9]) + parity)


# ---------------------------------------------------------------------------- CSBK (control signalling)
# ETSI TS 102 361-2 / -4: a CSBK is 10 bytes (LB, PF, CSBKO, FID, 8 data bytes) plus a CRC-CCITT
# masked with A5A5, sent BPTC(196,96)-coded in a data burst of type CSBK.
CSBK_CRC_MASK = 0xA5A5
CSBKO_PV_GRANT, CSBKO_TV_GRANT, CSBKO_BTV_GRANT, CSBKO_PD_GRANT, CSBKO_TD_GRANT = 48, 49, 50, 51, 52
GRANT_NAMES = {CSBKO_PV_GRANT: "private voice", CSBKO_TV_GRANT: "talkgroup voice",
               CSBKO_BTV_GRANT: "broadcast voice", CSBKO_PD_GRANT: "private data", CSBKO_TD_GRANT: "talkgroup data"}
FID_MOTOROLA = 0x10           # Capacity Plus / Connect Plus (proprietary; only recognised, not decoded)


def crc_ccitt(data: bytes) -> int:
    """CRC-CCITT (x^16 + x^12 + x^5 + 1), initial value 0, inverted (DMR CSBK / data header CRC)."""
    crc = 0
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc ^ 0xFFFF


def csbk_encode(csbk10: bytes) -> list[int]:
    crc = crc_ccitt(csbk10) ^ CSBK_CRC_MASK
    return bytes_to_bits(bytes(csbk10[:10]) + crc.to_bytes(2, "big"))


def csbk_check(info96: Sequence[int]) -> Optional[bytes]:
    data = bits_to_bytes(info96)
    if (crc_ccitt(data[:10]) ^ CSBK_CRC_MASK) != int.from_bytes(data[10:12], "big"):
        return None
    return data[:10]


def make_grant(lpcn: int, lsn: int, target: int, source: int, opcode: int = CSBKO_TV_GRANT,
               emergency: bool = False) -> bytes:
    """A Tier III channel grant: logical physical channel number (12 bits), logical slot (0/1)."""
    word = ((lpcn & 0xFFF) << 4) | ((lsn & 1) << 3) | (int(emergency) << 1)
    return bytes((0x80 | (opcode & 0x3F), 0)) + word.to_bytes(2, "big") + (target & 0xFFFFFF).to_bytes(3, "big") \
        + (source & 0xFFFFFF).to_bytes(3, "big")


def parse_csbk(c: bytes) -> dict:
    opcode, fid = c[0] & 0x3F, c[1]
    out = {"csbk": opcode, "fid": fid, "last": bool(c[0] & 0x80)}
    if fid == 0 and opcode in GRANT_NAMES:
        word = int.from_bytes(c[2:4], "big")
        out.update(grant=GRANT_NAMES[opcode], group=opcode in (CSBKO_TV_GRANT, CSBKO_BTV_GRANT, CSBKO_TD_GRANT),
                   lpcn=word >> 4, lsn=(word >> 3) & 1, emergency=bool(word & 2),
                   dst=int.from_bytes(c[4:7], "big"), src=int.from_bytes(c[7:10], "big"))
    elif fid == FID_MOTOROLA:
        out["vendor"] = "Motorola (Capacity Plus / Connect Plus)"
    return out


# ---------------------------------------------------------------------------- link control

def make_lc(dst: int, src: int, group: bool = True, fid: int = 0, options: int = 0) -> bytes:
    flco = FLCO_GROUP if group else FLCO_PRIVATE
    return bytes((flco & 0x3F, fid & 0xFF, options & 0xFF)) + (dst & 0xFFFFFF).to_bytes(3, "big") + \
        (src & 0xFFFFFF).to_bytes(3, "big")


def parse_lc(lc: bytes) -> Optional[dict]:
    flco = lc[0] & 0x3F
    if flco in (FLCO_GROUP, FLCO_PRIVATE):
        return {"group": flco == FLCO_GROUP, "fid": lc[1], "options": lc[2],
                "dst": int.from_bytes(lc[3:6], "big"), "src": int.from_bytes(lc[6:9], "big")}
    if flco in TA_FLCOS:
        return {"ta": flco, "raw": bytes(lc[:9])}      # a talker-alias fragment; assembled by the caller
    if flco == FLCO_GPS:
        return {"gps": True, "raw": bytes(lc[:9])}
    return None


# ---------------------------------------------------------------------------- talker alias

def talker_alias_lcs(text: str, fmt: int = 1) -> list[bytes]:
    """The embedded-LC fragments (header + up to 3 blocks) that carry a talker alias string."""
    if fmt == 3:
        data = text.encode("utf-16-be")
    elif fmt == 2:
        data = text.encode("utf-8")
    else:
        data = text.encode("latin-1", "replace")
    length = len(text)
    header = bytes((FLCO_TA_HEADER, ((fmt & 3) << 6) | (length & 0x3F))) + data[:7].ljust(7, b"\x00")
    out = [header]
    rest = data[7:]
    for i, flco in enumerate((FLCO_TA_B1, FLCO_TA_B2, FLCO_TA_B3)):
        chunk = rest[i * 8:(i + 1) * 8]
        if not chunk:
            break
        out.append(bytes((flco,)) + chunk.ljust(8, b"\x00"))
    return out


def assemble_talker_alias(fragments: dict) -> Optional[dict]:
    """Decode the alias text from collected fragments ({flco: 9-byte LC}); needs at least the header."""
    header = fragments.get(FLCO_TA_HEADER)
    if header is None:
        return None
    fmt = (header[1] >> 6) & 3
    length = header[1] & 0x3F
    data = bytearray(header[2:9])
    for flco in (FLCO_TA_B1, FLCO_TA_B2, FLCO_TA_B3):
        if flco in fragments:
            data += fragments[flco][1:9]
    try:
        if fmt == 3:
            text = bytes(data[:length * 2]).decode("utf-16-be", "replace")
        elif fmt == 2:
            text = bytes(data).decode("utf-8", "replace")[:length]
        elif fmt == 1:
            text = bytes(data[:length]).decode("latin-1", "replace")
        else:                                           # 7-bit packed: unpack MSB-first
            bits = [b for byte in data for b in bits_of(byte, 8)]
            text = "".join(chr(value_of(bits[i:i + 7])) for i in range(0, len(bits) - 6, 7))[:length]
    except (UnicodeDecodeError, ValueError):
        return None
    text = "".join(ch for ch in text if ch.isprintable()).strip()
    return {"text": text, "format": TA_FORMATS.get(fmt, "?"), "length": length} if text else None


# ---------------------------------------------------------------------------- embedded LC

def embedded_lc_encode(lc: bytes) -> list[list[int]]:
    """Four 32-bit fragments (for voice bursts B-E) carrying a 9-byte LC."""
    bits = bytes_to_bits(lc[:9])
    crc = sum(lc[:9]) % 31
    m = [[0] * 16 for _ in range(8)]
    m[0][:11] = bits[0:11]
    m[1][:11] = bits[11:22]
    for r in range(2, 7):
        m[r][:10] = bits[22 + 10 * (r - 2):32 + 10 * (r - 2)]
        m[r][10] = (crc >> (4 - (r - 2))) & 1
    for r in range(7):
        m[r][11:16] = _hamming_parity(m[r][:11], H16_11)
    for c in range(16):
        m[7][c] = sum(m[r][c] for r in range(7)) & 1
    stream = [m[t % 8][t // 8] for t in range(128)]
    return [stream[32 * k:32 * k + 32] for k in range(4)]


def embedded_lc_decode(fragments: Sequence[Sequence[int]]) -> Optional[bytes]:
    """The 9 LC bytes from four 32-bit fragments (first, continuation x2, last), or None."""
    stream = [b for f in fragments for b in f]
    if len(stream) != 128:
        return None
    m = [[0] * 16 for _ in range(8)]
    for t, b in enumerate(stream):
        m[t % 8][t // 8] = b
    for r in range(7):
        if _hamming_fix(m[r], 11, H16_11, _SYN16) is None:
            return None
    # Column parity (row 7): one failing column is an error in row 7 itself; more mean errors the
    # row codes couldn't correct.
    if sum(sum(m[r][c] for r in range(8)) & 1 for c in range(16)) > 1:
        return None
    bits = m[0][:11] + m[1][:11] + [b for r in range(2, 7) for b in m[r][:10]]
    lc = bits_to_bytes(bits)
    crc = value_of([m[r][10] for r in range(2, 7)])
    return lc if sum(lc) % 31 == crc else None


# ---------------------------------------------------------------------------- CACH / EMB

TACT_POSITIONS = (0, 4, 8, 12, 14, 18, 22)      # AT, TC, LCSS1, LCSS0, H0, H1, H2 within the 24-bit CACH


def tact_encode(at: int, tc: int, lcss: int) -> list[int]:
    ls1, ls0 = (lcss >> 1) & 1, lcss & 1
    return [at, tc, ls1, ls0, at ^ tc ^ ls1, tc ^ ls1 ^ ls0, at ^ tc ^ ls0]


def tact_decode(cach: Sequence[int]) -> Optional[tuple[int, int, int]]:
    """(AT, TC, LCSS) from a 24-bit CACH, correcting one bit; None if hopeless."""
    got = [cach[p] for p in TACT_POSITIONS]
    best, dist = None, 8
    for v in range(16):
        cand = tact_encode(v >> 3 & 1, v >> 2 & 1, v & 3)
        d = sum(a != b for a, b in zip(cand, got))
        if d < dist:
            best, dist = cand, d
    if best is None or dist > 1:
        return None
    return best[0], best[1], (best[2] << 1) | best[3]


def cach_encode(tc: int, at: int = 1, lcss: int = 0) -> list[int]:
    cach = [0] * 24
    for p, b in zip(TACT_POSITIONS, tact_encode(at, tc, lcss)):
        cach[p] = b
    return cach


def emb_bits(burst: Sequence[int]) -> int:
    return value_of(list(burst[108:116]) + list(burst[148:156]))


def embedded_fragment(burst: Sequence[int]) -> list[int]:
    return list(burst[116:148])


# ---------------------------------------------------------------------------- test transmitter

def data_burst(cc: int, data_type: int, info96: Sequence[int], sync: str) -> list[int]:
    raw = bptc_encode(info96)
    st = bits_of(golay2087_encode(((cc & 0xF) << 4) | (data_type & 0xF)), 20)
    return raw[:98] + st[:10] + bits_of(SYNC[sync], 48) + st[10:] + raw[98:]


def voice_burst(voice216: Sequence[int], middle48: Sequence[int]) -> list[int]:
    return list(voice216[:108]) + list(middle48) + list(voice216[108:])


def voice_call_bursts(cc: int, dst: int, src: int, group: bool = True, superframes: int = 2,
                      bs: bool = True, seed: int = 0, talker_alias: str = "",
                      ta_format: int = 1, options: int = 0) -> list[list[int]]:
    """The bursts of one voice call on one slot: headers, superframes A-F, terminator.

    bs=False gives a mobile-station (direct-mode / simplex) call. A talker_alias is sent in the
    embedded link control of the superframes after the standard LC (as a radio would). `options`
    sets the LC options byte (bit 0x40 = encrypted, 0x80 = emergency).
    """
    rng = np.random.default_rng(seed)
    lc = make_lc(dst, src, group, options=options)
    data_sync = "bs_data" if bs else "ms_data"
    voice_sync = "bs_voice" if bs else "ms_voice"
    out = [data_burst(cc, DT_VOICE_LC_HEADER, full_lc_encode(lc, HEADER_MASK), data_sync) for _ in range(2)]
    embedded = [lc] + (talker_alias_lcs(talker_alias, ta_format) if talker_alias else [])
    superframes = max(superframes, len(embedded))
    for si in range(superframes):
        frags = embedded_lc_encode(embedded[si % len(embedded)])
        for f in range(6):
            voice = rng.integers(0, 2, 216).tolist()
            if f == 0:
                middle = bits_of(SYNC[voice_sync], 48)
            else:
                lcss = {1: 1, 2: 3, 3: 3, 4: 2}.get(f, 0)
                emb = bits_of(qr1676_encode(((cc & 0xF) << 3) | lcss), 16)
                payload = frags[f - 1] if f <= 4 else [0] * 32
                middle = emb[:8] + payload + emb[8:]
            out.append(voice_burst(voice, middle))
    out.append(data_burst(cc, DT_TERMINATOR, full_lc_encode(lc, TERMINATOR_MASK), data_sync))
    return out


def idle_burst(cc: int, bs: bool = True) -> list[int]:
    return data_burst(cc, DT_IDLE, [1, 0] * 48, "bs_data" if bs else "ms_data")


def direct_symbols(bursts: list[list[int]]) -> list[int]:
    """A mobile station's simplex (direct-mode) output: one slot of the 2-slot TDMA frame used (bursts
    60 ms apart), the other left empty. No CACH and MS sync patterns, as a radio sends in direct mode."""
    syms: list[int] = []
    for burst in bursts:
        syms += [0] * 12 + bits_to_symbols(burst) + [0] * 144    # guard + burst + the empty slot
    return syms


def repeater_symbols(slot1: list[list[int]], slot2: list[list[int]], cc: int) -> list[int]:
    """A repeater's continuous output: CACH + burst, alternating TS1 / TS2 (idle bursts fill gaps)."""
    n = max(len(slot1), len(slot2))
    syms: list[int] = []
    for i in range(n):
        for tc, bursts in ((0, slot1), (1, slot2)):
            burst = bursts[i] if i < len(bursts) else idle_burst(cc)
            syms += bits_to_symbols(cach_encode(tc) + burst)
    return syms


def rrc_taps(alpha: float = 0.2, sps: int = 10, span: int = 8) -> np.ndarray:
    t = (np.arange(span * sps + 1) - span * sps / 2) / sps
    h = np.empty_like(t)
    for i, x in enumerate(t):
        if abs(x) < 1e-12:
            h[i] = 1 - alpha + 4 * alpha / np.pi
        elif abs(abs(x) - 1 / (4 * alpha)) < 1e-9:
            h[i] = alpha / np.sqrt(2) * ((1 + 2 / np.pi) * np.sin(np.pi / (4 * alpha))
                                         + (1 - 2 / np.pi) * np.cos(np.pi / (4 * alpha)))
        else:
            h[i] = (np.sin(np.pi * x * (1 - alpha)) + 4 * alpha * x * np.cos(np.pi * x * (1 + alpha))) / \
                (np.pi * x * (1 - (4 * alpha * x) ** 2))
    return h / np.sum(h)


def fsk4_deviation(symbols: Sequence[int], rate: int = 48_000) -> np.ndarray:
    """Frequency deviation in Hz for a symbol stream (RRC-shaped 4FSK, as DMR radios send it)."""
    sps = rate // SYMBOL_RATE
    x = np.zeros(len(symbols) * sps)
    x[::sps] = np.asarray(symbols, dtype=np.float64) * sps
    h = rrc_taps(sps=sps)
    y = np.convolve(x, h, mode="full")[len(h) // 2:len(h) // 2 + len(x)]
    return y * DEVIATION_PER_UNIT
