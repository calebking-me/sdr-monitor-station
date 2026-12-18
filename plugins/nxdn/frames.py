"""NXDN frame layer (NXDN Technical Specifications, Part 1-A, Common Air Interface): frame sync, LICH,
scrambling, and the coded channels: CAC (control channel), SACCH and FACCH1 (traffic channels).

A frame is 192 four-level symbols (384 bits): the 10-symbol frame sync word (FSW), the 8-symbol LICH
(link information channel), then 174 symbols (348 bits) of channel data, scrambled. NXDN48 sends
2400 symbols/s (6.25 kHz channels, 80 ms frames, Kenwood "NEXEDGE 4800"); NXDN96 4800 symbols/s
(12.5 kHz channels, 40 ms frames). The frame is the same for both.

The coded channels share one scheme: info bits + CRC + 4 tail bits, a rate 1/2 convolutional code
(constraint length 5), puncturing, then block interleaving:

    channel  info  CRC   coded  sent  interleaver
    SACCH    26    6     72     60    12 x 5
    FACCH1   80    12    192    144   16 x 9
    CAC      155   16    350    300   25 x 12

Every parameter of the scheme is in this module (CODE_G, PUNCTURE, INTERLEAVE, CRC_*, PN_*), so the
decoding can be checked and adjusted in one place.
"""

from __future__ import annotations

from typing import Callable, Optional, Sequence

import numpy as np

FSW = 0xCDF59
FSW_SYMBOLS = 10
LICH_SYMBOLS = 8
FRAME_SYMBOLS = 192
PAYLOAD_SYMBOLS = FRAME_SYMBOLS - FSW_SYMBOLS - LICH_SYMBOLS        # 174 symbols, 348 bits
# Everything after the sync word is scrambled, the LICH included (checked on an off-air NEXEDGE 4800
# control channel: only then does its LICH read "control channel, CAC, outbound").
SCRAMBLED_SYMBOLS = LICH_SYMBOLS + PAYLOAD_SYMBOLS                  # 182
DIBIT_LEVEL = {0: 1.0, 1: 3.0, 2: -1.0, 3: -3.0}
FSW_DIBITS = [(FSW >> (18 - 2 * i)) & 3 for i in range(FSW_SYMBOLS)]
FSW_LEVELS = np.array([DIBIT_LEVEL[d] for d in FSW_DIBITS], np.float32)

# LICH RF channel types and functional channel types.
RCCH, RTCH, RDCH, RTCH_C = 0, 1, 2, 3
RF_NAMES = {RCCH: "control channel", RTCH: "traffic channel", RDCH: "conventional", RTCH_C: "composite"}
FCT_CAC = 0                         # RCCH: outbound common access channel
FCT_SACCH_NS, FCT_UDCH, FCT_SACCH_SF, FCT_SACCH_IDLE = 0, 1, 2, 3          # RTCH / RDCH

# Convolutional code: generators of the two outputs, bit k = the input k bits ago (K = 5).
CODE_G = (0b11001, 0b10111)         # G1 = 1 + D^3 + D^4, G2 = 1 + D + D^2 + D^4
# Puncturing: of each group of coded bits, the positions sent (1) and deleted (0).
# CAC: checked off the air (a NEXEDGE 4800 control channel decodes with no errors and a good CRC): of every
# 7 pairs of coded bits, the second bit of pairs 2 and 6 is not sent. The traffic channels' patterns
# couldn't be checked yet: the receiver tries both likely ones (PUNCTURE_ALT) and the CRC decides.
PUNCTURE = {"sacch": (1, 1, 1, 0, 1, 1), "facch1": (1, 1, 1, 0),
            "cac": (1, 1, 1, 0, 1, 1, 1, 1, 1, 1, 1, 0, 1, 1)}
