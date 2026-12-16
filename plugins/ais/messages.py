"""AIS message parsing (ITU-R M.1371): the common position and static/voyage messages."""

from __future__ import annotations

from typing import Optional

from sdrscanner.plugins.toolkit import AIS_CHARS, bits_to_int, int_to_bits, signed, sixbit_text

NAV_STATUS = {0: "under way (engine)", 1: "at anchor", 2: "not under command", 3: "restricted manoeuvrability",
              4: "constrained by draught", 5: "moored", 6: "aground", 7: "fishing", 8: "under way (sailing)",
              14: "AIS-SART active", 15: ""}


def payload_bits(data: bytes) -> list[int]:
    return [(b >> (7 - i)) & 1 for b in data for i in range(8)]


def bits_payload(bits: list[int]) -> bytes:
    bits = bits + [0] * (-len(bits) % 8)
    return bytes(bits_to_int(bits[i:i + 8]) for i in range(0, len(bits), 8))


def _u(b, s, n):
    return bits_to_int(b[s:s + n])


def _pos(b, lon_at: int) -> tuple[Optional[float], Optional[float]]:
    lon = signed(_u(b, lon_at, 28), 28) / 600000.0
    lat = signed(_u(b, lon_at + 28, 27), 27) / 600000.0
    if abs(lon) > 180 or abs(lat) > 90:              # 181 / 91 = not available
        return None, None
    return round(lat, 5), round(lon, 5)


def parse(data: bytes) -> Optional[dict]:
    b = payload_bits(data)
    if len(b) < 38:
        return None
    t = _u(b, 0, 6)
    m = {"type": t, "mmsi": f"{_u(b, 8, 30):09d}"}
    if t in (1, 2, 3) and len(b) >= 168:
        lat, lon = _pos(b, 61)
        sog = _u(b, 50, 10)
        cog = _u(b, 116, 12)
        hdg = _u(b, 128, 9)
        m.update(kind="position", status=NAV_STATUS.get(_u(b, 38, 4), ""), lat=lat, lon=lon,
                 speed=None if sog == 1023 else sog / 10, course=None if cog == 3600 else cog / 10,
                 heading=None if hdg == 511 else hdg)
    elif t == 4 and len(b) >= 168:
        lat, lon = _pos(b, 79)
        m.update(kind="base station", lat=lat, lon=lon,
                 utc=f"{_u(b, 38, 14):04d}-{_u(b, 52, 4):02d}-{_u(b, 56, 5):02d} {_u(b, 61, 5):02d}:"
                     f"{_u(b, 66, 6):02d}:{_u(b, 72, 6):02d}")
    elif t == 5 and len(b) >= 424:
        m.update(kind="static", imo=_u(b, 40, 30), callsign=sixbit_text(b, 70, 7), name=sixbit_text(b, 112, 20),
                 ship_type=_u(b, 232, 8), destination=sixbit_text(b, 302, 20),
                 length=_u(b, 240, 9) + _u(b, 249, 9), draught=_u(b, 294, 8) / 10)
    elif t == 18 and len(b) >= 168:
        lat, lon = _pos(b, 57)
        sog, cog, hdg = _u(b, 46, 10), _u(b, 112, 12), _u(b, 124, 9)
        m.update(kind="position", status="class B", lat=lat, lon=lon, speed=None if sog == 1023 else sog / 10,
                 course=None if cog == 3600 else cog / 10, heading=None if hdg == 511 else hdg)
    elif t == 19 and len(b) >= 312:
        lat, lon = _pos(b, 57)
        m.update(kind="position", status="class B", lat=lat, lon=lon, name=sixbit_text(b, 143, 20))
    elif t == 21 and len(b) >= 272:
        lat, lon = _pos(b, 164)
        m.update(kind="aid to navigation", name=sixbit_text(b, 43, 20), lat=lat, lon=lon)
    elif t == 24 and len(b) >= 160:
        part = _u(b, 38, 2)
        if part == 0:
            m.update(kind="static", name=sixbit_text(b, 40, 20))
        elif len(b) >= 168:
            m.update(kind="static", ship_type=_u(b, 40, 8), callsign=sixbit_text(b, 90, 7))
    else:
        m["kind"] = f"message {t}"
    return m


# ------------------------------------------------------------------ encoding (test signals)
def _text_bits(s: str, nchars: int) -> list[int]:
    out = []
    for c in s.upper().ljust(nchars, "@")[:nchars]:
        out += int_to_bits(AIS_CHARS.index(c) if c in AIS_CHARS else 0, 6)
    return out


def encode_position(mmsi: int, lat: float, lon: float, sog: float = 0.0, cog: float = 0.0, heading: int = 511,
                    status: int = 0, msg_type: int = 1) -> bytes:
    b = int_to_bits(msg_type, 6) + int_to_bits(0, 2) + int_to_bits(mmsi, 30) + int_to_bits(status, 4)
    b += int_to_bits(128, 8) + int_to_bits(int(sog * 10), 10) + [0]
    b += int_to_bits(int(round(lon * 600000)) & ((1 << 28) - 1), 28)
    b += int_to_bits(int(round(lat * 600000)) & ((1 << 27) - 1), 27)
    b += int_to_bits(int(cog * 10), 12) + int_to_bits(heading, 9) + int_to_bits(60, 6)
    b += [0] * (168 - len(b))
    return bits_payload(b)


def encode_static(mmsi: int, name: str, callsign: str = "", destination: str = "", ship_type: int = 70) -> bytes:
    b = int_to_bits(5, 6) + int_to_bits(0, 2) + int_to_bits(mmsi, 30) + int_to_bits(0, 2) + int_to_bits(0, 30)
    b += _text_bits(callsign, 7) + _text_bits(name, 20) + int_to_bits(ship_type, 8)
    b += int_to_bits(100, 9) + int_to_bits(20, 9) + int_to_bits(10, 6) + int_to_bits(10, 6) + int_to_bits(1, 4)
    b += int_to_bits(0, 20) + int_to_bits(50, 8) + _text_bits(destination, 20) + [0, 0]
    b += [0] * (424 - len(b))
    return bits_payload(b)
