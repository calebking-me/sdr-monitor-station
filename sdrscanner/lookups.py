"""Offline lookups (#43): ICAO aircraft address, ship MMSI and amateur callsign -> country.

Everything here is a small built-in table (allocation facts from ICAO Annex 10,
ITU-R M.585 maritime identification digits and the ITU call sign series), so it
works without a network. Online lookups only ever open a public page in the
user's browser, and only when they turned that on in Preferences
(`UserPrefs.lookups_online`) - the program itself sends nothing anywhere.
"""

from __future__ import annotations

import re
from typing import Optional
from urllib.parse import quote

# --------------------------------------------------------------------------- ICAO 24-bit addresses
_ICAO_BLOCKS = [
    (0x008000, 0x00FFFF, "South Africa"), (0x010000, 0x017FFF, "Egypt"), (0x0AC000, 0x0ACFFF, "Colombia"),
    (0x0D0000, 0x0D7FFF, "Mexico"), (0x100000, 0x1FFFFF, "Russia"), (0x300000, 0x33FFFF, "Italy"),
    (0x340000, 0x37FFFF, "Spain"), (0x380000, 0x3BFFFF, "France"), (0x3C0000, 0x3FFFFF, "Germany"),
    (0x400000, 0x43FFFF, "United Kingdom"), (0x440000, 0x447FFF, "Austria"), (0x448000, 0x44FFFF, "Belgium"),
    (0x458000, 0x45FFFF, "Denmark"), (0x460000, 0x467FFF, "Finland"), (0x468000, 0x46FFFF, "Greece"),
    (0x470000, 0x477FFF, "Hungary"), (0x478000, 0x47FFFF, "Norway"), (0x480000, 0x487FFF, "Netherlands"),
    (0x488000, 0x48FFFF, "Poland"), (0x490000, 0x497FFF, "Portugal"), (0x498000, 0x49FFFF, "Czech Republic"),
    (0x4A0000, 0x4A7FFF, "Romania"), (0x4A8000, 0x4AFFFF, "Sweden"), (0x4B0000, 0x4B7FFF, "Switzerland"),
    (0x4B8000, 0x4BFFFF, "Turkey"), (0x4CA000, 0x4CAFFF, "Ireland"), (0x4CC000, 0x4CCFFF, "Iceland"),
    (0x4D0000, 0x4D03FF, "Luxembourg"), (0x508000, 0x50FFFF, "Ukraine"), (0x710000, 0x717FFF, "Saudi Arabia"),
    (0x718000, 0x71FFFF, "South Korea"), (0x738000, 0x73FFFF, "Israel"), (0x750000, 0x757FFF, "Malaysia"),
    (0x758000, 0x75FFFF, "Philippines"), (0x768000, 0x76FFFF, "Singapore"), (0x780000, 0x7BFFFF, "China"),
    (0x7C0000, 0x7FFFFF, "Australia"), (0x800000, 0x83FFFF, "India"), (0x840000, 0x87FFFF, "Japan"),
    (0x880000, 0x887FFF, "Thailand"), (0x896000, 0x896FFF, "United Arab Emirates"),
    (0x8A0000, 0x8A7FFF, "Indonesia"), (0xA00000, 0xAFFFFF, "United States"), (0xC00000, 0xC3FFFF, "Canada"),
    (0xC80000, 0xC87FFF, "New Zealand"), (0xE00000, 0xE3FFFF, "Argentina"), (0xE40000, 0xE7FFFF, "Brazil"),
    (0xE80000, 0xE80FFF, "Chile"),
]


def icao_country(address) -> Optional[str]:
    try:
        a = int(address, 16) if isinstance(address, str) else int(address)
    except (TypeError, ValueError):
        return None
    for lo, hi, country in _ICAO_BLOCKS:
        if lo <= a <= hi:
            return country
    return None


