"""4-level FSK frame-sync search for P25 Phase 1, NXDN and dPMR (discriminator samples at 48 kHz).

Dibit to symbol: 01 = +3, 00 = +1, 10 = -1, 11 = -3 (the common mapping of these systems).
"""

from __future__ import annotations

import numpy as np

DIBIT_SYM = {1: 3, 0: 1, 2: -1, 3: -3}
SYM_DIBIT = {v: k for k, v in DIBIT_SYM.items()}

# name -> (sync word, number of bits, symbol rate)
SYNCS = {
    "P25": (0x5575F5FF77FF, 48, 4800),
    "NXDN48": (0xCDF59, 20, 2400),
    "NXDN96": (0xCDF59, 20, 4800),
    "dPMR": (0x57FF5F75D577, 48, 2400),
}
P25_DUID = {0: "header (HDU)", 3: "terminator (TDU)", 5: "voice (LDU1)", 7: "trunking control (TSDU)",
            10: "voice (LDU2)", 12: "packet data (PDU)", 15: "terminator with link control"}


def word_symbols(word: int, nbits: int) -> list[int]:
    return [DIBIT_SYM[(word >> (nbits - 2 - 2 * i)) & 3] for i in range(nbits // 2)]


def symbols_from(x: np.ndarray, start: float, sps: float, n: int, scale: float) -> list[int]:
    """Slice n symbols (at their centres) into -3/-1/+1/+3 with the outer level `scale`."""
    out = []
    for k in range(n):
        i = int(start + k * sps)
        if i >= len(x):
            break
        v = x[i] / scale * 3
        out.append(min((3, 1, -1, -3), key=lambda s: abs(s - v)))
    return out


def find_syncs(x: np.ndarray, rate: float, systems=("P25", "NXDN48", "NXDN96", "dPMR"), thr: float = 0.8):
    """[(system, sample index of the first symbol after the sync, outer level)] for every sync found."""
    hits = []
    for name in systems:
        word, nbits, baud = SYNCS[name]
        sps = rate / baud
        tmpl = np.array(word_symbols(word, nbits), float)
        L = len(tmpl)
        span = int(round(L * sps))
        if len(x) < span + 1:
            continue
        need = thr if nbits >= 48 else max(thr, 0.95)     # a short sync word turns up in random data
        # Correlate at symbol spacing for every sample offset.
        idx = (np.arange(L) * sps).round().astype(int)
        n = len(x) - span
        mat = np.stack([x[i:i + n] for i in idx])          # L x n
        num = tmpl @ mat
        den = np.sqrt((mat ** 2).sum(axis=0) * (tmpl ** 2).sum()) + 1e-12
        c = num / den
        i = 0
        while i < n:
            if c[i] > need:
                j = i + int(np.argmax(c[i:i + int(sps)]))
                # The sync's +-3 symbols give the outer level.
                scale = float(np.mean(np.abs(mat[:, j])))
                hits.append((name, j + int(round(L * sps)), scale, float(c[j])))
                i = j + span
            else:
                i += 1
    # Prefer the best of overlapping NXDN rates.
    hits.sort(key=lambda h: h[1])
    return hits


def p25_nid(x: np.ndarray, pos: int, scale: float, rate: float) -> tuple[int, int]:
    """(NAC, DUID) from the 16 data bits of the NID that follows a P25 frame sync.

    The NID is 64 bits (32 dibits) after the 24-dibit sync; a status symbol sits at dibit 35 of the frame,
    i.e. after the 11th NID dibit. Only the first 8 dibits (NAC 12 bits, DUID 4) are needed here; the BCH
    parity is not checked, so the caller confirms a value by seeing it in more than one frame.
    """
    syms = symbols_from(x, pos + rate / 4800 / 2, rate / 4800, 8, scale)
    bits = []
    for s in syms:
        d = SYM_DIBIT[s]
        bits += [d >> 1, d & 1]
    v = 0
    for b in bits:
        v = (v << 1) | b
    return v >> 4, v & 0xF


def fsk4_signal(dibits: list[int], baud: float, rate: int = 48000, dev_unit: float = 0.25) -> np.ndarray:
    """Discriminator-level 4FSK test signal (rectangular, lightly smoothed)."""
    sps = rate / baud
    n = int(len(dibits) * sps)
    idx = np.minimum((np.arange(n) / sps).astype(int), len(dibits) - 1)
    y = np.array([DIBIT_SYM[d] for d in dibits], float)[idx] * dev_unit
    k = max(1, int(sps / 3))
    return np.convolve(y, np.ones(k) / k, "same").astype(np.float32)


def word_dibits(word: int, nbits: int) -> list[int]:
    return [(word >> (nbits - 2 - 2 * i)) & 3 for i in range(nbits // 2)]