PUNCTURE_ALT = {"sacch": [(1, 0, 1, 1, 1, 1), (1, 1, 1, 1, 1, 0)], "facch1": [(1, 0, 1, 1)]}
INTERLEAVE = {"sacch": (12, 5), "facch1": (16, 9), "cac": (25, 12)}     # rows x columns
INFO_BITS = {"sacch": 26, "facch1": 80, "cac": 155}
CRC_BITS = {"sacch": 6, "facch1": 12, "cac": 16}
CRC_POLY = {6: 0x19, 12: 0x80F, 16: 0x1021}     # x^6+x^4+x^3+1; x^12+x^11+x^3+x^2+x+1; CCITT
# Scrambler: 9-bit register, output = bit 0, feedback = bit 0 xor bit 4 into bit 8, initial value 0E4 (hex);
# checked off the air (the CAC only decodes with this feedback).
PN_FEEDBACK, PN_SEED = 4, 0x0E4
# Bit errors the Viterbi decoder may find before a block is rejected: well below what noise gives
# (a random block decodes with about 8 / 13 / 31 errors), so the CRC is not the only check.
MAX_ERRORS = {"sacch": 3, "facch1": 6, "cac": 12}


# ---------------------------------------------------------------------------- bits

def bits_of(value: int, n: int) -> list[int]:
    return [(value >> (n - 1 - i)) & 1 for i in range(n)]


def value_of(bits: Sequence[int]) -> int:
    v = 0
    for b in bits:
        v = (v << 1) | (int(b) & 1)
    return v


def bytes_of(bits: Sequence[int]) -> bytes:
    bits = list(bits) + [0] * (-len(bits) % 8)
    return bytes(value_of(bits[i:i + 8]) for i in range(0, len(bits), 8))


def dibits_to_bits(dibits: Sequence[int]) -> list[int]:
    out = []
    for d in dibits:
        out += [(d >> 1) & 1, d & 1]
    return out


def bits_to_dibits(bits: Sequence[int]) -> list[int]:
    return [(bits[i] << 1) | bits[i + 1] for i in range(0, len(bits), 2)]


# ---------------------------------------------------------------------------- LICH

def lich_parity(b: int) -> int:
    return ((b >> 7) ^ (b >> 6) ^ (b >> 5) ^ (b >> 4)) & 1


def lich_decode(soft: Sequence[float]) -> Optional[dict]:
    """The LICH from its 8 symbols (each carries one bit, in its sign: negative = 1), or None if its
    parity is wrong."""
    b = 0
    for s in soft[:LICH_SYMBOLS]:
        b = (b << 1) | (1 if s < 0 else 0)
    if lich_parity(b) != b & 1:
        return None
    return {"rf": (b >> 6) & 3, "fct": (b >> 4) & 3, "option": (b >> 2) & 3, "direction": (b >> 1) & 1,
            "raw": b}


def lich_dibits(rf: int, fct: int, option: int = 0, direction: int = 1) -> list[int]:
    b = (rf & 3) << 6 | (fct & 3) << 4 | (option & 3) << 2 | (direction & 1) << 1
    b |= lich_parity(b)
    return [3 if (b >> (7 - i)) & 1 else 1 for i in range(8)]       # 1 -> -3, 0 -> +3


# ---------------------------------------------------------------------------- scrambling

def pn_sequence(n: int = SCRAMBLED_SYMBOLS, seed: int = PN_SEED) -> list[int]:
    """The scrambling sequence: one bit per symbol after the sync word (from the LICH on); a 1 inverts
    that symbol."""
    state, out = seed & 0x1FF, []
    for _ in range(n):
        out.append(state & 1)
        fb = (state ^ (state >> PN_FEEDBACK)) & 1
        state = (state >> 1) | (fb << 8)
    return out


_PN = np.array(pn_sequence(), bool)


def descramble_soft(soft: np.ndarray) -> np.ndarray:
    """The symbols after the sync word (LICH, then payload), descrambled."""
    s = np.array(soft[:SCRAMBLED_SYMBOLS], np.float32)
    s[_PN[:len(s)]] *= -1.0
    return s


def scramble_dibits(dibits: Sequence[int]) -> list[int]:
    """The dibits after the sync word (LICH, then payload), scrambled (or descrambled: the same)."""
    return [d ^ 2 if _PN[i] else d for i, d in enumerate(dibits)]


def soft_to_bits(soft: np.ndarray) -> list[int]:
    """Hard bits of soft symbols (two per symbol: sign, then outer level)."""
    out = []
    for s in soft:
        out += [1 if s < 0 else 0, 1 if abs(s) >= 2 else 0]
    return out


