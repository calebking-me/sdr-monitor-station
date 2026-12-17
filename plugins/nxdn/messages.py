"""NXDN layer 3 messages (Part 1-A / Part 1-D, Type-C trunking): what the control channel (CAC) and the
traffic channels (SACCH superframes, FACCH1) carry.

A message starts with one octet: two flags and the 6-bit message type. Every parser returns a dict
with "kind" and the fields that matter for following calls and showing the system; unknown types
return {"kind": "other", "type": ..., "raw": ...}. Unit and group IDs are 16 bits; channels are
10-bit channel numbers that the radios (and the user's channel plan) map to frequencies.
"""

from __future__ import annotations

from typing import Optional

VCALL, VCALL_IV, TX_REL_EX, TX_REL = 0x01, 0x03, 0x07, 0x08
VCALL_ASSGN, VCALL_ASSGN_DUP, DCALL_ASSGN = 0x04, 0x05, 0x0E
IDLE, DISC = 0x10, 0x11
SITE_INFO, SRV_INFO, CCH_INFO, ADJ_SITE_INFO = 0x18, 0x19, 0x1A, 0x1B
REG, REG_C, GRP_REG = 0x20, 0x22, 0x24

CALL_TYPES = {0: "broadcast", 1: "group", 2: "unspecified", 4: "individual", 6: "interconnect",
              7: "speed dial"}
GROUP_CALLS = (0, 1)
CIPHERS = {0: "", 1: "scrambler", 2: "DES", 3: "AES"}
CATEGORIES = {0: "global", 1: "local", 2: "regional"}
# Location ID category -> (system code bits, site code bits) of the 22 bits after it.
LOCATION_SPLIT = {0: (10, 12), 1: (17, 5), 2: (14, 8)}


def _u(b: bytes, i: int, n: int) -> int:
    return int.from_bytes(b[i:i + n], "big")


def location(v: int) -> dict:
    """A 24-bit location ID: category, system code, site code."""
    cat = (v >> 22) & 3
    sys_bits, site_bits = LOCATION_SPLIT.get(cat, (10, 12))
    return {"location": v, "category": cat, "system": (v >> site_bits) & ((1 << sys_bits) - 1),
            "site": v & ((1 << site_bits) - 1)}


def _call(b: bytes) -> dict:
    """The call fields shared by VCALL, VCALL_ASSGN, TX_REL..."""
    ctype = (b[2] >> 5) & 7
    return {"emergency": bool(b[1] & 0x80), "visitor": bool(b[1] & 0x40), "priority": (b[1] >> 4) & 3,
            "call_type": ctype, "group": ctype in GROUP_CALLS, "duplex": bool(b[2] & 0x10),
            "mode": b[2] & 7, "source": _u(b, 3, 2), "destination": _u(b, 5, 2)}


