"""Sync words, batches and pages, for one bit rate.

A transmission is a preamble (1010...), then batches: a 32-bit sync word and 16 code
words, two per frame (0-7). A page is an address code word in its frame (capcode =
address x 8 + frame), the message code words that follow it, and it ends at the next
address or an idle code word.

- Searching, a sync word must be found with at most 2 wrong bits (noise rarely does
  that), and the first batch must contain some cleanly decoded code words.
- Once locked, sync words arrive every 544 bits. At the expected place up to 6 wrong
  bits are accepted, a slipped sync is looked for 1-2 bits either side, and one too
  damaged to recognise is assumed to be there (twice in a row at most) as long as the
  batches keep decoding.
- Bit slips. The code is cyclic, so a code word read one bit out of step is always
  within 2 bits of another valid code word (and an idle word read two bits late is
  a valid message word): validity can't tell a slipped reading from the right one,
  but the number of corrections can - correctly aligned words mostly need none. When
  a word needs corrections, the next three words are read at 1 and 2 bits either
  side too, and a shift is taken only when that reading is clean (damage, as in a
  fade, reads badly at every alignment; a slip reads cleanly at the right one) and
  unambiguous (over six words if need be). When the next sync word turns up
  shifted (up to 8 bits), the batch is read again with the slip where the batch
  reads best (fewest corrections, idle words reading as idle).
- A batch's words become pages only once the batch has passed those checks, so a
  false sync in noise doesn't produce pages.
- A word that doesn't decode cleanly is judged by what is around it. A run of such
  words followed by clean message words (a fade over an address) is decided as a
  whole: which of them, if any, is the address - the one that is closest to an
  address code word and after which the following message reads as text
  (alphanumeric characters are 7 bits and run across code words, so only the right
  alignment reads as text) - with the words before it idle (or the end of the
  message before), and the ones after it message words. Inside a message that
  hasn't ended yet, "it all goes on" is the favourite. Otherwise a damaged word
  after the end of a message is idle, and inside a message it is a message word.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Callable, Optional

from . import code as K
from .receiver import alpha
from .text import data_of, message_finished, text_score

MASK = 0xFFFFFFFF
HUNT, LOCKED = 0, 1
SYNC_SEARCH_ERRORS = 2            # wrong bits allowed in a sync word found by searching
SYNC_EXPECTED_ERRORS = 6          # ... in one at the expected place
MAX_ASSUMED_SYNCS = 2             # syncs assumed in a row before the lock is given up
SLIP_BITS = 2                     # bits either side searched for a slipped code word
SYNC_SLIP_BITS = 8                # ... and for a slipped sync word (beyond SLIP_BITS: a closer match)
SYNC_FAR_ERRORS = 3               # wrong bits allowed in a sync word found 3-8 bits away
SLIP_WORDS = 3                    # words compared at each alignment when a slip is suspected
SLIP_MARGIN = 2.5                 # corrections fewer than at the current alignment needed to shift
CLEAN = 1.0                       # corrections a shifted reading may need at most to be taken
FIRST_BATCH_GOOD = 3              # trusted code words needed in the first batch after a search
ASSUMED_BATCH_GOOD = 2            # ... and in a batch whose sync was assumed
MAX_MESSAGE_WORDS = 80            # longer than any real page: stops runaway garbage
FLAG_RELIABLE = 0.5               # alpha above which a lost word's flag bit is believed
CHOICE_RANGE = 3.0                # candidates this much worse than the best are still plausible
GO_ON_BONUS = 0.2                 # an unfinished message is expected to go on
ADDRESS_COST = 0.1                # per unit of generalized distance of a candidate address word
NO_ADDRESS_COST = 3.0             # ... for a word with no address reading at all


@dataclass
class RawPage:
    baud: int
    time: float
    address: Optional[K.Decoded]                 # None: its address word was lost
    frame: int
    words: list = field(default_factory=list)    # message code words (K.Decoded)
    cut: bool = False                            # ended by a damaged word before its message visibly ended

    @property
    def capcode(self) -> Optional[int]:
        if self.address is None:
            return None
        return (((self.address.word >> 13) & 0x3FFFF) << 3) | self.frame

    @property
    def function(self) -> int:
        return (self.address.word >> 11) & 3 if self.address is not None else 0


class Framer:
    def __init__(self, baud: int, emit: Callable[[RawPage], None], soft: bool = True,
                 numeric: Optional[Callable[[RawPage], bool]] = None):
        self.baud = baud
        self.emit = emit
        self.soft = soft
        self.numeric = numeric or (lambda page: page.function == 0)   # is the page's message numeric?
        self.bits: list[int] = []
        self.alphas: list[float] = []
        self.times: list[float] = []
        self.state = HUNT
        self.scan = 0                  # searching: the next bit to look at
        self.reg = 0
        self.inv = 0                   # MASK when the signal is inverted
        self.pos = 0                   # locked: where the next code word (or sync) starts
        self.idx = 0                   # code words of this batch so far (16: a sync is next)
        self.sync_at = 0               # where this batch's sync word started
        self.assumed = 0
        self.first = True
        self.batch: list[tuple[K.Decoded, float, int]] = []   # (word, time, where it starts)
        self.page: Optional[RawPage] = None

    @property
    def locked(self) -> bool:
        return self.state == LOCKED

    # ------------------------------------------------------------------ input
    def push(self, bits: list[int], rels: list[float], t: float) -> None:
        """New bits, their reliabilities, and the time of the first one."""
        self.bits.extend(bits)
        self.alphas.extend(alpha(r) for r in rels)
        step = 1.0 / self.baud
        self.times.extend(t + k * step for k in range(len(bits)))
        self._run(final=False)
        self._trim()

    def flush(self) -> None:
        """The signal ended (or samples were lost): finish what can be decoded, then search again."""
        self._run(final=True)
        if self.state == LOCKED and self.batch:              # a batch cut short: the same checks
            good = sum(1 for d, _, _ in self.batch if d.certain)
            if good >= max(1, self._needed()):
                self._commit_batch()
        self._end_page()
        self.__init__(self.baud, self.emit, self.soft, self.numeric)

    # ------------------------------------------------------------------ state machine
    def _run(self, final: bool) -> None:
        while self._hunt() if self.state == HUNT else self._step(final):
            pass

    def _hunt(self) -> bool:
        bits, n = self.bits, len(self.bits)
        reg, i = self.reg, self.scan
        while i < n:
            reg = ((reg << 1) | bits[i]) & MASK
            i += 1
            if i < 32:
                continue
            if (reg ^ K.SYNC).bit_count() <= SYNC_SEARCH_ERRORS:
                inv = 0
            elif (reg ^ K.SYNC ^ MASK).bit_count() <= SYNC_SEARCH_ERRORS:
                inv = MASK
            else:
                continue
            self.state, self.inv = LOCKED, inv
            self.pos, self.sync_at, self.idx = i, i - 32, 0
            self.assumed, self.first, self.batch = 0, True, []
            self.reg, self.scan = 0, i
            return True
        self.reg, self.scan = reg, i
        return False

    def _step(self, final: bool) -> bool:
        n = len(self.bits)
        if self.idx == 16:                                   # a sync word is next
            if n < self.pos + 32 + (0 if final else SYNC_SLIP_BITS):
                return False
            best = None
            for shift in sorted(range(-SYNC_SLIP_BITS, SYNC_SLIP_BITS + 1), key=abs):
                p = self.pos + shift
                if p < 0 or p + 32 > n:
                    continue
                d = (self._hard(p) ^ K.SYNC).bit_count()
                if abs(shift) > SLIP_BITS and d > SYNC_FAR_ERRORS:
                    continue
                if best is None or d < best[0]:
                    best = (d, shift)
            found = best is not None and best[0] <= SYNC_EXPECTED_ERRORS
            if found and best[1]:
                self._realign(best[1])                       # the timing slipped during the batch
            if not self._end_batch():
                return True
            if found:
                self.sync_at = self.pos + best[1]
                self.assumed = 0
            else:
                self.assumed += 1
                if self.assumed > MAX_ASSUMED_SYNCS:
                    self._lose(self.pos)
                    return True
                self.sync_at = self.pos
            self.pos = self.sync_at + 32
            self.idx, self.batch = 0, []
            return True
        lookahead = 0 if final else 32 * 2 * SLIP_WORDS + SLIP_BITS
        if n < self.pos + 32 + lookahead:
            return False
        d = self._decode(self.pos)
        if (not d.certain or d.fixed or d.is_message) and not final:
            shift = self._best_alignment(self.pos)           # did the bit timing slip?
            if shift:
                self.pos += shift
                d = self._decode(self.pos)
        self.batch.append((d, self.times[self.pos], self.pos))
        self.pos += 32
        self.idx += 1
        return True

    def _needed(self) -> int:
        """Trusted code words this batch needs to count as real."""
        return FIRST_BATCH_GOOD if self.first else ASSUMED_BATCH_GOOD if self.assumed else 0

    def _cost(self, p: int, words: int) -> float:
        """Corrections needed to read `words` code words from p (an uncorrectable word counts 4,
        an exact idle word slightly less than nothing: idle runs are where slips show)."""
        total = 0.0
        for k in range(words):
            q = p + 32 * k
            if q < 0 or q + 32 > len(self.bits):
                return 99.0
            h = self._hard(q)
            fixed, nfix = K.hard_decode(h)
            total += 4.0 if fixed is None else (nfix - 0.5 if fixed == K.IDLE else nfix)
        return total

    def _best_alignment(self, p: int) -> int:
        """The shift (0, +-1, +-2 bits) at which the next words read cleanly where they don't here."""
        here = self._cost(p, SLIP_WORDS)
        if here < CLEAN:
            return 0
        costs = {s: self._cost(p + s, SLIP_WORDS) for s in (1, -1, 2, -2)}
        best = min(costs.values())
        if best > CLEAN or best > here - SLIP_MARGIN:
            return 0                                         # nothing reads cleanly: damage, not a slip
        tied = [s for s, c in costs.items() if c <= best + 0.5]
        if len(tied) > 1:                                    # a near miss can read cleanly for a while
            longer = {s: self._cost(p + s, 2 * SLIP_WORDS) for s in tied}
            best = min(longer.values())
            tied = [s for s in tied if longer[s] <= best + 0.5]
        return tied[0] if len(tied) == 1 else 0

    def _end_batch(self) -> bool:
        """Turn a complete batch into pages, if it passes its checks (else search again)."""
        good = sum(1 for d, _, _ in self.batch if d.certain)
        if good < self._needed():                            # not a real batch after all: search on
            self._lose(self.sync_at + 32)                    # from just after that (false) sync word
            return False
        self.first = False
        self._commit_batch()
        self.batch = []
        return True

    def _realign(self, shift: int) -> None:
        """The next sync is `shift` bits off: the timing slipped somewhere in this batch. Read the words
        from some point on `shift` bits later, choosing the point where the batch reads best."""
        def score(d: K.Decoded) -> float:
            if not d.certain:
                return 0.0
            return (3.0 if d.word == K.IDLE else 2.0) - 0.7 * d.fixed

        shifted = [self._decode(p + shift) if 0 <= p + shift and p + shift + 32 <= len(self.bits) else None
                   for _, _, p in self.batch]
        n = len(self.batch)
        best_k, best = n, sum(score(d) for d, _, _ in self.batch)
        for k in range(n):
            total = (sum(score(d) for d, _, _ in self.batch[:k])
                     + sum(score(d) if d is not None else -1 for d in shifted[k:]))
            if total > best:
                best_k, best = k, total
        for j in range(best_k, n):
            d, t, p = self.batch[j]
            if shifted[j] is not None:
                self.batch[j] = (shifted[j], t, p + shift)

    def _lose(self, scan_from: int) -> None:
        self.batch = []
        self._end_page()
        self.state = HUNT
        self.scan = max(0, scan_from)
        self.reg = 0
        for b in self.bits[max(0, self.scan - 31):self.scan]:
            self.reg = ((self.reg << 1) | b) & MASK

    # ------------------------------------------------------------------ code words
    def _hard(self, p: int) -> int:
        v = 0
        for b in self.bits[p:p + 32]:
            v = (v << 1) | b
        return v ^ self.inv

    def _decode(self, p: int) -> K.Decoded:
        alphas = self.alphas[p:p + 32][::-1]                 # bit i of the word = the (31-i)th bit sent
        return K.decode(self._hard(p), alphas, soft=self.soft)

    def _commit_batch(self) -> None:
        words = [d for d, _, _ in self.batch]
        for i, d in enumerate(words):
            # A word that needed corrections right next to a damaged one isn't trusted: the bit
            # reliabilities around a fade or a slip are themselves unreliable.
            if d.certain and d.fixed and any(0 <= j < len(words) and not words[j].certain for j in (i - 1, i + 1)):
                words[i] = replace(d, certain=False, alternatives=[(d.gd, d.word)])
        plan: dict[int, tuple[str, K.Decoded]] = {}
        for i, (d, (_, t, _)) in enumerate(zip(words, self.batch)):
            if not d.certain and i not in plan:
                plan.update(self._plan_run(i, words))
            if i in plan:
                self._apply(i, *plan[i], t)
            else:
                self._commit(i, d, t, words[i + 1:])

    def _address_reading(self, d: K.Decoded) -> Optional[tuple[float, int]]:
        """(generalized distance, word) of the best address (not idle) reading of a damaged word."""
        options = d.alternatives or ([(d.gd, d.word)] if d.found else [])
        addresses = [(g, w) for g, w in options if not w & K.FLAG and w != K.IDLE]
        return min(addresses) if addresses else None

    def _plan_run(self, i: int, words: list[K.Decoded]) -> dict[int, tuple[str, K.Decoded]]:
        """Decide a run of damaged words from position i that clean message words follow (else {})."""
        j = i
        while j < len(words) and not words[j].certain:
            j += 1
        clean = []
        for w in words[j:j + 3]:
            if not (w.certain and w.is_message):
                break
            clean.append(data_of(w.word))
        if not clean or any((words[k].hard ^ K.IDLE).bit_count() <= K.IDLE_NEAR for k in range(i, j)
                            if k == j - 1):
            return {}                                        # nothing to go by, or the run ends in idle
        bits = [(data >> (19 - k)) & 1 for data in clean for k in range(20)]
        page = self.page
        going_on = page is not None and not message_finished(page.words, self.numeric(page))
        numeric = going_on and bool(page.words) and self.numeric(page)
        hypotheses: list[tuple[float, int, Optional[int]]] = []   # (score, preference, address index)
        if going_on:
            text = 0.5 if numeric else text_score(bits, (-20 * (len(page.words) + j - i)) % 7)
            hypotheses.append((text + GO_ON_BONUS, 1, None))
        for k in range(i, j):
            reading = self._address_reading(words[k])
            cost = ADDRESS_COST * reading[0] if reading else NO_ADDRESS_COST
            hypotheses.append((text_score(bits, (-20 * (j - k - 1)) % 7) - cost, 0, k))
        _, _, k = max(hypotheses)
        plan: dict[int, tuple[str, K.Decoded]] = {}
        for m in range(i, j):
            d = words[m]
            if k is None or m > k:
                plan[m] = ("message", d)
            elif m < k:
                plan[m] = ("message", d) if going_on else ("idle", d)
            else:
                reading = self._address_reading(d)
                plan[m] = ("address", replace(d, word=reading[1])) if reading else ("lost-address", d)
        return plan

    @staticmethod
    def _kind(d: K.Decoded) -> str:
        return "idle" if d.word == K.IDLE else "message" if d.is_message else "address"

    def _guess(self, d: K.Decoded, following: list[K.Decoded]) -> tuple[str, K.Decoded]:
        """What a word that didn't decode cleanly most likely was, judged by what is around it."""
        if (d.hard ^ K.IDLE).bit_count() <= K.IDLE_NEAR:
            return "idle", d                                 # a damaged idle word: the page ends cleanly
        nxt = next((w for w in following if w.certain), None)   # the next word that decoded cleanly
        next_kind = self._kind(nxt) if nxt is not None else None
        if d.found:
            options = d.alternatives or [(d.gd, d.word)]
            limit = options[0][0] + CHOICE_RANGE
            plausible = [(g, w) for g, w in options if g <= limit]
            as_message = any(w & K.FLAG for _, w in plausible)
            addresses = [(g, w) for g, w in plausible if not w & K.FLAG and w != K.IDLE]
        else:                                                # nothing near: only the flag bit to go by
            flag_known = bool(d.alphas) and d.alphas[31] >= FLAG_RELIABLE
            as_message = not flag_known or bool(d.hard & K.FLAG)
            addresses = []
        page = self.page
        if page is not None and not message_finished(page.words, self.numeric(page)):
            if not page.words and next_kind in ("idle", "address") and not as_message:
                return "idle", d                             # a tone-only page: nothing followed it
            if not self._starts_new_message(page, following, as_message, bool(addresses)):
                return "message", d
        elif next_kind != "message":
            return "idle", d                                 # between pages: most likely idle
        if addresses:
            return "address", replace(d, word=min(addresses)[1])
        return "lost-address", d

    def _starts_new_message(self, page: RawPage, following: list[K.Decoded], as_message: bool,
                            as_address: bool) -> bool:
        """Inside an unfinished message: is a damaged word rather the address of a new page?"""
        if not as_address and as_message:
            return False
        words: list[int] = []
        skipped = 0                                          # damaged words before the clean ones
        for w in following:
            if w.certain and w.is_message:
                words.append(data_of(w.word))
                if len(words) == 3:
                    break
            elif not w.certain and not words and skipped < 3:
                skipped += 1
            else:
                break
        if page.words and self.numeric(page):
            return not as_message                            # no alignment to tell by: the flag bit
        if len(words) < 2:
            return False             # an alphanumeric message without its end goes on, unless shown otherwise
        bits = [(data >> (19 - k)) & 1 for data in words for k in range(20)]
        go_on = text_score(bits, (-20 * (len(page.words) + 1 + skipped)) % 7)   # this message read on
        new = text_score(bits, (-20 * skipped) % 7)                              # a new one from here
        return new > go_on + 0.15

    def _commit(self, i: int, d: K.Decoded, t: float, following: Optional[list] = None) -> None:
        """A code word in position i (0-15) of a batch that passed its checks: build pages."""
        if d.certain:
            kind = self._kind(d)
        else:
            kind, d = self._guess(d, following or [])
        self._apply(i, kind, d, t)

    def _apply(self, i: int, kind: str, d: K.Decoded, t: float) -> None:
        frame = i // 2
        page = self.page
        if (not d.certain and kind != "message" and page is not None and page.words
                and not message_finished(page.words, self.numeric(page))):
            page.cut = True                                  # its end may be lost: don't present it as whole
        if kind == "idle":
            self._end_page()
        elif kind == "address":
            self._end_page()
            self.page = RawPage(self.baud, t, d, frame)
        elif kind == "lost-address":
            self._end_page()
            self.page = RawPage(self.baud, t, None, frame)
        elif kind == "message":
            if self.page is None:
                self.page = RawPage(self.baud, t, None, frame)
            self.page.words.append(d)
            if len(self.page.words) >= MAX_MESSAGE_WORDS:
                self._end_page()

    def _end_page(self) -> None:
        page, self.page = self.page, None
        if page is not None and (page.address is not None or page.words):
            self.emit(page)

    def _trim(self) -> None:
        keep_from = (self.scan - 32) if self.state == HUNT else (self.sync_at - SLIP_BITS - 1)
        keep_from = min(keep_from, len(self.bits) - 32)
        if keep_from > 4096:
            del self.bits[:keep_from]
            del self.alphas[:keep_from]
            del self.times[:keep_from]
            self.scan -= keep_from
            self.pos -= keep_from
            self.sync_at -= keep_from