# ---------------------------------------------------------------------------- the coded channels

def _taps(g: int) -> int:
    """CODE_G (bit k = the input k bits ago) as a mask of the 5-bit register (bit 4 = this input)."""
    return sum(1 << (4 - k) for k in range(5) if g >> k & 1)


_NEXT = np.zeros((16, 2), np.int64)
_OUT = np.zeros((16, 2, 2), np.int64)
for _s in range(16):
    for _b in range(2):
        reg = (_b << 4) | _s                       # bit 4 = this input, bit 3 = the previous one...
        _OUT[_s, _b] = [bin(reg & _taps(CODE_G[0])).count("1") & 1, bin(reg & _taps(CODE_G[1])).count("1") & 1]
        _NEXT[_s, _b] = reg >> 1
# Each state has two predecessors: state n is reached from ((n & 7) << 1) | x with input n >> 3.
_PRED = np.array([[((n & 7) << 1) | x for x in (0, 1)] for n in range(16)], np.int64)
_PRED_OUT = np.array([[_OUT[_PRED[n, x], n >> 3] for x in (0, 1)] for n in range(16)], np.int64)  # (16, 2, 2)
_IN_BIT = np.arange(16) >> 3
del _s, _b


def conv_encode(bits: Sequence[int]) -> list[int]:
    s, out = 0, []
    for b in bits:
        o = _OUT[s, b & 1]
        out += [int(o[0]), int(o[1])]
        s = int(_NEXT[s, b & 1])
    return out


def viterbi(coded: Sequence[int]) -> tuple[list[int], int]:
    """Decode (coded bits; -1 = erased) -> (bits, bit errors on the best path). Starts and ends in state 0."""
    c = np.asarray(coded, np.int64).reshape(-1, 2)
    big = 1 << 20
    metric = np.full(16, big, np.int64)
    metric[0] = 0
    choice = np.zeros((len(c), 16), np.int64)
    p0, p1 = _PRED[:, 0], _PRED[:, 1]
    o0, o1 = _PRED_OUT[:, 0, :], _PRED_OUT[:, 1, :]
    for t in range(len(c)):
        r = c[t]
        mask = r >= 0
        bm0 = ((o0 != r) & mask).sum(axis=1)
        bm1 = ((o1 != r) & mask).sum(axis=1)
        c0, c1 = metric[p0] + bm0, metric[p1] + bm1
        pick = c1 < c0
        choice[t] = pick
        metric = np.where(pick, c1, c0)
    s, out = 0, []
    for t in range(len(c) - 1, -1, -1):
        out.append(int(_IN_BIT[s]))
        s = int(_PRED[s, choice[t, s]])
    return out[::-1], int(min(metric[0], big))


def crc(bits: Sequence[int], width: int) -> int:
    poly, reg, top = CRC_POLY[width], (1 << width) - 1, 1 << (width - 1)
    for b in bits:
        fb = ((reg & top) != 0) ^ (b & 1)
        reg = (reg << 1) & ((1 << width) - 1)
        if fb:
            reg ^= poly
    return reg


def _interleave_order(name: str) -> list[int]:
    """order[k] = the position in the coded stream of the k-th bit sent (rows written, columns sent)."""
    rows, cols = INTERLEAVE[name]
    return [r * cols + c for c in range(cols) for r in range(rows)]


def _puncture_keep(name: str, n_coded: int, pattern: Optional[Sequence[int]] = None) -> list[int]:
    pat = pattern or PUNCTURE[name]
    return [i for i in range(n_coded) if pat[i % len(pat)]]


def encode_channel(name: str, info: Sequence[int]) -> list[int]:
    """info bits -> the bits sent (tests, and the self-test's signal)."""
    n_info = INFO_BITS[name]
    info = list(info)[:n_info] + [0] * max(0, n_info - len(info))
    width = CRC_BITS[name]
    block = info + bits_of(crc(info, width), width) + [0, 0, 0, 0]
    coded = conv_encode(block)
    kept = [coded[i] for i in _puncture_keep(name, len(coded))]
    order = _interleave_order(name)
    return [kept[order[k]] for k in range(len(kept))]


