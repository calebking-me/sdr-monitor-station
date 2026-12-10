"""POCSAG pager decoder: 512, 1200 and 2400 baud, numeric and alphanumeric messages.

POCSAG is 2-level FSK (about +-4.5 kHz) on a narrow FM channel. The FM
discriminator output is low-passed and sliced; bits come from run lengths
(each level change re-syncs the bit clock), so all three speeds are decoded
side by side and cheaply. A batch is a 32-bit sync word and 16 codewords of
BCH(31,21) + even parity, which corrects up to two bit errors per codeword.

Capcode = 18-bit address x 8 + the frame (0-7) the address codeword was sent in.
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

import numpy as np
from scipy import signal

from ...activity import csv_safe
from ..api import AUDIO_RATE, INPUT_DISCRIMINATOR, ChannelBlock, Plugin, Setting

SYNC = 0x7CD215D8
IDLE = 0x7A89C197
BCH_POLY = 0x769                  # x^10 + x^9 + x^8 + x^6 + x^5 + x^3 + 1
BAUDS = (512, 1200, 2400)
NUMERIC = "0123456789*U -)("
PREAMBLE_BITS = 576
MAX_MESSAGE_CODEWORDS = 80        # longer than any real page; stops runaway garbage
FUNCTION_NAMES = ("0", "1", "2", "3")


def _popcount(x: int) -> int:
    return bin(x).count("1")


def _remainder(word31: int) -> int:
    """BCH(31,21) remainder of a 31-bit word (bits 30..0)."""
    r = word31
    for i in range(30, 9, -1):
        if r >> i & 1:
            r ^= BCH_POLY << (i - 10)
    return r & 0x3FF


def encode_codeword(data21: int) -> int:
    """The 32-bit codeword for 21 bits (flag + 20): BCH(31,21) check bits and even parity."""
    word31 = (data21 << 10) | _remainder(data21 << 10)
    cw = word31 << 1
    return cw | (_popcount(cw) & 1)


def _syndrome_table() -> dict[int, int]:
    table: dict[int, int] = {}
    for i in range(31):
        table[_remainder(1 << i)] = 1 << i
    for i in range(31):
        for j in range(i + 1, 31):
            table.setdefault(_remainder((1 << i) | (1 << j)), (1 << i) | (1 << j))
    return table


_SYNDROMES = _syndrome_table()


def correct(cw: int) -> tuple[Optional[int], int]:
    """(corrected codeword or None if uncorrectable, number of bits corrected)."""
    word31 = cw >> 1
    fixed_bits = 0
    s = _remainder(word31)
    if s:
        e = _SYNDROMES.get(s)
        if e is None:
            return None, 0
        word31 ^= e
        fixed_bits = _popcount(e)
    fixed = (word31 << 1) | (cw & 1)
    if _popcount(fixed) & 1:                 # parity wrong: the parity bit itself, or a 3rd error
        if fixed_bits >= 2:
            return None, 0
        fixed ^= 1
        fixed_bits += 1
    return fixed, fixed_bits


def _rev4(n: int) -> int:
    return int(f"{n:04b}"[::-1], 2)


def decode_numeric(chunks: list[Optional[int]]) -> str:
    out = []
    for c in chunks:
        if c is None:
            out.append("?????")
            continue
        out.extend(NUMERIC[_rev4((c >> (16 - 4 * k)) & 0xF)] for k in range(5))
    return "".join(out).rstrip()


def decode_alpha(chunks: list[Optional[int]]) -> str:
    bits: list[Optional[int]] = []
    for c in chunks:
        bits.extend([None] * 20 if c is None else [(c >> (19 - k)) & 1 for k in range(20)])
    out = []
    for i in range(0, len(bits) - 6, 7):
        b = bits[i:i + 7]
        if None in b:
            out.append("?")
            continue
        v = sum(bit << k for k, bit in enumerate(b))
        if v in (0, 3, 4, 23):               # NUL, ETX, EOT, ETB: end of message / padding
            if v in (3, 4):
                break
            continue
        ch = chr(v)
        out.append(ch if ch.isprintable() else (" " if v in (9, 10, 13) else "·"))
    return "".join(out).strip()


@dataclass
class Page:
    capcode: int
    function: int
    baud: int
    time: float
    chunks: list = field(default_factory=list)      # 20-bit message words (None = uncorrectable)
    corrected: int = 0                               # bits corrected
    bad: int = 0                                     # uncorrectable codewords

    def kind(self, fmt: str) -> str:
        if not self.chunks:
            return "Tone"
        if fmt in ("numeric", "alpha"):
            return "Numeric" if fmt == "numeric" else "Alpha"
        return "Numeric" if self.function == 0 else "Alpha"

    def text(self, fmt: str) -> str:
        k = self.kind(fmt)
        if k == "Tone":
            return ""
        return decode_numeric(self.chunks) if k == "Numeric" else decode_alpha(self.chunks)


class _Slicer:
    """Bits from the sign of a low-passed discriminator, by run length."""

    def __init__(self, baud: int):
        self.spb = AUDIO_RATE / baud
        n = max(1, int(round(self.spb / 2)))
        self.taps = np.full(n, 1.0 / n)
        self.zi = np.zeros(n - 1)
        # slow running mean removes a DC offset (mistuning); ~30 bits long
        a = 1.0 / (30 * self.spb)
        self.dc_b, self.dc_a = np.array([a]), np.array([1.0, a - 1.0])
        self.dc_zi = np.zeros(1)
        self.level = False
        self.run = 0.0

    def feed(self, x: np.ndarray) -> list[int]:
        y, self.zi = signal.lfilter(self.taps, [1.0], x, zi=self.zi)
        mean, self.dc_zi = signal.lfilter(self.dc_b, self.dc_a, y, zi=self.dc_zi)
        s = (y - mean) > 0
        if not len(s):
            return []
        prev = np.concatenate(([self.level], s[:-1]))
        edges = np.flatnonzero(s != prev)
        out: list[int] = []
        level, run, pos = self.level, self.run, 0
        for e in edges.tolist():
            run += e - pos
            pos = e
            n = int(round(run / self.spb))
            if n > 0:
                out.extend([int(level)] * min(n, 64))
                run = 0.0
            level = not level
        self.run, self.level = run + (len(s) - pos), level
        return out


HUNT, BATCH, NEXT_SYNC = 0, 1, 2


class _Framer:
    """Sync search, batches and codewords for one bit rate; emits Pages."""

    def __init__(self, baud: int, emit: Callable[[Page], None]):
        self.baud = baud
        self.emit = emit
        self.reg = 0
        self.state = HUNT
        self.invert = 0
        self.n = 0
        self.idx = 0
        self.page: Optional[Page] = None
        self.batch_bad = 0
        self.t = 0.0

    def push(self, bits: list[int], t: float) -> None:
        self.t = t
        for b in bits:
            self.reg = ((self.reg << 1) | b) & 0xFFFFFFFF
            if self.state == HUNT:
                if _popcount(self.reg ^ SYNC) <= 2:
                    self._synced(0)
                elif _popcount(self.reg ^ SYNC ^ 0xFFFFFFFF) <= 2:
                    self._synced(0xFFFFFFFF)
                continue
            self.n += 1
            if self.n < 32:
                continue
            self.n = 0
            word = self.reg ^ self.invert
            if self.state == BATCH:
                self._codeword(word)
                self.idx += 1
                if self.idx == 16:
                    self.state = NEXT_SYNC
                    if self.batch_bad > 4:            # mostly garbage: that was not a real sync
                        self._lost(emit=False)
            elif _popcount(word ^ SYNC) <= 3:
                self.state, self.idx, self.batch_bad = BATCH, 0, 0
            else:
                self._lost()

    def _synced(self, invert: int) -> None:
        self.state, self.invert, self.n, self.idx, self.batch_bad = BATCH, invert, 0, 0, 0

    def _lost(self, emit: bool = True) -> None:
        if emit:
            self.flush()
        else:
            self.page = None
        self.state = HUNT

    def _codeword(self, word: int) -> None:
        fixed, nbits = correct(word)
        if fixed is None:
            self.batch_bad += 1
            if self.page is not None:
                self.page.bad += 1
                self.page.chunks.append(None)
            return
        if fixed == IDLE:
            self.flush()
            return
        if not fixed >> 31:                                  # address codeword
            self.flush()
            address = (fixed >> 13) & 0x3FFFF
            self.page = Page((address << 3) | (self.idx // 2), (fixed >> 11) & 3, self.baud, self.t,
                             corrected=nbits)
        elif self.page is not None:
            self.page.chunks.append((fixed >> 11) & 0xFFFFF)
            self.page.corrected += nbits
            if len(self.page.chunks) > MAX_MESSAGE_CODEWORDS:
                self.flush()

    def flush(self) -> None:
        page, self.page = self.page, None
        if page is None:
            return
        if page.chunks and page.bad * 2 > len(page.chunks):  # more garbage than message
            return
        self.emit(page)


class PocsagPlugin(Plugin):
    id = "pocsag"
    name = "POCSAG"
    description = ("Decodes POCSAG pager messages (512, 1200 and 2400 baud) on FM channels. Can save them to "
                   "a CSV file and alert on capcodes or keywords.")
    version = "1.0"
    input = INPUT_DISCRIMINATOR
    modes = ("FM",)
    columns = (("time", "Time"), ("channel", "Channel"), ("capcode", "Capcode"), ("function", "Func"),
               ("type", "Type"), ("baud", "Baud"), ("message", "Message"))
    settings = (
        Setting("format", "Message format", "choice", "auto",
                "Auto: function 0 is numeric, the others alphanumeric (the usual convention).",
                choices=(("auto", "Automatic"), ("numeric", "Always numeric"), ("alpha", "Always alphanumeric"))),
        Setting("alert_capcodes", "Alert on capcodes", "text", "",
                "Comma-separated capcodes or ranges, e.g. 1234567, 2000000-2000999"),
        Setting("alert_keywords", "Alert on keywords", "text", "",
                "Comma-separated words or phrases; a message containing any of them (any case) alerts"),
        Setting("csv", "Save messages to CSV", "bool", False,
                "One file per day in the recordings folder, sub-folder 'pocsag'"),
        Setting("ignore_squelch", "Decode while the squelch is closed", "bool", False,
                "Normally only blocks with the squelch open are decoded, which avoids false pages from noise"),
    )

    def __init__(self, host):
        super().__init__(host)
        self._chans: dict[str, list[tuple[_Slicer, _Framer]]] = {}
        self._names: dict[str, tuple[str, float]] = {}
        self._capcodes: list[tuple[int, int]] = []
        self._keywords: list[str] = []
        self.settings_changed()

    # ------------------------------------------------------------ settings
    def settings_changed(self) -> None:
        self._capcodes = parse_capcodes(self.host.setting("alert_capcodes"))
        self._keywords = [k.strip().lower() for k in str(self.host.setting("alert_keywords")).split(",")
                          if k.strip()]

    # ------------------------------------------------------------ decoding
    def process(self, block: ChannelBlock) -> None:
        if not block.squelch_open and not self.host.setting("ignore_squelch"):
            return
        self._names[block.channel_id] = (block.channel_name, block.frequency)
        decoders = self._chans.get(block.channel_id)
        if decoders is None:
            cid = block.channel_id
            decoders = self._chans[cid] = [(_Slicer(b), _Framer(b, lambda p, cid=cid: self._page(cid, p)))
                                           for b in BAUDS]
        x = np.asarray(block.samples, dtype=np.float64)
        for slicer, framer in decoders:
            framer.push(slicer.feed(x), block.time)

    def channel_removed(self, channel_id: str) -> None:
        for _, framer in self._chans.pop(channel_id, []):
            framer.flush()

    def stop(self) -> None:
        for cid in list(self._chans):
            self.channel_removed(cid)

    # ------------------------------------------------------------ output
    def _page(self, cid: str, page: Page) -> None:
        name, freq = self._names.get(cid, (cid, 0.0))
        fmt = self.host.setting("format")
        text = page.text(fmt)
        alert = self._alert_reason(page.capcode, text)
        rec = {"time": datetime.fromtimestamp(page.time).strftime("%H:%M:%S"), "channel": name,
               "frequency": round(freq / 1e6, 5), "capcode": f"{page.capcode:07d}",
               "function": FUNCTION_NAMES[page.function], "type": page.kind(fmt), "baud": page.baud,
               "message": text, "errors": page.corrected + page.bad, "alert": bool(alert)}
        self.host.publish(rec)
        if alert:
            self.host.alert(f"{page.capcode:07d} ({name}): {text[:150] or 'tone'}")
        if self.host.setting("csv"):
            self._csv(page.time, rec)

    def _alert_reason(self, capcode: int, text: str) -> str:
        if any(lo <= capcode <= hi for lo, hi in self._capcodes):
            return "capcode"
        low = text.lower()
        for k in self._keywords:
            if k in low:
                return "keyword"
        return ""

    def _csv(self, t: float, rec: dict) -> None:
        try:
            path = Path(self.host.data_dir()) / f"pocsag_{datetime.fromtimestamp(t):%Y-%m-%d}.csv"
            new = not path.exists()
            with open(path, "a", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                if new:
                    w.writerow(["date", "time", "channel", "frequency_mhz", "capcode", "function", "type",
                                "baud", "message"])
                w.writerow([csv_safe(v) for v in (datetime.fromtimestamp(t).strftime("%Y-%m-%d"), rec["time"],
                                                  rec["channel"], rec["frequency"], rec["capcode"],
                                                  rec["function"], rec["type"], rec["baud"], rec["message"])])
        except OSError as e:
            self.host.message(f"cannot write the CSV file: {e}")


_RANGE_RE = re.compile(r"^\s*(\d{1,8})\s*(?:-\s*(\d{1,8})\s*)?$")


def parse_capcodes(text: str) -> list[tuple[int, int]]:
    """'1234567, 2000000-2000999' -> [(1234567, 1234567), (2000000, 2000999)]; junk is ignored."""
    out = []
    for part in str(text or "").split(","):
        m = _RANGE_RE.match(part)
        if m:
            lo = int(m.group(1))
            hi = int(m.group(2)) if m.group(2) else lo
            out.append((min(lo, hi), max(lo, hi)))
    return out


# ---------------------------------------------------------------------------- test signals

def encode(pages: list[tuple[int, str, str]], function: Optional[int] = None) -> list[int]:
    """Bits of a POCSAG transmission: [(capcode, text, 'numeric' | 'alpha' | 'tone'), ...]."""
    words: list[int] = []
    for capcode, text, kind in pages:
        frame = capcode & 7
        func = function if function is not None else (0 if kind == "numeric" else 3 if kind == "alpha" else 1)
        while len(words) % 16 != frame * 2:            # an address goes in its own frame
            words.append(IDLE)
        words.append(encode_codeword(((capcode >> 3) << 2) | func))
        for chunk in _message_chunks(text, kind):
            words.append(encode_codeword((1 << 20) | chunk))
    words.append(IDLE)
    while len(words) % 16:
        words.append(IDLE)
    bits = [(i + 1) % 2 for i in range(PREAMBLE_BITS)]   # 1010...
    for b in range(0, len(words), 16):
        for w in [SYNC] + words[b:b + 16]:
            bits.extend((w >> (31 - k)) & 1 for k in range(32))
    return bits


def _message_chunks(text: str, kind: str) -> list[int]:
    if kind == "tone":
        return []
    if kind == "numeric":
        vals = [_rev4(NUMERIC.index(c)) for c in text]
        while len(vals) % 5:
            vals.append(_rev4(NUMERIC.index(" ")))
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
