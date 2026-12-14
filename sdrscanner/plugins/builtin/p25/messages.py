"""P25 trunking messages: TSBKs (control channel) and link control words (TDULC), TIA-102.AABC/AABF.

Every parser returns a dict with "kind" and the fields that matter for following
calls and showing the system; unknown messages return None. Channels are 16-bit
channel identifiers (4-bit band plan "iden" + 12-bit channel number), turned into
frequencies by `IdenTable` once the control channel has announced the band plans.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np

MFID_STANDARD = (0x00, 0x01)
MFID_MOTOROLA = 0x90
OPTS_EMERGENCY, OPTS_ENCRYPTED, OPTS_DUPLEX, OPTS_PACKET = 0x80, 0x40, 0x20, 0x10

# Slots per carrier of an IDEN_UP_TDMA channel type (the rest are FDMA, 1 slot).
TDMA_SLOTS = {3: 2, 4: 4, 5: 2}


def _u(b: bytes, i: int, n: int) -> int:
    return int.from_bytes(b[i:i + n], "big")


def options(v: int) -> dict:
    return {"emergency": bool(v & OPTS_EMERGENCY), "encrypted": bool(v & OPTS_ENCRYPTED),
            "priority": v & 7}


# ---------------------------------------------------------------------------- band plans

@dataclass
class Iden:
    base_hz: float
    spacing_hz: float
    slots: int = 1             # TDMA timeslots per carrier (Phase 2: 2)
    bandwidth_hz: float = 12_500.0


class IdenTable:
    """Channel identifier -> (frequency Hz, TDMA slot or None)."""

    def __init__(self):
        self.idens: dict[int, Iden] = {}

    def update(self, msg: dict) -> bool:
        old = self.idens.get(msg["iden"])
        new = Iden(msg["base_hz"], msg["spacing_hz"], msg.get("slots", 1), msg.get("bandwidth_hz", 12_500.0))
        self.idens[msg["iden"]] = new
        return old != new

    def lookup(self, channel: int) -> Optional[tuple[float, Optional[int]]]:
        iden = self.idens.get((channel >> 12) & 0xF)
        if iden is None:
            return None
        num = channel & 0xFFF
        if iden.slots > 1:
            return iden.base_hz + iden.spacing_hz * (num // iden.slots), num % iden.slots
        return iden.base_hz + iden.spacing_hz * num, None


def channel_text(channel: int) -> str:
    return f"{(channel >> 12) & 0xF}-{channel & 0xFFF}"


# ---------------------------------------------------------------------------- TSBK

def parse_tsbk(b: bytes) -> Optional[dict]:
    """A 12-byte TSBK (CRC already checked)."""
    if len(b) < 10:
        return None
    op, mfid = b[0] & 0x3F, b[1]
    if mfid == MFID_MOTOROLA:
        return _motorola(op, b)
    if mfid not in MFID_STANDARD:
        return {"kind": "vendor", "mfid": mfid, "opcode": op}
    if op == 0x00:          # GRP_V_CH_GRANT
        return {"kind": "grant", "group": True, **options(b[2]), "channel": _u(b, 3, 2),
                "talkgroup": _u(b, 5, 2), "source": _u(b, 7, 3)}
    if op == 0x02:          # GRP_V_CH_GRANT_UPDT: two (channel, group) pairs
        out = [{"channel": _u(b, 2, 2), "talkgroup": _u(b, 4, 2)}]
        if _u(b, 6, 2) and (_u(b, 6, 2), _u(b, 8, 2)) != (_u(b, 2, 2), _u(b, 4, 2)):
            out.append({"channel": _u(b, 6, 2), "talkgroup": _u(b, 8, 2)})
        return {"kind": "grant_update", "updates": out}
    if op == 0x03:          # GRP_V_CH_GRANT_UPDT_EXP
        return {"kind": "grant_update", "updates": [{"channel": _u(b, 4, 2), "talkgroup": _u(b, 8, 2),
                                                     **options(b[2])}]}
    if op in (0x04, 0x06):  # UU_V_CH_GRANT / _UPDT (private call)
        return {"kind": "grant", "group": False, "emergency": False, "encrypted": False, "priority": 0,
                "channel": _u(b, 2, 2), "talkgroup": _u(b, 4, 3), "source": _u(b, 7, 3),
                "update": op == 0x06}
    if op == 0x33:          # IDEN_UP_TDMA
        ctype = b[2] & 0xF
        return {"kind": "iden", "iden": b[2] >> 4, "slots": TDMA_SLOTS.get(ctype, 1), "channel_type": ctype,
                "spacing_hz": ((_u(b, 4, 2) >> 0) & 0x3FF) * 125.0, "base_hz": _u(b, 6, 4) * 5.0}
    if op == 0x34:          # IDEN_UP_VU
        return {"kind": "iden", "iden": b[2] >> 4, "slots": 1,
                "spacing_hz": (_u(b, 4, 2) & 0x3FF) * 125.0, "base_hz": _u(b, 6, 4) * 5.0}
    if op == 0x3D:          # IDEN_UP
        return {"kind": "iden", "iden": b[2] >> 4, "slots": 1,
                "spacing_hz": (_u(b, 4, 2) & 0x3FF) * 125.0, "base_hz": _u(b, 6, 4) * 5.0}
    if op == 0x3A:          # RFSS_STS_BCST
        return {"kind": "rfss", "sysid": _u(b, 3, 2) & 0xFFF, "rfss": b[5], "site": b[6],
                "channel": _u(b, 7, 2)}
    if op == 0x3B:          # NET_STS_BCST
        return {"kind": "network", "wacn": _u(b, 3, 3) >> 4, "sysid": _u(b, 5, 2) & 0xFFF,
                "channel": _u(b, 7, 2)}
    if op == 0x3C:          # ADJ_STS_BCST
        return {"kind": "adjacent", "sysid": _u(b, 3, 2) & 0xFFF, "rfss": b[5], "site": b[6],
                "channel": _u(b, 7, 2)}
    if op == 0x39:          # SCCB: secondary control channels
        return {"kind": "secondary", "rfss": b[2], "site": b[3],
                "channels": [c for c in (_u(b, 4, 2), _u(b, 7, 2)) if c]}
    return {"kind": "other", "opcode": op}


def _motorola(op: int, b: bytes) -> Optional[dict]:
    if op == 0x00:          # patch (supergroup) add: members
        return {"kind": "patch", "supergroup": _u(b, 2, 2),
                "members": sorted({g for g in (_u(b, 4, 2), _u(b, 6, 2), _u(b, 8, 2)) if g})}
    if op == 0x01:          # patch delete
        return {"kind": "patch_end", "supergroup": _u(b, 2, 2)}
    if op == 0x02:          # patch voice grant
        return {"kind": "grant", "group": True, "patch": True, **options(b[2]), "channel": _u(b, 3, 2),
                "talkgroup": _u(b, 5, 2), "source": _u(b, 7, 3)}
    if op == 0x03:          # patch voice grant update
        out = [{"channel": _u(b, 2, 2), "talkgroup": _u(b, 4, 2)}]
        if _u(b, 6, 2):
            out.append({"channel": _u(b, 6, 2), "talkgroup": _u(b, 8, 2)})
        return {"kind": "grant_update", "updates": out, "patch": True}
    return {"kind": "vendor", "mfid": MFID_MOTOROLA, "opcode": op}


def build_tsbk(op: int, body8: bytes, mfid: int = 0) -> bytes:
    """10 bytes (without CRC) for tests."""
    return bytes([op & 0x3F, mfid]) + bytes(body8[:8]).ljust(8, b"\0")


def tsbk_grant(channel: int, tg: int, src: int, opts: int = 0) -> bytes:
    return build_tsbk(0x00, bytes([opts]) + channel.to_bytes(2, "big") + tg.to_bytes(2, "big")
                      + src.to_bytes(3, "big"))


def tsbk_iden_up(iden: int, base_hz: float, spacing_hz: float, tdma_type: Optional[int] = None) -> bytes:
    sp = int(round(spacing_hz / 125.0)) & 0x3FF
    base = int(round(base_hz / 5.0)).to_bytes(4, "big")
    if tdma_type is not None:
        return build_tsbk(0x33, bytes([(iden << 4) | tdma_type, 0]) + sp.to_bytes(2, "big") + base)
    return build_tsbk(0x34, bytes([iden << 4, 0]) + sp.to_bytes(2, "big") + base)


def tsbk_network(wacn: int, sysid: int, channel: int) -> bytes:
    v = (wacn << 12) | sysid
    return build_tsbk(0x3B, bytes([0]) + v.to_bytes(4, "big") + channel.to_bytes(2, "big") + b"\x70")


def tsbk_rfss(sysid: int, rfss: int, site: int, channel: int) -> bytes:
    return build_tsbk(0x3A, bytes([0]) + sysid.to_bytes(2, "big") + bytes([rfss, site])
                      + channel.to_bytes(2, "big") + b"\x70")


# ---------------------------------------------------------------------------- link control

def parse_lc(lc: bytes) -> Optional[dict]:
    """9-byte link control word (from a TDULC or an LDU1)."""
    if len(lc) < 9:
        return None
    sf, op = bool(lc[0] & 0x40), lc[0] & 0x3F
    mfid = 0 if sf else lc[1]
    if mfid == MFID_MOTOROLA and op == 0x00:      # Motorola patch voice user
        return {"kind": "voice_user", "group": True, "patch": True, **options(lc[2]),
                "talkgroup": _u(lc, 4, 2), "source": _u(lc, 6, 3)}
    if mfid not in MFID_STANDARD:
        return {"kind": "vendor", "mfid": mfid, "opcode": op}
    if op == 0x00:          # group voice channel user
        return {"kind": "voice_user", "group": True, **options(lc[2]), "talkgroup": _u(lc, 4, 2),
                "source": _u(lc, 6, 3)}
    if op == 0x03 and not sf:
        return None
    if op == 0x02:          # group voice channel update
        out = [{"channel": _u(lc, 1, 2), "talkgroup": _u(lc, 3, 2)}]
        if _u(lc, 5, 2) and (_u(lc, 5, 2), _u(lc, 7, 2)) != (_u(lc, 1, 2), _u(lc, 3, 2)):
            out.append({"channel": _u(lc, 5, 2), "talkgroup": _u(lc, 7, 2)})
        return {"kind": "grant_update", "updates": out}
    if op == 0x04:          # unit to unit voice channel user
        return {"kind": "voice_user", "group": False, **options(lc[2]), "talkgroup": _u(lc, 3, 3),
                "source": _u(lc, 6, 3)}
    if op == 0x0F:
        return {"kind": "call_end"}
    if op == 0x22:          # adjacent site
        return {"kind": "adjacent", "sysid": _u(lc, 2, 2) & 0xFFF, "rfss": lc[4], "site": lc[5],
                "channel": _u(lc, 6, 2)}
    if op == 0x23:          # RFSS status
        return {"kind": "rfss", "sysid": _u(lc, 2, 2) & 0xFFF, "rfss": lc[4], "site": lc[5],
                "channel": _u(lc, 6, 2)}
    if op == 0x24:          # network status
        return {"kind": "network", "wacn": _u(lc, 2, 3) >> 4, "sysid": _u(lc, 4, 2) & 0xFFF,
                "channel": _u(lc, 6, 2)}
    return {"kind": "other", "opcode": op}


# ---------------------------------------------------------------------------- Golay(24,12)

GOLAY_POLY = 0xC75                    # x^11 + x^10 + x^6 + x^5 + x^4 + x^2 + 1


def golay24_encode(data12: int) -> int:
    v = (data12 & 0xFFF) << 11
    r = v
    for i in range(22, 10, -1):
        if r >> i & 1:
            r ^= GOLAY_POLY << (i - 11)
    cw = v | r
    return (cw << 1) | (bin(cw).count("1") & 1)


_GOLAY: Optional[np.ndarray] = None


def golay24_decode(word: int) -> Optional[tuple[int, int]]:
    """(12 data bits, errors corrected) or None (more than 3 errors)."""
    global _GOLAY
    if _GOLAY is None:
        _GOLAY = np.array([golay24_encode(i) for i in range(4096)], np.int64)
    word = int(word) & 0xFFFFFF
    first = int(_GOLAY[word >> 12]) ^ word
    if first == 0:
        return word >> 12, 0
    x = _GOLAY ^ word
    # popcount of 24-bit values
    x = x - ((x >> 1) & 0x555555)
    x = (x & 0x333333) + ((x >> 2) & 0x333333)
    x = (x + (x >> 4)) & 0x0F0F0F
    n = (x * 0x010101 >> 16) & 0xFF
    k = int(np.argmin(n))
    if n[k] > 3:
        return None
    return k, int(n[k])


def golay24_words_to_lc(words: list[int]) -> Optional[tuple[bytes, int]]:
    """The first 6 of a TDULC's 12 Golay words carry the 72-bit link control."""
    val, errs = 0, 0
    for w in words[:6]:
        r = golay24_decode(w)
        if r is None:
            return None
        val = (val << 12) | r[0]
        errs += r[1]
    return val.to_bytes(9, "big"), errs