_WORKED: dict = {}                      # channel -> the puncturing pattern that last decoded


def decode_channel(name: str, sent: Sequence[int], max_errors: Optional[int] = None) -> Optional[list[int]]:
    """The bits as received -> the info bits, or None if the CRC fails. Where the puncturing pattern isn't
    certain (PUNCTURE_ALT), each likely one is tried, the one that last worked first."""
    order = _interleave_order(name)
    if len(sent) < len(order):
        return None
    kept = [0] * len(order)
    for k, pos in enumerate(order):
        kept[pos] = sent[k]
    n_info, width = INFO_BITS[name], CRC_BITS[name]
    n_coded = 2 * (n_info + width + 4)
    patterns = [PUNCTURE[name]] + list(PUNCTURE_ALT.get(name, ()))
    first = _WORKED.get(name)
    if first in patterns:
        patterns.remove(first)
        patterns.insert(0, first)
    for pat in patterns:
        coded = [-1] * n_coded
        for v, pos in zip(kept, _puncture_keep(name, n_coded, pat)):
            coded[pos] = v
        bits, errors = viterbi(coded)
        if max_errors is not None and errors > max_errors:
            continue
        info, check = bits[:n_info], bits[n_info:n_info + width]
        if crc(info, width) == value_of(check):
            _WORKED[name] = pat
            return info
    return None


# ---------------------------------------------------------------------------- frames

def frame_dibits(lich: Sequence[int], payload_dibits: Sequence[int]) -> list[int]:
    """A whole frame: FSW, then the LICH and the 174 payload dibits (given unscrambled), scrambled."""
    payload = list(payload_dibits)[:PAYLOAD_SYMBOLS]
    payload += [0] * (PAYLOAD_SYMBOLS - len(payload))
    return FSW_DIBITS + scramble_dibits(list(lich) + payload)


def cac_frame(info155: Sequence[int], direction: int = 1) -> list[int]:
    bits = encode_channel("cac", info155) + [0] * 48
    return frame_dibits(lich_dibits(RCCH, FCT_CAC, 0, direction), bits_to_dibits(bits))


def traffic_frame(sacch26: Sequence[int], facch1: Optional[Sequence[int]] = None, rf: int = RTCH,
                  fct: int = FCT_SACCH_SF, voice_fill: int = 0, direction: int = 1) -> list[int]:
    """A traffic frame: SACCH, then two halves: FACCH1 (both the same message) or voice."""
    bits = encode_channel("sacch", sacch26)
    if facch1 is not None:
        f = encode_channel("facch1", facch1)
        bits += f + f
        option = 3
    else:
        bits += [voice_fill] * 288
        option = 0
    return frame_dibits(lich_dibits(rf, fct, option, direction), bits_to_dibits(bits))


# ---------------------------------------------------------------------------- streaming receiver

