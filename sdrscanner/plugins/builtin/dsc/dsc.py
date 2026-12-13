"""DSC calls (ITU-R M.493): phasing, time diversity, the common call formats; and an encoder.

The 10-bit character code is shared with ATIS (sdrscanner.plugins.builtin.atis.code).
"""

from __future__ import annotations

from typing import Optional

import numpy as np

from ..atis.code import decode_bits, ecc, symbol_bits

DX_PHASING = 125
RX_PHASING = tuple(range(111, 103, -1))           # 111 ... 104
EOS_CODES = {117: "acknowledgement requested", 122: "acknowledgement", 127: "end"}
FORMATS = {102: "geographic area", 112: "distress", 114: "group", 116: "all ships", 120: "individual",
           123: "individual (semi-auto)"}
CATEGORIES = {100: "routine", 108: "safety", 110: "urgency", 112: "distress"}
NATURE = {100: "fire, explosion", 101: "flooding", 102: "collision", 103: "grounding", 104: "listing, capsizing",
          105: "sinking", 106: "disabled and adrift", 107: "undesignated", 108: "abandoning ship",
          109: "piracy / armed robbery", 110: "man overboard", 112: "EPIRB emission"}
TELECOMMANDS = {100: "F3E/G3E all modes TP", 101: "F3E/G3E duplex TP", 103: "polling", 104: "unable to comply",
                105: "end of call", 106: "data", 109: "J3E TP", 110: "distress acknowledgement",
                112: "distress relay", 113: "F1B/J2B TTY-FEC", 115: "F1B/J2B TTY-ARQ", 118: "test",
                121: "position update", 126: "no information"}
LAGS = (2, 4)                                      # RX repeat this many DX/RX pairs after the DX copy


def digits(chars) -> str:
    return "".join(f"{c % 100:02d}" for c in chars)


def mmsi_of(chars) -> str:
    return digits(chars)[:9]


def position_of(chars) -> Optional[str]:
    d = digits(chars)
    if len(d) != 10 or d == "9999999999":
        return None
    quad, lat_d, lat_m, lon_d, lon_m = int(d[0]), d[1:3], d[3:5], d[5:8], d[8:10]
    ns = "S" if quad in (2, 3) else "N"
    ew = "W" if quad in (1, 3) else "E"
    return f"{int(lat_d)}°{lat_m}'{ns} {int(lon_d)}°{lon_m}'{ew}"


def interpret(content: list[int]) -> dict:
    """Fields of a call from its content characters (format specifier first, EOS last)."""
    out: dict = {}
    f = content[0]
    out["format"] = FORMATS.get(f, f"format {f}")
    i = 1
    if i < len(content) and content[i] == f:          # the format specifier is sent twice
        i += 1
    body = content[i:]
    try:
        if f == 112:
            out["from"] = mmsi_of(body[0:5])
            out["category"] = "distress"
            out["nature"] = NATURE.get(body[5], str(body[5]))
            out["position"] = position_of(body[6:11]) or "unknown"
            t = digits(body[11:13])
            out["time"] = f"{t[:2]}:{t[2:]} UTC" if t != "8888" else ""
            out["telecommand"] = TELECOMMANDS.get(body[13], "")
        elif f == 116:
            out["category"] = CATEGORIES.get(body[0], str(body[0]))
            out["from"] = mmsi_of(body[1:6])
            out["telecommand"] = TELECOMMANDS.get(body[6], str(body[6]))
        elif f in (102, 114, 120, 123):
            if f == 102:
                out["to"] = "area " + (position_of(body[0:5]) or digits(body[0:5]))
            else:
                out["to"] = mmsi_of(body[0:5])
            out["category"] = CATEGORIES.get(body[5], str(body[5]))
            out["from"] = mmsi_of(body[6:11])
            out["telecommand"] = TELECOMMANDS.get(body[11], str(body[11]))
            if len(body) > 18 and body[12] != 126:
                freq = digits(body[13:16])
                if freq.isdigit() and freq[0] in "0123456789":
                    out["channel"] = freq
    except IndexError:
        out["truncated"] = True
    out["eos"] = EOS_CODES.get(content[-1], "")
    return out


