"""A POCSAG transmitter, for tests and the self-test."""

from __future__ import annotations

from typing import Optional

import numpy as np

from . import code as K
from .text import NUMERIC, rev4

AUDIO_RATE = 48_000
PREAMBLE_BITS = 576


def encode(pages: list[tuple[int, str, str]], function: Optional[int] = None) -> list[int]:
    """Bits of a POCSAG transmission: [(capcode, text, 'numeric' | 'alpha' | 'tone'), ...]."""
    words: list[int] = []
    for capcode, text, kind in pages:
        frame = capcode & 7
        func = function if function is not None else (0 if kind == "numeric" else 3 if kind == "alpha" else 1)
        while len(words) % 16 != frame * 2:            # an address goes in its own frame
            words.append(K.IDLE)
        words.append(K.encode_codeword(((capcode >> 3) << 2) | func))
        for chunk in message_chunks(text, kind):
            words.append(K.encode_codeword((1 << 20) | chunk))
    words.append(K.IDLE)
    while len(words) % 16:
        words.append(K.IDLE)
    bits = [(i + 1) % 2 for i in range(PREAMBLE_BITS)]   # 1010...
    for b in range(0, len(words), 16):
        for w in [K.SYNC] + words[b:b + 16]:
            bits.extend((w >> (31 - k)) & 1 for k in range(32))
    return bits


def message_chunks(text: str, kind: str) -> list[int]:
    """The 20-bit data fields of a message."""
    if kind == "tone":
        return []
    if kind == "numeric":
        vals = [rev4(NUMERIC.index(c)) for c in text]
        while len(vals) % 5:
            vals.append(rev4(NUMERIC.index(" ")))
        return [sum(v << (16 - 4 * k) for k, v in enumerate(vals[i:i + 5])) for i in range(0, len(vals), 5)]
    bits = []
    for ch in text + "\x04":
        v = ord(ch) & 0x7F
        bits.extend((v >> k) & 1 for k in range(7))
    while len(bits) % 20:
        bits.append(0)
    return [sum(b << (19 - k) for k, b in enumerate(bits[i:i + 20])) for i in range(0, len(bits), 20)]


def fsk(bits: list[int], baud: int, rate: int = AUDIO_RATE) -> np.ndarray:
    """+-1 NRZ waveform (1 = -1, i.e. the lower frequency, as transmitters do), smoothed a little."""
    spb = rate / baud
    idx = (np.arange(int(len(bits) * spb)) / spb).astype(np.int64)
    x = np.where(np.asarray(bits)[idx] == 1, -1.0, 1.0)
    k = max(1, int(spb / 8))
    return np.convolve(x, np.ones(k) / k, mode="same")