class FrameReceiver:
    """Soft symbols (about +-1, +-3) in; on_frame(kind, info) for every frame:

    "lich" (every frame: rf, fct, option, direction), "cac" (info: 155 bits of a control channel
    message block), "sacch" (26 bits), "facch1" (80 bits), "voice" (a traffic frame carrying voice).

    The sync word is only 10 symbols, so noise matches it now and then: a frame counts only when
    another one confirms it, a whole number of frames before or after it (a flywheel). The first
    frame of a transmission is reported together with the second.
    """

    MAX_GAP_FRAMES = 12            # frames apart that still confirm each other (a few lost between)

    SYNC_THRESHOLD = 0.85        # normalised correlation of the sync word
    SLIP_SYMBOLS = 4             # how far the next frame may be from where it should (lost samples, timing jumps)
    FAR_SLIP_SYMBOLS = 2         # ... and a frame further on
    SURE = ("cac", "facch1")     # channels whose CRC (16 / 12 bits) confirms a frame by itself

    def __init__(self, on_frame: Callable[[str, dict], None]):
        self.on_frame = on_frame
        self._s = np.zeros(0, np.float32)
        self._pos = 0
        self._searched = 0
        self.syncs = 0
        self.inverted = False
        self.lich_errors = 0
        self.decoded = {"cac": 0, "sacch": 0, "facch1": 0}
        self.failed = {"cac": 0, "sacch": 0, "facch1": 0}
        self._last_at: Optional[int] = None          # stream index of the last frame (confirmed or not)
        self._last_rf: Optional[int] = None          # and its channel type (LICH)
        self._confirmed = False
        self._pending: list = []                     # events of an unconfirmed frame

    def push(self, soft: np.ndarray) -> None:
        if len(soft):
            self._s = np.concatenate((self._s, np.asarray(soft, np.float32)))
        while True:
            s = self._s
            start = max(0, self._searched - self._pos)
            if len(s) - start < FSW_SYMBOLS + LICH_SYMBOLS:
                break
            seg = s[start:]
            num = np.correlate(seg, FSW_LEVELS, "valid")
            den = np.sqrt(np.convolve(seg * seg, np.ones(FSW_SYMBOLS, np.float32), "valid")) * \
                np.linalg.norm(FSW_LEVELS)
            c = num / (den + 1e-9)
            usable = len(c) - LICH_SYMBOLS
            if usable <= 0:
                break
            hits = np.nonzero(np.abs(c[:usable]) > self.SYNC_THRESHOLD)[0]
            if not len(hits):
                self._searched = self._pos + start + usable
                break
            h = int(hits[0])
            k = h + int(np.argmax(np.abs(c[h:h + 3])))
            at = start + k
            done = self._frame(at, 1.0 if c[k] > 0 else -1.0)
            if done is None:
                self._searched = self._pos + at
                break
            self._searched = self._pos + at + done
        drop = max(0, min(len(self._s) - 2 * FRAME_SYMBOLS, self._searched - self._pos - 20))
        if drop > 0:
            self._s = self._s[drop:]
            self._pos += drop

    def _frame(self, at: int, sign: float) -> Optional[int]:
        if len(self._s) - at < FRAME_SYMBOLS:
            return None
        fr = self._s[at:at + FRAME_SYMBOLS] * sign
        body = descramble_soft(fr[FSW_SYMBOLS:])
        lich = lich_decode(body[:LICH_SYMBOLS])
        if lich is None:
            self.lich_errors += 1
            return FSW_SYMBOLS
        absolute = self._pos + at
        events: list = [("lich", dict(lich))]
        bits = soft_to_bits(body[LICH_SYMBOLS:])
        if lich["rf"] == RCCH:
            if lich["fct"] == FCT_CAC:
                self._channel(events, "cac", bits[:300], lich)
        elif lich["fct"] in (FCT_SACCH_NS, FCT_SACCH_SF, FCT_SACCH_IDLE):
            self._channel(events, "sacch", bits[:60], lich)
            facch = [self._channel(events, "facch1", h, lich) for h in (bits[60:204], bits[204:348])]
            if not any(facch) and lich["fct"] != FCT_SACCH_IDLE:
                events.append(("voice", dict(lich)))
        confirmed = False
        if self._last_at is not None:
            gap = absolute - self._last_at
            n = round(gap / FRAME_SYMBOLS)
            slip = self.SLIP_SYMBOLS if n == 1 else self.FAR_SLIP_SYMBOLS
            confirmed = 1 <= n <= self.MAX_GAP_FRAMES and abs(gap - n * FRAME_SYMBOLS) <= slip and \
                self._last_rf == lich["rf"]
        confirmed = confirmed or any(kind in self.SURE for kind, _ in events)
        self._last_at, self._last_rf = absolute, lich["rf"]
        if confirmed:
            self.syncs += 1
            self.inverted = sign < 0
            for kind, info in self._pending + events:
                self.on_frame(kind, info)
            self._pending = []
        else:
            self._pending = events                       # wait for a frame that confirms it
        self._confirmed = confirmed
        return FRAME_SYMBOLS

    def _channel(self, events: list, name: str, bits: list[int], lich: dict) -> bool:
        info = decode_channel(name, bits, max_errors=MAX_ERRORS[name])
        if info is None:
            self.failed[name] += 1
            return False
        self.decoded[name] += 1
        events.append((name, {"bits": info, "lich": lich}))
        return True