# ------------------------------------------------------------------ framing
def _sym(bits, pos):
    if pos < 0 or pos + 10 > len(bits):
        return None
    v, ok = decode_bits([int(b) for b in bits[pos:pos + 10]])
    return v, ok


def find_calls(bits: np.ndarray) -> list[dict]:
    """Every DSC call in a bit stream: {"content": [...], "ecc_ok": bool, "certain": bool, "end": bit index}."""
    out = []
    n = len(bits)
    p = 0
    while p < n - 200:
        s = _sym(bits, p)
        if not (s and s[1] and s[0] == DX_PHASING):
            p += 1
            continue
        nxt = _sym(bits, p + 20)
        rx = _sym(bits, p + 10)
        if not (nxt and nxt[1] and nxt[0] == DX_PHASING and rx and rx[1] and rx[0] in RX_PHASING):
            p += 1
            continue
        # Walk to the first DX slot that is not phasing.
        q = p
        while True:
            s = _sym(bits, q)
            if s is None or not (s[1] and s[0] == DX_PHASING):
                break
            q += 20
        call = _read(bits, q)
        if call is not None:
            out.append(call)
            p = call["end"]
        else:
            p = q
    return out


def _read(bits, start: int) -> Optional[dict]:
    best = None
    for lag in LAGS:
        content, certain_all, agree = [], True, 0
        for k in range(60):
            dx = _sym(bits, start + 20 * k)
            rx = _sym(bits, start + 20 * (k + lag) + 10)
            cands = [c for c in (dx, rx) if c is not None and c[1]]
            if not cands:
                if dx is None:
                    break
                content.append(dx[0])
                certain_all = False
            else:
                content.append(cands[0][0])
                if len(cands) == 2 and cands[0][0] == cands[1][0]:
                    agree += 1
                elif len(cands) == 1:
                    certain_all = False
            if len(content) >= 3 and content[-1] in EOS_CODES:
                # The EOS is sent three times; the ECC follows it.
                e = _sym(bits, start + 20 * (k + 1))
                if e is None:
                    break
                ecc_val = e[0]
                fmt_once = content[1:] if len(content) > 1 and content[1] == content[0] else content
                ok = ecc(fmt_once) == ecc_val
                cand = {"content": content, "ecc_ok": ok, "certain": certain_all and ok, "agree": agree,
                        "end": start + 20 * (k + lag + 2)}
                if best is None or (cand["ecc_ok"], cand["agree"]) > (best["ecc_ok"], best["agree"]):
                    best = cand
                break
    if best is None or best["content"][0] not in FORMATS:
        return None
    return best


# ------------------------------------------------------------------ encoding (test signals)
def call_bits(content: list[int], dots: int = 20) -> list[int]:
    """Dotting, phasing and the content in M.493 time diversity (RX two pairs after DX), then ECC."""
    fmt_once = content[1:] if len(content) > 1 and content[1] == content[0] else content
    body = list(content) + [ecc(fmt_once)]
    dx = [DX_PHASING] * 6 + body + [content[-1]] * 2
    nslots = len(dx) + 2
    rx_stream = list(RX_PHASING) + body
    stream = []
    for j in range(nslots):
        stream.append(dx[j] if j < len(dx) else content[-1])
        stream.append(rx_stream[j] if j < len(rx_stream) else content[-1])
    bits = [(i + 1) % 2 for i in range(dots)]
    for c in stream:
        bits += symbol_bits(c)
    return bits


def mmsi_chars(mmsi: str) -> list[int]:
    d = (mmsi + "0")[:10]
    return [int(d[i:i + 2]) for i in range(0, 10, 2)]
