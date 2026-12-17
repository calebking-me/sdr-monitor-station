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
    """Service options of a grant or link control: the flags, and the priority (0-7)."""
    return {"emergency": bool(v & OPTS_EMERGENCY), "encrypted": bool(v & OPTS_ENCRYPTED),
            "duplex": bool(v & OPTS_DUPLEX), "packet": bool(v & OPTS_PACKET), "priority": v & 7}


def options_text(m: dict) -> str:
    """'duplex, packet' style text of the non-alarm service options (encryption and emergency have their
    own flags)."""
    out = []
    if m.get("duplex"):
        out.append("duplex")
    if m.get("packet"):
        out.append("packet")
    return ", ".join(out)


# ---------------------------------------------------------------------------- names (TIA-102.AABC/BAAC)

ALGORITHMS = {0x80: "unencrypted", 0x81: "DES-OFB", 0x82: "2-key Triple DES", 0x83: "3-key Triple DES",
              0x84: "AES-256", 0x85: "AES-128", 0x9F: "Motorola DES-XL", 0xA0: "Motorola DVI-XL",
              0xA1: "Motorola DVP-XL", 0xAA: "Motorola ADP (RC4)"}
ALGID_CLEAR = 0x80

# The service a response is about: the opcode of the radio's request.
SERVICES = {0x00: "group call", 0x04: "radio-to-radio call", 0x05: "radio-to-radio answer",
            0x08: "phone call", 0x0A: "phone call answer", 0x12: "data channel", 0x18: "status update",
            0x1A: "status query", 0x1C: "message", 0x1D: "radio monitor", 0x1F: "call alert",
            0x24: "extended function", 0x27: "emergency alarm", 0x28: "group affiliation",
            0x2B: "deregistration", 0x2C: "registration", 0x2D: "location registration"}
DENY_REASONS = {0x10: "requesting radio not valid", 0x11: "requesting radio not authorised",
                0x20: "target radio not valid", 0x21: "target radio not authorised",
                0x2F: "target radio refused the call", 0x30: "talkgroup not valid",
                0x31: "talkgroup not authorised", 0x40: "invalid number dialled",
                0x41: "phone number not authorised", 0x60: "site access denied"}
QUEUE_REASONS = {0x10: "requesting radio busy", 0x20: "target radio busy", 0x2F: "target radio queued",
                 0x30: "talkgroup busy", 0x40: "no channel free", 0x41: "no phone line free",
                 0x42: "no data channel free", 0x50: "a higher-priority service is active"}
RESPONSES = {0: "accepted", 1: "failed", 2: "denied", 3: "refused"}
EXTENDED_FUNCTIONS = {0x0000: "radio check", 0x007D: "radio detach", 0x007E: "radio uninhibit",
                      0x007F: "radio inhibit", 0x0080: "radio check acknowledged",
                      0x00FD: "radio detach acknowledged", 0x00FE: "radio uninhibit acknowledged",
                      0x00FF: "radio inhibit acknowledged"}


def named(table: dict, v: int, width: int = 2) -> str:
    """'AES-256 (0x84)' for a known value, '0x84' otherwise."""
    h = f"0x{v:0{width}X}"
    return f"{table[v]} ({h})" if v in table else h


def algorithm_text(algid: int) -> str:
    return named(ALGORITHMS, algid)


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
        return {"kind": "vendor", "mfid": mfid, "opcode": op, "raw": b[:10].hex()}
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
    return _more_tsbk(op, b) or {"kind": "other", "opcode": op, "raw": b[:10].hex()}


def _unit(kind: str, b: bytes, **extra) -> dict:
    """The common layout of unit-addressed messages: target in octets 4-6, source in octets 7-9."""
    return {"kind": kind, "target": _u(b, 4, 3), "source": _u(b, 7, 3), **extra}


