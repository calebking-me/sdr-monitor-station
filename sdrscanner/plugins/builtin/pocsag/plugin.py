"""POCSAG pager decoder: 512, 1200 and 2400 baud, numeric and alphanumeric messages.

The FM discriminator output goes to one receiver per bit rate (receiver.py: bit
clock, integrate-and-dump, soft bits) and its framer (framer.py: sync, batches,
pages); code words are decoded with errors and erasures (code.py) and messages
turned into text, with doubtful characters marked (text.py).
"""

from __future__ import annotations

import csv
import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Optional

import numpy as np

from sdrscanner.plugins.api import (
    INPUT_DISCRIMINATOR, MARKS, ChannelBlock, Plugin, Setting, csv_safe, in_ranges, parse_ranges, spans,
    word_wrap_setting,
)

from .framer import Framer, RawPage
from .receiver import BitReceiver
from .signals import encode, fsk
from .text import ALPHA_CHANCE, CHARSETS, alpha_score, alpha_text, numeric_score, numeric_text

BAUDS = (512, 1200, 2400)
CSV_HEADER = ["date", "time", "channel", "frequency_mhz", "capcode", "function", "type", "baud", "message",
              "quality", "doubtful_characters"]
OFFSET_HINT_S = 600.0             # at most one mistuning hint per channel in this time
MAX_REPEATS_KEPT = 500
MIN_FRAGMENT = 6                  # trusted characters a message without its address needs to be shown


def _baud_setting(baud: int) -> Setting:
    return Setting(f"baud_{baud}", f"Decode {baud} baud", "bool", True,
                   "Turn off speeds not used where you listen: saves processing" if baud == 512 else "")


@dataclass
class _Chan:
    cid: str
    name: str
    frequency: float
    decoders: list = field(default_factory=list)      # [(BitReceiver, Framer)]
    next_start: Optional[int] = None
    active: bool = False
    hinted: float = -1e9


@dataclass
class _Seen:
    time: float
    key: str
    damaged: bool
    text: str
    flags: list