def parse(b: bytes) -> Optional[dict]:
    """One message (at least the bytes its type needs), or None if too short."""
    if len(b) < 2:
        return None
    mt = b[0] & 0x3F
    try:
        if mt in (VCALL_ASSGN, VCALL_ASSGN_DUP, DCALL_ASSGN):
            if len(b) < 9:
                return None
            return {"kind": "grant", "data": mt == DCALL_ASSGN, **_call(b), "timer": b[7] >> 2,
                    "channel": ((b[7] & 3) << 8) | b[8]}
        if mt == VCALL:
            if len(b) < 8:
                return None
            return {"kind": "vcall", **_call(b), "cipher": (b[7] >> 6) & 3, "key": b[7] & 0x3F}
        if mt in (TX_REL, TX_REL_EX):
            if len(b) < 7:
                return None
            return {"kind": "release", **_call(b)}
        if mt == IDLE:
            return {"kind": "idle"}
        if mt == DISC:
            if len(b) < 7:
                return None
            return {"kind": "disconnect", **_call(b)}
        if mt in (SITE_INFO, SRV_INFO, CCH_INFO):
            if len(b) < 4:
                return None
            out = {"kind": {SITE_INFO: "site", SRV_INFO: "services", CCH_INFO: "control"}[mt],
                   **location(_u(b, 1, 3))}
            if mt == SITE_INFO and len(b) >= 18:
                out["channels"] = [c for c in (((b[15] & 3) << 8) | b[16], (b[17] << 2) & 0x3FF) if c]
            if mt == SRV_INFO and len(b) >= 6:
                out["service"] = _u(b, 4, 2)
            return out
        if mt == ADJ_SITE_INFO:
            sites = []
            for k in range(3):
                i = 1 + 5 * k
                if len(b) < i + 5:
                    break
                loc = _u(b, i, 3)
                if loc:
                    sites.append({**location(loc), "option": b[i + 3] >> 2,
                                  "channel": ((b[i + 3] & 3) << 8) | b[i + 4]})
            return {"kind": "adjacent", "sites": sites}
        if mt in (REG, REG_C, GRP_REG):
            if len(b) < 7:
                return None
            if mt == GRP_REG:
                return {"kind": "group_registration", "result": b[1], "source": _u(b, 2, 2),
                        "group": _u(b, 4, 2)}
            return {"kind": "registration", "result": b[1], **location(_u(b, 2, 3)), "source": _u(b, 5, 2),
                    "group": _u(b, 7, 2) if len(b) >= 9 else 0}
    except IndexError:
        return None
    return {"kind": "other", "type": mt, "raw": bytes(b).hex()}


def call_type_text(m: dict) -> str:
    return CALL_TYPES.get(m.get("call_type", 1), f"type {m.get('call_type')}")


def location_text(m: dict) -> str:
    return f"system {m['system']} site {m['site']} ({CATEGORIES.get(m['category'], 'category ' + str(m['category']))})"


# ---------------------------------------------------------------------------- building (tests)

def _call_bytes(mt: int, source: int, destination: int, group: bool = True, emergency: bool = False,
                priority: int = 0, mode: int = 0) -> bytes:
    ctype = 1 if group else 4
    return bytes([mt & 0x3F, (0x80 if emergency else 0) | (priority & 3) << 4, ctype << 5 | (mode & 7)]) + \
        source.to_bytes(2, "big") + destination.to_bytes(2, "big")


def build_grant(source: int, destination: int, channel: int, group: bool = True, emergency: bool = False,
                timer: int = 0) -> bytes:
    return _call_bytes(VCALL_ASSGN, source, destination, group, emergency) + \
        bytes([(timer & 0x3F) << 2 | (channel >> 8) & 3, channel & 0xFF])


def build_vcall(source: int, destination: int, group: bool = True, cipher: int = 0, key: int = 0,
                emergency: bool = False) -> bytes:
    return _call_bytes(VCALL, source, destination, group, emergency) + bytes([(cipher & 3) << 6 | (key & 0x3F)])


def build_release(source: int, destination: int, group: bool = True) -> bytes:
    return _call_bytes(TX_REL, source, destination, group)


def build_site(location_id: int, channels: tuple = ()) -> bytes:
    b = bytearray(18)
    b[0] = SITE_INFO
    b[1:4] = location_id.to_bytes(3, "big")
    if channels:
        b[15] = (channels[0] >> 8) & 3
        b[16] = channels[0] & 0xFF
    return bytes(b)


def build_adjacent(*sites: tuple) -> bytes:
    """sites: (location ID, channel) pairs, up to three."""
    b = bytearray([ADJ_SITE_INFO])
    for loc, ch in sites[:3]:
        b += loc.to_bytes(3, "big") + bytes([(ch >> 8) & 3, ch & 0xFF])
    return bytes(b)


def build_group_registration(unit: int, group: int, result: int = 0) -> bytes:
    return bytes([GRP_REG, result]) + unit.to_bytes(2, "big") + group.to_bytes(2, "big") + b"\0"
