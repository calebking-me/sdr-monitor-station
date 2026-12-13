"""Mode S extended squitter (DF17/18): CRC-24, identification, CPR position, velocity; and an encoder.

Facts from ICAO Annex 10 Vol IV / DO-260 as summarised in "The 1090 MHz Riddle".
"""

from __future__ import annotations

import math
from typing import Optional

import numpy as np

from sdrscanner.plugins.toolkit import bits_to_int, crc_generic, int_to_bits

CRC_POLY = 0xFFF409
CALL_CHARS = "#ABCDEFGHIJKLMNOPQRSTUVWXYZ##### ###############0123456789######"
NZ = 15


def crc24(bits) -> int:
    return crc_generic(bits, CRC_POLY, 24)


def check(bits) -> bool:
    return crc24(bits[:-24]) == bits_to_int(bits[-24:])


def nl(lat: float) -> int:
    if abs(lat) >= 87.0:
        return 1
    if lat == 0:
        return 59
    a = 1 - math.cos(math.pi / (2 * NZ))
    b = math.cos(math.pi / 180 * abs(lat)) ** 2
    return int(math.floor(2 * math.pi / math.acos(1 - a / b)))


def _mod(a, b):
    return a - b * math.floor(a / b)


def cpr_global(even: tuple, odd: tuple, latest_odd: bool) -> Optional[tuple[float, float]]:
    """(lat_cpr, lon_cpr) pairs as 17-bit integers -> (lat, lon), or None if they straddle a zone."""
    le, lo = even[0] / 131072, odd[0] / 131072
    ge, go = even[1] / 131072, odd[1] / 131072
    j = math.floor(59 * le - 60 * lo + 0.5)
    lat_e = 360 / 60 * (_mod(j, 60) + le)
    lat_o = 360 / 59 * (_mod(j, 59) + lo)
    if lat_e >= 270:
        lat_e -= 360
    if lat_o >= 270:
        lat_o -= 360
    if nl(lat_e) != nl(lat_o):
        return None
    lat = lat_o if latest_odd else lat_e
    n = nl(lat)
    m = math.floor(ge * (n - 1) - go * n + 0.5)
    if latest_odd:
        ni = max(n - 1, 1)
        lon = 360 / ni * (_mod(m, ni) + go)
    else:
        ni = max(n, 1)
        lon = 360 / ni * (_mod(m, ni) + ge)
    if lon >= 180:
        lon -= 360
    return round(lat, 5), round(lon, 5)


def cpr_encode(lat: float, lon: float, odd: bool) -> tuple[int, int]:
    dlat = 360 / (60 - int(odd))
    yz = math.floor(131072 * _mod(lat, dlat) / dlat + 0.5)
    rlat = dlat * (yz / 131072 + math.floor(lat / dlat))
    n = nl(rlat) - int(odd)
    dlon = 360 / n if n > 0 else 360
    xz = math.floor(131072 * _mod(lon, dlon) / dlon + 0.5)
    return yz & 0x1FFFF, xz & 0x1FFFF


def parse(bits) -> Optional[dict]:
    """A 112-bit DF17/18 message with a good CRC -> fields."""
    df = bits_to_int(bits[0:5])
    if df not in (17, 18) or len(bits) != 112 or not check(bits):
        return None
    icao = f"{bits_to_int(bits[8:32]):06X}"
    me = bits[32:88]
    tc = bits_to_int(me[0:5])
    out = {"df": df, "icao": icao, "tc": tc}
    if 1 <= tc <= 4:
        out["callsign"] = "".join(CALL_CHARS[bits_to_int(me[8 + 6 * i:14 + 6 * i])] for i in range(8)).strip("# ")
    elif 9 <= tc <= 18:
        alt = me[8:20]
        if alt[7]:
            n = bits_to_int(alt[:7] + alt[8:])
            out["alt_ft"] = n * 25 - 1000
        out["odd"] = bool(me[21])
        out["cpr"] = (bits_to_int(me[22:39]), bits_to_int(me[39:56]))
    elif tc == 19:
        st = bits_to_int(me[5:8])
        if st in (1, 2):
            k = 4 if st == 2 else 1
            vew, vns = bits_to_int(me[14:24]), bits_to_int(me[25:35])
            if vew and vns:
                ew = (vew - 1) * k * (-1 if me[13] else 1)
                ns = (vns - 1) * k * (-1 if me[24] else 1)
                out["speed_kt"] = round(math.hypot(ew, ns))
                out["track"] = round(math.degrees(math.atan2(ew, ns)) % 360)
            vr = bits_to_int(me[37:46])
            if vr:
                out["vrate_fpm"] = (vr - 1) * 64 * (-1 if me[36] else 1)
    return out