def _more_tsbk(op: int, b: bytes) -> Optional[dict]:
    """The standard outbound messages besides grants, band plans and site status (TIA-102.AABC)."""
    if op == 0x05:          # UU_ANS_REQ: a radio is asked whether it takes a radio-to-radio call
        return _unit("answer_request", b, **options(b[2]))
    if op in (0x08, 0x09):  # TELE_INT_CH_GRANT / _UPDT: a phone (interconnect) call
        return {"kind": "phone_grant", **options(b[2]), "channel": _u(b, 3, 2), "timer_s": _u(b, 5, 2) / 10.0,
                "target": _u(b, 7, 3), "update": op == 0x09}
    if op == 0x14:          # SN-DATA_CHN_GNT: a radio gets a data (SNDCP) channel
        return {"kind": "data_grant", **options(b[2]), "channel": _u(b, 3, 2), "channel_rx": _u(b, 5, 2),
                "target": _u(b, 7, 3)}
    if op == 0x15:          # SN-DATA_PAGE_REQ
        return {"kind": "data_page", **options(b[2]), "target": _u(b, 7, 3)}
    if op == 0x16:          # SN-DATA_CHN_ANN_EXP: the data channel in use at this site
        return {"kind": "data_channel", "channel": _u(b, 4, 2), "channel_rx": _u(b, 6, 2),
                "access": _u(b, 8, 2)}
    if op == 0x18:          # STS_UPDT: a radio's status (unit status and user status)
        return _unit("status", b, unit_status=b[2], user_status=b[3])
    if op == 0x1A:          # STS_Q
        return _unit("status_query", b)
    if op == 0x1C:          # MSG_UPDT: a short (16-bit) message
        return _unit("message", b, message=_u(b, 2, 2))
    if op == 0x1D:          # RAD_MON_CMD: the network listens in on a radio (it transmits by itself)
        return _unit("monitor", b)
    if op == 0x1F:          # CALL_ALRT: a page from one radio to another
        return _unit("call_alert", b)
    if op == 0x20:          # ACK_RSP_FNE
        aiv, ex = bool(b[2] & 0x80), bool(b[2] & 0x40)
        return {"kind": "ack", "service": b[2] & 0x3F, "target": _u(b, 7, 3),
                "source": _u(b, 4, 3) if aiv and not ex else None}
    if op in (0x21, 0x27):  # QUE_RSP / DENY_RSP
        return {"kind": "queued" if op == 0x21 else "denied", "service": b[2] & 0x3F, "reason": b[3],
                "info": _u(b, 4, 3) if b[2] & 0x80 else None, "target": _u(b, 7, 3)}
    if op == 0x24:          # EXT_FNCT_CMD: radio check, inhibit, uninhibit...
        return {"kind": "extended", "function": _u(b, 2, 2), "argument": _u(b, 4, 3), "target": _u(b, 7, 3)}
    if op == 0x28:          # GRP_AFF_RSP: a radio joins a talkgroup
        return {"kind": "affiliation", "local": bool(b[2] & 0x80), "result": b[2] & 3,
                "announcement": _u(b, 3, 2), "talkgroup": _u(b, 5, 2), "target": _u(b, 7, 3)}
    if op == 0x29:          # SCCB_EXP: a secondary control channel, explicit transmit/receive channels
        return {"kind": "secondary", "rfss": b[2], "site": b[3], "channels": [c for c in (_u(b, 4, 2),) if c],
                "channel_rx": _u(b, 6, 2)}
    if op == 0x2B:          # LOC_REG_RSP: a radio moved to this site
        return {"kind": "location", "result": b[2] & 3, "talkgroup": _u(b, 3, 2), "rfss": b[5], "site": b[6],
                "target": _u(b, 7, 3)}
    if op == 0x2C:          # U_REG_RSP: a radio registers on the system
        return {"kind": "registration", "result": (b[2] >> 4) & 3, "sysid": ((b[2] & 0xF) << 8) | b[3],
                "unit": _u(b, 4, 3), "source": _u(b, 7, 3)}
    if op == 0x2D:          # U_REG_CMD: the system asks a radio to register
        return {"kind": "registration_command", "target": _u(b, 4, 3), "source": _u(b, 7, 3)}
    if op == 0x2F:          # U_DE_REG_ACK: a radio leaves the system (switched off)
        return {"kind": "deregistration", "wacn": (_u(b, 3, 3) >> 4), "sysid": _u(b, 5, 2) & 0xFFF,
                "source": _u(b, 7, 3)}
    if op == 0x35:          # TIME_DATE_ANN
        return _time_date(b)
    if op == 0x38:          # SYS_SRV_BCST: services the system offers
        return {"kind": "services", "available": _u(b, 3, 3), "supported": _u(b, 6, 3), "priority": b[9]}
    return None


