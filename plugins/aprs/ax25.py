"""AX.25 UI frames and the common APRS information formats (APRS 1.0.1 spec)."""

from __future__ import annotations

import re
from typing import Optional


def decode_address(b: bytes) -> tuple[str, bool]:
    call = "".join(chr(c >> 1) for c in b[:6]).strip()
    ssid = (b[6] >> 1) & 0x0F
    return (f"{call}-{ssid}" if ssid else call), bool(b[6] & 0x80)


def encode_address(call: str, last: bool = False, h: bool = False) -> bytes:
    base, _, ssid = call.upper().partition("-")
    out = bytes((ord(c) << 1) for c in base.ljust(6)[:6])
    return out + bytes((0x60 | ((int(ssid or 0) & 0x0F) << 1) | (0x80 if h else 0) | (1 if last else 0),))


def parse_frame(data: bytes) -> Optional[dict]:
    """An AX.25 UI frame -> {"to", "from", "path", "info"} (None if malformed)."""
    if len(data) < 16:
        return None
    addrs = []
    i = 0
    while i + 7 <= len(data):
        addrs.append(data[i:i + 7])
        last = data[i + 6] & 1
        i += 7
        if last or len(addrs) >= 10:
            break
    if len(addrs) < 2 or i + 2 > len(data):
        return None
    if data[i] != 0x03 or data[i + 1] != 0xF0:          # UI frame, no layer 3
        return None
    to, _ = decode_address(addrs[0])
    frm, _ = decode_address(addrs[1])
    path = []
    for a in addrs[2:]:
        call, used = decode_address(a)
        path.append(call + ("*" if used else ""))
    info = data[i + 2:].decode("latin-1", "replace")
    return {"to": to, "from": frm, "path": path, "info": info}


def build_frame(src: str, dst: str, info: str, path: tuple = ("WIDE1-1",)) -> bytes:
    addrs = [dst, src] + list(path)
    out = b"".join(encode_address(a, last=(k == len(addrs) - 1)) for k, a in enumerate(addrs))
    return out + b"\x03\xf0" + info.encode("latin-1")


_POS = re.compile(r"(\d{2})(\d{2}\.\d{2})([NS])(.)(\d{3})(\d{2}\.\d{2})([EW])(.)")


def _uncompressed(s: str) -> Optional[dict]:
    m = _POS.match(s)
    if not m:
        return None
    lat = int(m.group(1)) + float(m.group(2)) / 60
    lon = int(m.group(5)) + float(m.group(6)) / 60
    if m.group(3) == "S":
        lat = -lat
    if m.group(7) == "W":
        lon = -lon
    return {"lat": round(lat, 5), "lon": round(lon, 5), "symbol": m.group(4) + m.group(8),
            "comment": s[m.end():].strip()}


def _b91(s: str) -> int:
    v = 0
    for c in s:
        v = v * 91 + (ord(c) - 33)
    return v


def _compressed(s: str) -> Optional[dict]:
    if len(s) < 13 or not all(33 <= ord(c) <= 124 for c in s[1:9]):
        return None
    lat = 90 - _b91(s[1:5]) / 380926
    lon = -180 + _b91(s[5:9]) / 190463
    return {"lat": round(lat, 5), "lon": round(lon, 5), "symbol": s[0] + s[9], "comment": s[13:].strip()}


def mic_e(dest: str, info: str) -> Optional[dict]:
    """Mic-E: latitude in the destination call, longitude/speed/course in the information field."""
    d = dest.split("-")[0]
    if len(d) != 6 or len(info) < 9:
        return None
    digits = []
    for c in d:
        if c.isdigit():
            digits.append(int(c))
        elif "A" <= c <= "J":
            digits.append(ord(c) - ord("A"))
        elif "P" <= c <= "Y":
            digits.append(ord(c) - ord("P"))
        elif c in "KLZ":
            digits.append(0)
        else:
            return None
    lat = digits[0] * 10 + digits[1] + (digits[2] * 10 + digits[3] + (digits[4] * 10 + digits[5]) / 100) / 60
    north = "P" <= d[3] <= "Z"
    lon_offset = 100 if "P" <= d[4] <= "Z" else 0
    west = "P" <= d[5] <= "Z"
    b = [ord(c) for c in info[1:9]]
    deg = b[0] - 28 + lon_offset
    if 180 <= deg <= 189:
        deg -= 80
    elif 190 <= deg <= 199:
        deg -= 190
    mins = b[1] - 28
    if mins >= 60:
        mins -= 60
    hund = b[2] - 28
    lon = deg + (mins + hund / 100) / 60
    sp = (b[3] - 28) * 10 + (b[4] - 28) // 10
    if sp >= 800:
        sp -= 800
    course = ((b[4] - 28) % 10) * 100 + (b[5] - 28)
    if course >= 400:
        course -= 400
    if not (0 <= lat <= 90 and 0 <= lon <= 180):
        return None
    return {"lat": round(lat if north else -lat, 5), "lon": round(-lon if west else lon, 5),
            "speed_kn": sp, "course": course, "symbol": info[8] + info[7] if len(info) > 8 else "",
            "comment": info[9:].strip(), "format": "Mic-E"}


def parse_info(dest: str, info: str) -> dict:
    """The common APRS formats: position (plain, timestamped, compressed, Mic-E), status, message, object."""
    if not info:
        return {"type": "empty"}
    t = info[0]
    if t in "!=":
        body = info[1:]
        p = _uncompressed(body) or _compressed(body)
        return dict(p, type="position") if p else {"type": "position?", "text": info}
    if t in "/@" and len(info) > 8:
        body = info[8:]
        p = _uncompressed(body) or _compressed(body)
        return dict(p, type="position", timestamp=info[1:8]) if p else {"type": "position?", "text": info}
    if t in "`'\x1c\x1d":
        p = mic_e(dest, info)
        return dict(p, type="position") if p else {"type": "Mic-E?", "text": info}
    if t == ">":
        return {"type": "status", "text": info[1:]}
    if t == ":" and len(info) >= 11 and info[10] == ":":
        text = info[11:]
        msgno = ""
        if "{" in text:
            text, _, msgno = text.rpartition("{")
        return {"type": "message", "addressee": info[1:10].strip(), "text": text, "msgno": msgno}
    if t == ";" and len(info) >= 18:
        p = _uncompressed(info[18:]) or _compressed(info[18:])
        out = {"type": "object", "name": info[1:10].strip(), "alive": info[10] == "*"}
        return dict(out, **p) if p else out
    if t == "T":
        return {"type": "telemetry", "text": info}
    return {"type": "other", "text": info}