class PocsagPlugin(Plugin):
    id = "pocsag"
    name = "POCSAG"
    description = ("Decodes POCSAG pager messages (512, 1200 and 2400 baud) on FM channels, with strong error "
                   "correction; doubtful characters are underlined. Can save messages to a CSV file and alert on "
                   "capcodes or keywords.")
    version = "2.0"
    api_version = 2
    input = INPUT_DISCRIMINATOR
    modes = ("FM",)
    columns = (("time", "Time"), ("channel", "Channel"), ("capcode", "Capcode"), ("function", "Func"),
               ("type", "Type"), ("baud", "Baud"), ("quality", "Quality"), ("message", "Message"))
    settings = (
        Setting("decode_when", "Decode", "choice", "always",
                "Pager signals are found reliably in noise, so decoding all the time catches weak pagers "
                "that never open the squelch",
                choices=(("always", "All the time"), ("signal", "While a signal is above the squelch level"),
                         ("squelch", "While the squelch is open"))),
        _baud_setting(512),
        _baud_setting(1200),
        _baud_setting(2400),
        Setting("correction", "Error correction", "choice", "soft",
                "Best: uses how clearly each bit was received, fills in erased bits and picks the reading "
                "that makes sense; anything it isn't sure of is underlined. Strict: only the standard "
                "correction of up to 2 bits per code word; damaged code words are shown as ?",
                choices=(("soft", "Best (doubtful characters underlined)"), ("strict", "Strict"))),
        Setting("damaged", "Messages with damaged parts", "choice", "show", "",
                choices=(("show", "Show them, damaged parts underlined"), ("hide", "Hide them"))),
        Setting("format", "Message format", "choice", "auto",
                "Auto: function 0 is numeric, the others alphanumeric (the usual convention).",
                choices=(("auto", "Automatic"), ("numeric", "Always numeric"), ("alpha", "Always alphanumeric"))),
        Setting("charset", "Character set", "choice", "ascii",
                "Pagers in some countries send national letters in place of [ \\ ] { | } ~",
                choices=(("ascii", "ASCII (English)"), ("german", "German: Ä Ö Ü ä ö ü ß §"),
                         ("swedish", "Swedish / Finnish: Ä Ö Å ä ö å"),
                         ("danish", "Danish / Norwegian: Æ Ø Å æ ø å"))),
        Setting("tone_only", "Show tone-only pages", "bool", True, "Pages without a message"),
        Setting("only_capcodes", "Only show capcodes", "text", "",
                "Comma-separated capcodes or ranges, e.g. 1234567, 2000000-2000999 (empty = all)"),
        Setting("hide_capcodes", "Hide capcodes", "text", "", "Capcodes or ranges never shown"),
        Setting("repeats", "Hide repeats within (seconds)", "int", 0,
                "The same message to the same capcode again within this time is shown once; a clean "
                "repeat replaces a damaged first copy. 0 = show every one",
                minimum=0, maximum=3600),
        Setting("alert_capcodes", "Alert on capcodes", "text", "",
                "Comma-separated capcodes or ranges, e.g. 1234567, 2000000-2000999"),
        Setting("alert_keywords", "Alert on keywords", "text", "",
                "Comma-separated words or phrases; a message containing any of them (any case) alerts"),
        Setting("whole_words", "Keywords match whole words only", "bool", False,
                "FIRE then doesn't match FIREWORKS"),
        Setting("csv", "Save messages to CSV", "bool", False,
                "One file per day, pocsag_YYYY-MM-DD.csv, in the folder below"),
        Setting("csv_folder", "CSV folder", "text", "",
                "Empty = the 'pocsag' folder in the recordings folder"),
        word_wrap_setting(True),
    )

    def __init__(self, host):
        super().__init__(host)
        self._chans: dict[str, _Chan] = {}
        self._seen: dict[tuple, list[_Seen]] = {}
        self._pages = 0
        self._keys = uuid.uuid4().hex[:8]      # row keys unique across restarts of the plugin
        self._csv_problem = ""
        self.settings_changed()

    # ------------------------------------------------------------ settings
    def settings_changed(self) -> None:
        s = self.host.setting
        self._bauds = [b for b in BAUDS if s(f"baud_{b}")]
        self._soft = s("correction") != "strict"
        self._alert_caps = parse_ranges(s("alert_capcodes"))
        self._only = parse_ranges(s("only_capcodes"))
        self._hide = parse_ranges(s("hide_capcodes"))
        words = [k.strip() for k in str(s("alert_keywords")).split(",") if k.strip()]
        if s("whole_words"):
            self._keywords = [re.compile(r"(?<!\w)" + re.escape(k) + r"(?!\w)", re.IGNORECASE) for k in words]
        else:
            self._keywords = [re.compile(re.escape(k), re.IGNORECASE) for k in words]
        self._csv_problem = ""
        for cid in list(self._chans):             # decoders depend on the speeds and correction setting
            self._finish(cid)
            self._chans[cid].decoders = []

    # ------------------------------------------------------------ decoding
    def process(self, block: ChannelBlock) -> None:
        when = self.host.setting("decode_when")
        receiving = (when == "always" or (when == "signal" and block.carrier)
                     or (when == "squelch" and block.squelch_open))
        ch = self._chans.get(block.channel_id)
        if not receiving:
            if ch is not None and ch.active:
                self._finish(block.channel_id)
            return
        if ch is None:
            ch = self._chans[block.channel_id] = _Chan(block.channel_id, block.channel_name, block.frequency)
        ch.name, ch.frequency = block.channel_name, block.frequency
        if not ch.decoders:
            cid = block.channel_id
            ch.decoders = [(BitReceiver(b), Framer(b, lambda page, cid=cid: self._page(cid, page), self._soft,
                                                   self._numeric))
                           for b in self._bauds]
        if ch.next_start is not None and block.start != ch.next_start:
            self._finish(block.channel_id)                     # samples were lost: start again
        ch.next_start = block.start + len(block.samples)
        ch.active = True
        x = np.asarray(block.samples, dtype=np.float64)
        for rx, fr in ch.decoders:
            bits, rels = rx.feed(x)
            fr.push(bits, rels, block.time)
            rx.lock(fr.locked)
            if fr.locked:
                self._offset_hint(ch, rx, block)

    def _finish(self, cid: str) -> None:
        """The signal stopped or broke off: finish the pages in progress, start the receivers again."""
        ch = self._chans.get(cid)
        if ch is None:
            return
        for rx, fr in ch.decoders:
            fr.flush()
            rx.reset()
        ch.active = False
        ch.next_start = None

    def channel_removed(self, channel_id: str) -> None:
        self._finish(channel_id)
        self._chans.pop(channel_id, None)

    def stop(self) -> None:
        for cid in list(self._chans):
            self.channel_removed(cid)

    def _offset_hint(self, ch: _Chan, rx: BitReceiver, block: ChannelBlock) -> None:
        """Tell the user when a pager is received well off the channel's centre (and how to fix it)."""
        offset = rx.offset * block.deviation_hz
        limit = 600.0 if block.deviation_hz <= 2_500.0 else 1_500.0
        now = time.monotonic()
        if abs(offset) < limit or now - ch.hinted < OFFSET_HINT_S:
            return
        ch.hinted = now
        fix = round(offset / 50.0) * 50
        self.host.message(f"{ch.name}: the pager signal is about {abs(fix):.0f} Hz "
                          f"{'above' if offset > 0 else 'below'} the channel's centre. Setting the channel's "
                          f"fine tune to {fix:+.0f} Hz (or correcting the radio's PPM) makes decoding more "
                          f"reliable.")

    # ------------------------------------------------------------ pages
    def _numeric(self, page: RawPage) -> bool:
        """Is the page's message numeric? By the format setting, else by the function (0 = numeric);
        when the address word is doubtful (so is its function), by which reading looks like text."""
        fmt = self.host.setting("format")
        if fmt != "auto":
            return fmt == "numeric"
        if page.address is not None and page.address.certain:
            return page.function == 0
        # How far above chance each reading is (random digits are "ordinary" 13 times in 16;
        # see text.char_weight for characters); the guessed function tips the balance.
        numeric = (numeric_score(page.words) - 13 / 16) / (3 / 16)
        alpha = (alpha_score(page.words, fragment=True) - ALPHA_CHANCE) / (1 - ALPHA_CHANCE)
        prior = 0.3 if page.address is not None and page.function == 0 else -0.3
        return numeric + prior > alpha

    def _page(self, cid: str, page: RawPage) -> None:
        ch = self._chans.get(cid)
        name, freq = (ch.name, ch.frequency) if ch is not None else (cid, 0.0)
        s = self.host.setting
        if not page.words:
            kind, text, flags = "Tone", "", []
        elif self._numeric(page):
            kind = "Numeric"
            text, flags = numeric_text(page.words, guess=self._soft)
        else:
            kind = "Alpha"
            text, flags = alpha_text(page.words, s("charset") if s("charset") in CHARSETS else "ascii",
                                     fragment=page.address is None, guess=self._soft,
                                     maybe_shifted=page.address is not None and not page.address.certain)
        if page.cut and page.words:
            text, flags = text + "…", list(flags) + [True]       # the end of the message may be missing
        capcode = page.capcode
        address_doubtful = page.address is None or not page.address.certain
        damaged = address_doubtful or any(flags)
        if address_doubtful and (not any(d.certain for d in page.words) or (flags and all(flags))):
            return                                             # nothing in it can be trusted
        if page.address is None and sum(1 for f in flags if not f) < MIN_FRAGMENT:
            return                                             # a scrap of a message whose start was lost
        if kind == "Tone" and not s("tone_only"):
            return
        if damaged and s("damaged") == "hide":
            return
        if self._only and (capcode is None or not in_ranges(capcode, self._only)):
            return
        if capcode is not None and in_ranges(capcode, self._hide):
            return
        decoded = ([page.address] if page.address is not None else []) + page.words
        fixed = sum(d.fixed for d in decoded if d.certain)
        quality = "damaged" if damaged else f"fixed {fixed}" if fixed else "good"
        key = self._repeat_key(capcode, text, flags, damaged, page.time)
        if key is None:
            return                                             # a repeat: already shown
        cap_text = f"{capcode:07d}" if capcode is not None else "???????"
        reason = self._alert_reason(capcode, text)
        marks = {}
        if flags and any(flags):
            marks["message"] = spans(flags)
        if address_doubtful:
            marks["capcode"] = [(0, len(cap_text))]
            marks["function"] = [(0, 1)]
        rec = {"_key": key, "time": datetime.fromtimestamp(page.time).strftime("%H:%M:%S"), "channel": name,
               "frequency": round(freq / 1e6, 5), "capcode": cap_text,
               "function": str(page.function) if page.address is not None else "?", "type": kind,
               "baud": page.baud, "quality": quality, "message": text, "errors": fixed, "alert": bool(reason),
               MARKS: marks}
        self.host.publish(rec)
        if reason:
            doubt = " (partly unreadable)" if damaged else ""
            self.host.alert(f"{cap_text} ({name}): {text[:150] or 'tone'}{doubt}")
        if s("csv"):
            self._csv(page.time, rec, flags)

    def _repeat_key(self, capcode: Optional[int], text: str, flags: list, damaged: bool, t: float
                    ) -> Optional[str]:
        """The row key for a page, the key of the earlier copy it improves on, or None for a repeat."""
        self._pages += 1
        key = f"{self._keys}-{self._pages}"
        window = int(self.host.setting("repeats"))
        if window <= 0 or capcode is None:
            return key
        now = t
        seen = [e for e in self._seen.get(capcode, []) if now - e.time <= window]
        for e in seen:
            if not _same_message(e.text, e.flags, text, flags):
                continue
            if e.damaged and not damaged:                      # a clean copy replaces a damaged one
                e.damaged, e.text, e.flags, e.time = False, text, flags, now
                self._seen[capcode] = seen
                return e.key
            return None
        seen.append(_Seen(now, key, damaged, text, flags))
        self._seen[capcode] = seen[-20:]
        if len(self._seen) > MAX_REPEATS_KEPT:
            self._seen.pop(next(iter(self._seen)))
        return key

    def _alert_reason(self, capcode: Optional[int], text: str) -> str:
        if capcode is not None and in_ranges(capcode, self._alert_caps):
            return "capcode"
        for k in self._keywords:
            if k.search(text):
                return "keyword"
        return ""

    # ------------------------------------------------------------ CSV
    def _csv_dir(self) -> Optional[Path]:
        folder = str(self.host.setting("csv_folder")).strip()
        if not folder:
            return Path(self.host.data_dir())
        path = Path(folder).expanduser()
        if not path.is_absolute():
            raise OSError(f"the CSV folder must be a full path: {folder}")
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _csv(self, t: float, rec: dict, flags: list) -> None:
        try:
            folder = self._csv_dir()
            day = datetime.fromtimestamp(t).strftime("%Y-%m-%d")
            path = _csv_file(folder, day)
            new = not path.exists()
            doubtful = ",".join(f"{a + 1}-{b}" if b - a > 1 else f"{a + 1}" for a, b in spans(flags))
            with open(path, "a", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                if new:
                    w.writerow(CSV_HEADER)
                w.writerow([csv_safe(v) for v in (day, rec["time"], rec["channel"], rec["frequency"],
                                                  rec["capcode"], rec["function"], rec["type"], rec["baud"],
                                                  rec["message"], rec["quality"], doubtful)])
        except OSError as e:
            if str(e) != self._csv_problem:                    # once per problem, not per page
                self._csv_problem = str(e)
                self.host.message(f"cannot write the CSV file: {e}")

    # ------------------------------------------------------------ self-test
    @classmethod
    def self_test(cls, run) -> str:
        pages = [(1234567, "SELF TEST", "alpha"), (200001, "5551234", "numeric")]
        x = np.concatenate((np.zeros(4800), fsk(encode(pages), 1200) * 1.8, np.zeros(9600)))
        got = [(r["capcode"], r["message"], r["quality"]) for r in run(x)]
        if got != [("1234567", "SELF TEST", "good"), ("0200001", "5551234", "good")]:
            raise RuntimeError(f"decoded {got}")
        return "pages decoded"


def _same_message(a: str, fa: list, b: str, fb: list) -> bool:
    """The same text, apart from characters either copy is unsure of."""
    if len(a) != len(b):
        return False
    return all(x == y or (fa and fa[i]) or (fb and fb[i]) for i, (x, y) in enumerate(zip(a, b)))


def _csv_file(folder: Path, day: str) -> Path:
    """Today's file; a new one if an older version of the program wrote today's with other columns."""
    for n in range(1, 10):
        path = folder / (f"pocsag_{day}.csv" if n == 1 else f"pocsag_{day}_{n}.csv")
        if not path.exists():
            return path
        try:
            with open(path, newline="", encoding="utf-8") as f:
                if next(csv.reader(f), None) == CSV_HEADER:
                    return path
        except (OSError, UnicodeDecodeError):
            pass
    return folder / f"pocsag_{day}_x.csv"