def _time_date(b: bytes) -> Optional[dict]:
    vd, vt, vl = bool(b[2] & 0x80), bool(b[2] & 0x40), bool(b[2] & 0x20)
    out: dict = {"kind": "time"}
    if vd:
        month, day = b[4] >> 4, ((b[4] & 0xF) << 1) | (b[5] >> 7)
        year = ((b[5] & 0x7F) << 6) | (b[6] >> 2)
        if 1 <= month <= 12 and 1 <= day <= 31 and 2000 <= year <= 2200:
            out["date"] = (year, month, day)
    if vt:
        h, m, sec = b[7] >> 3, ((b[7] & 7) << 3) | (b[8] >> 5), ((b[8] & 0x1F) << 1) | (b[9] >> 7)
        if h < 24 and m < 60 and sec < 60:
            out["time"] = (h, m, sec)
    if vl:
        minutes = ((b[2] & 0x0F) << 8 | b[3]) & 0x7FF
        if minutes <= 14 * 60:
            out["offset_min"] = -minutes if b[2] & 0x10 else minutes
    return out if len(out) > 1 else None


def callsign(b6: bytes) -> Optional[str]:
    """Eight 6-bit characters (Motorola station identifier): ' ' and 0-9 / A-Z, or None if not a call sign."""
    v = int.from_bytes(b6, "big")
    chars = []
    for i in range(8):
        c = (v >> (42 - 6 * i)) & 0x3F
        ch = chr(c + 43) if c else " "
        if not (ch == " " or ch.isdigit() or "A" <= ch <= "Z"):
            return None
        chars.append(ch)
    text = "".join(chars).strip()
    return text if len(text) >= 3 and any(ch.isdigit() for ch in text) else None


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
    if op == 0x0B:          # control channel base station identifier: the licence call sign
        call = callsign(b[2:8])
        if call is not None:
            return {"kind": "station", "callsign": call, "channel": _u(b, 8, 2)}
    return {"kind": "vendor", "mfid": MFID_MOTOROLA, "opcode": op, "raw": b[:10].hex()}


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


def tsbk_affiliation(talkgroup: int, radio: int, result: int = 0, announcement: int = 0) -> bytes:
    return build_tsbk(0x28, bytes([result & 3]) + announcement.to_bytes(2, "big") + talkgroup.to_bytes(2, "big")
                      + radio.to_bytes(3, "big"))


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
        return {"kind": "vendor", "mfid": mfid, "opcode": op, "lc": True, "raw": lc[:9].hex()}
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
    if op == 0x06:          # telephone interconnect voice channel user
        return {"kind": "phone_user", **options(lc[2]), "timer_s": _u(lc, 4, 2) / 10.0, "target": _u(lc, 6, 3)}
    if op == 0x0F:
        return {"kind": "call_end"}
    if op == 0x13:          # status query
        return {"kind": "status_query", "target": _u(lc, 3, 3), "source": _u(lc, 6, 3)}
    if op == 0x14:          # status update
        return {"kind": "status", "unit_status": lc[1], "user_status": lc[2], "target": _u(lc, 3, 3),
                "source": _u(lc, 6, 3)}
    if op == 0x15:          # message update
        return {"kind": "message", "message": _u(lc, 1, 2), "target": _u(lc, 3, 3), "source": _u(lc, 6, 3)}
    if op == 0x16:          # call alert
        return {"kind": "call_alert", "target": _u(lc, 3, 3), "source": _u(lc, 6, 3)}
    if op == 0x17:          # extended function command
        return {"kind": "extended", "function": _u(lc, 1, 2), "argument": _u(lc, 3, 3), "target": _u(lc, 6, 3)}
    if op == 0x21:          # secondary control channel broadcast
        return {"kind": "secondary", "rfss": lc[1], "site": lc[2],
                "channels": [c for c in (_u(lc, 3, 2), _u(lc, 6, 2)) if c]}
    if op == 0x22:          # adjacent site
        return {"kind": "adjacent", "sysid": _u(lc, 2, 2) & 0xFFF, "rfss": lc[4], "site": lc[5],
                "channel": _u(lc, 6, 2)}
    if op == 0x23:          # RFSS status
        return {"kind": "rfss", "sysid": _u(lc, 2, 2) & 0xFFF, "rfss": lc[4], "site": lc[5],
                "channel": _u(lc, 6, 2)}
    if op == 0x24:          # network status
        return {"kind": "network", "wacn": _u(lc, 2, 3) >> 4, "sysid": _u(lc, 4, 2) & 0xFFF,
                "channel": _u(lc, 6, 2)}
    return {"kind": "other", "opcode": op, "lc": True, "raw": lc[:9].hex()}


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