# --------------------------------------------------------------------------- MMSI
_MID = {
    "Albania": [201], "Germany": [211, 218], "Denmark": [219, 220], "Spain": [224, 225],
    "France": [226, 227, 228], "Finland": [230], "United Kingdom": [232, 233, 234, 235], "Gibraltar": [236],
    "Greece": [237, 239, 240, 241], "Netherlands": [244, 245, 246], "Italy": [247], "Malta": [215, 229, 248, 249, 256],
    "Ireland": [250], "Iceland": [251], "Norway": [257, 258, 259], "Poland": [261], "Portugal": [263],
    "Sweden": [265, 266], "Russia": [273], "Belgium": [205], "Cyprus": [209, 210, 212], "Turkey": [271],
    "Ukraine": [272], "United States": [303, 338, 366, 367, 368, 369], "Canada": [316], "Mexico": [345],
    "Panama": [351, 352, 353, 354, 355, 356, 357, 370, 371, 372, 373], "Bahamas": [308, 309, 311],
    "Cayman Islands": [319], "China": [412, 413, 414], "Japan": [431, 432], "South Korea": [440, 441],
    "India": [419], "Hong Kong": [477], "Australia": [503], "New Zealand": [512], "Indonesia": [525],
    "Malaysia": [533], "Philippines": [548], "Singapore": [563, 564, 565, 566], "Liberia": [636, 637],
    "Marshall Islands": [538], "Brazil": [710], "Argentina": [701], "Chile": [725], "South Africa": [601],
    "Egypt": [622], "United Arab Emirates": [470, 471], "Saudi Arabia": [403], "Israel": [428],
    "Thailand": [567], "Vietnam": [574],
}
_MID_COUNTRY = {mid: c for c, mids in _MID.items() for mid in mids}


def mmsi_info(mmsi) -> dict:
    """{'country': ..., 'type': ...} for a 9-digit MMSI (empty dict if it isn't one)."""
    s = str(mmsi).strip()
    if not re.fullmatch(r"\d{9}", s):
        return {}
    if s.startswith("970"):
        return {"type": "AIS-SART (search and rescue transmitter)"}
    if s.startswith("972"):
        return {"type": "Man overboard device"}
    if s.startswith("974"):
        return {"type": "EPIRB-AIS"}
    if s.startswith("111"):
        kind, mid = "SAR aircraft", s[3:6]
    elif s.startswith("99"):
        kind, mid = "Aid to navigation", s[2:5]
    elif s.startswith("98"):
        kind, mid = "Craft associated with a parent ship", s[2:5]
    elif s.startswith("00"):
        kind, mid = "Coast station", s[2:5]
    elif s.startswith("0"):
        kind, mid = "Group of ships", s[1:4]
    else:
        kind, mid = "Ship", s[:3]
    out = {"type": kind}
    country = _MID_COUNTRY.get(int(mid))
    if country:
        out["country"] = country
    return out


# --------------------------------------------------------------------------- amateur / radio call signs
def _expand(spec: str) -> list[str]:
    """'EA-EH' -> ['EA', ..., 'EH']; plain prefixes unchanged."""
    if "-" not in spec:
        return [spec]
    a, b = spec.split("-")
    return [a[:-1] + chr(c) for c in range(ord(a[-1]), ord(b[-1]) + 1)]