# ------------------------------------------------------------------ encoding (test signals)
def _frame(icao: int, me: list[int], df: int = 17) -> list[int]:
    b = int_to_bits(df, 5) + int_to_bits(5, 3) + int_to_bits(icao, 24) + me
    return b + int_to_bits(crc24(b), 24)


def encode_ident(icao: int, callsign: str) -> list[int]:
    me = int_to_bits(4, 5) + int_to_bits(0, 3)
    for c in callsign.upper().ljust(8)[:8]:
        me += int_to_bits(CALL_CHARS.index(c) if c in CALL_CHARS and c != "#" else 32, 6)
    return _frame(icao, me)


def encode_position(icao: int, lat: float, lon: float, alt_ft: int, odd: bool) -> list[int]:
    n = (alt_ft + 1000) // 25
    nb = int_to_bits(n, 11)
    alt = nb[:7] + [1] + nb[7:]
    y, x = cpr_encode(lat, lon, odd)
    me = int_to_bits(11, 5) + [0, 0, 0] + alt + [0, int(odd)] + int_to_bits(y, 17) + int_to_bits(x, 17)
    return _frame(icao, me)


def encode_velocity(icao: int, ew_kt: int, ns_kt: int, vrate_fpm: int) -> list[int]:
    me = int_to_bits(19, 5) + int_to_bits(1, 3) + [0, 0] + int_to_bits(0, 3)
    me += [int(ew_kt < 0)] + int_to_bits(abs(ew_kt) + 1, 10) + [int(ns_kt < 0)] + int_to_bits(abs(ns_kt) + 1, 10)
    me += [0, int(vrate_fpm < 0)] + int_to_bits(abs(vrate_fpm) // 64 + 1, 9) + [0, 0] + [0] + int_to_bits(0, 7)
    return _frame(icao, me)


def modulate(frames: list[list[int]], rate: float = 2.4e6, gap_us: float = 300.0, amp: float = 0.5,
             noise: float = 0.02, seed: int = 0) -> np.ndarray:
    """PPM at 12 MS/s, averaged down to `rate` (must divide 12 MS/s), with a carrier offset and noise."""
    hi = 12_000_000
    per_us = hi // 1_000_000
    sig = [np.zeros(int(gap_us * per_us))]
    for f in frames:
        m = np.zeros((8 + len(f)) * per_us)
        for p in (0.0, 1.0, 3.5, 4.5):
            m[int(p * per_us):int((p + 0.5) * per_us)] = 1
        for i, b in enumerate(f):
            s = (8 + i) * per_us + (0 if b else per_us // 2)
            m[s:s + per_us // 2] = 1
        sig += [m, np.zeros(int(gap_us * per_us))]
    m = np.concatenate(sig)
    k = int(hi // rate)
    m = m[: len(m) // k * k].reshape(-1, k).mean(axis=1)
    rng = np.random.default_rng(seed)
    t = np.arange(len(m)) / rate
    x = amp * m * np.exp(2j * np.pi * 150e3 * t + 1j * rng.uniform(0, 6.28))
    x = x + noise * (rng.normal(size=len(m)) + 1j * rng.normal(size=len(m)))
    return x.astype(np.complex64)