_CALL = {
    "United States": "K N W AA-AL", "Hawaii": "KH6 KH7", "Alaska": "KL7 AL7", "Puerto Rico": "KP4 NP4 WP4",
    "Canada": "VA VE VO VY CY", "United Kingdom": "G M 2E 2M 2W 2I 2D 2J 2U", "Germany": "DA-DR",
    "France": "F", "Italy": "I", "Spain": "EA-EH", "Japan": "JA-JS 7J-7N", "Australia": "VK", "New Zealand": "ZL",
    "Netherlands": "PA-PI", "Belgium": "ON-OT", "Finland": "OH OF OG", "Sweden": "SA-SM 7S 8S",
    "Norway": "LA-LN", "Denmark": "OZ OU-OW 5P 5Q", "Greenland": "OX", "Faroe Islands": "OY",
    "Poland": "SN-SR 3Z", "Czech Republic": "OK OL", "Slovakia": "OM", "Hungary": "HA HG", "Romania": "YO-YR",
    "Bulgaria": "LZ", "Greece": "SV-SZ J4", "Portugal": "CQ-CU", "Ireland": "EI EJ", "Switzerland": "HB HE",
    "Liechtenstein": "HB0", "Austria": "OE", "Russia": "R UA-UI", "Ukraine": "UR-UZ EM-EO", "China": "BA-BZ",
    "Taiwan": "BM BN BO BP BQ BU BV BW BX", "South Korea": "HL DS DT 6K-6N", "India": "VU AT-AW",
    "Brazil": "PP-PY ZV-ZZ", "Argentina": "LO-LW AY AZ", "Chile": "CA-CE XQ XR 3G", "Mexico": "XA-XI 4A-4C 6D-6J",
    "South Africa": "ZR-ZU", "Israel": "4X 4Z", "Turkey": "TA-TC YM", "Singapore": "9V S6", "Malaysia": "9M 9W",
    "Philippines": "DU-DZ 4D-4I", "Thailand": "HS E2", "Indonesia": "YB-YH 7A-7I 8A-8I PK-PO",
    "United Arab Emirates": "A6", "Saudi Arabia": "HZ 7Z 8Z", "Egypt": "SU 6A 6B", "Iceland": "TF",
    "Luxembourg": "LX", "Croatia": "9A", "Slovenia": "S5", "Serbia": "YU YT", "Estonia": "ES", "Latvia": "YL",
    "Lithuania": "LY", "Monaco": "3A", "Malta": "9H", "Cyprus": "5B C4 H2 P3",
}
_CALL_PREFIX: dict[str, str] = {}
for _country, _specs in _CALL.items():
    for _spec in _specs.split():
        for _p in _expand(_spec):
            _CALL_PREFIX[_p] = _country
_MAX_PREFIX = max(len(p) for p in _CALL_PREFIX)
_CALL_RE = re.compile(r"[A-Z0-9]{1,3}[0-9][A-Z0-9]{0,4}[A-Z]")


def callsign_country(call: str) -> Optional[str]:
    """Country of an amateur call sign by its ITU prefix (longest match; 'EA8/G4ABC' -> Spain)."""
    s = str(call).strip().upper()
    if "/" in s:                        # portable prefix (EA8/G4ABC) or suffix (G4ABC/P)
        parts = [p for p in s.split("/") if p and p not in ("P", "M", "MM", "AM", "QRP", "A")]
        if not parts:
            return None
        s = min(parts, key=len)             # the shorter part is the country prefix
    s = re.sub(r"[^A-Z0-9]", "", s)
    for n in range(min(_MAX_PREFIX, len(s)), 0, -1):
        country = _CALL_PREFIX.get(s[:n])
        if country:
            return country
    return None


def is_callsign(text: str) -> bool:
    return bool(_CALL_RE.fullmatch(str(text).strip().upper()))


# --------------------------------------------------------------------------- web pages (opt-in)
def web_url(kind: str, ident: str) -> Optional[str]:
    """A public page about an aircraft / ship / call sign, or None for an unrecognised identifier.

    Identifiers are validated strictly so nothing odd ends up in the URL."""
    ident = str(ident).strip()
    if kind == "aircraft" and re.fullmatch(r"[0-9A-Fa-f]{6}", ident):
        return f"https://globe.adsbexchange.com/?icao={ident.lower()}"
    if kind == "ship" and re.fullmatch(r"\d{9}", ident):
        return f"https://www.marinetraffic.com/en/ais/details/ships/mmsi:{ident}"
    if kind == "callsign" and is_callsign(ident.split("/")[0] if "/" in ident else ident):
        return f"https://www.qrz.com/db/{quote(ident.upper(), safe='')}"
    return None


def describe(kind: str, ident: str) -> str:
    """Short offline description for tooltips and the map ('United States', 'Ship, Panama'...)."""
    if kind == "aircraft":
        return icao_country(ident) or ""
    if kind == "ship":
        info = mmsi_info(ident)
        return ", ".join(v for v in (info.get("type"), info.get("country")) if v)
    if kind == "callsign":
        return callsign_country(ident) or ""
    return ""
