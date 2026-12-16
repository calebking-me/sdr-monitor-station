"""Message text from message code words, and which characters are doubtful.

Numeric messages are 4-bit digits (5 per code word, least significant bit first);
alphanumeric ones are 7-bit characters (least significant bit first) that run on from
one code word into the next, ending with ETX or EOT and padding.

A code word the decoder couldn't settle (no code word within the trusted distance)
comes with its plausible candidates. Here the one that reads as valid text is chosen:
printable characters for alphanumeric pages, ordinary digits for numeric ones, and
nothing but padding after the end-of-message character. Its characters are still all
marked doubtful (the program underlines them).
"""

from __future__ import annotations

from . import code as K

NUMERIC = "0123456789*U -)("
CONTENT_WEIGHT = 1.5      # one implausible character counts as much as this much generalized distance
CHOICE_RANGE = 3.0        # candidates up to this much worse than the best are considered

# ISO 646 national variants: letters some pagers send in place of [ \ ] { | } ~ (and @).
CHARSETS: dict[str, dict[str, str]] = {
    "ascii": {},
    "german": {"@": "§", "[": "Ä", "\\": "Ö", "]": "Ü", "{": "ä", "|": "ö", "}": "ü", "~": "ß"},
    "swedish": {"[": "Ä", "\\": "Ö", "]": "Å", "{": "ä", "|": "ö", "}": "å"},
    "danish": {"[": "Æ", "\\": "Ø", "]": "Å", "{": "æ", "|": "ø", "}": "å"},
}


def rev4(n: int) -> int:
    return ((n & 1) << 3) | ((n & 2) << 1) | ((n & 4) >> 1) | ((n & 8) >> 3)


def data_of(word: int) -> int:
    """The 20 data bits of a message code word (the first one sent is bit 19)."""
    return (word >> 11) & 0xFFFFF


def doubtful_bits(d: K.Decoded, chosen: int) -> int:
    """20-bit mask of the data bits of a message word that can't be trusted: all of them unless the
    word decoded with confidence (a damaged word can sit close to a wrong code word and look fine
    in most of its bits)."""
    return 0 if d.certain else 0xFFFFF


def _options(d: K.Decoded) -> list[tuple[float, int]]:
    """The message-word candidates worth choosing between (best first)."""
    if d.certain or not d.found or not d.alternatives:
        return [(d.gd, d.word)]
    best = d.alternatives[0][0]
    opts = [(g, w) for g, w in d.alternatives if g <= best + CHOICE_RANGE and w & K.FLAG]
    return opts or [(d.gd, d.word)]


# ---------------------------------------------------------------------------- numeric

def _numeric_penalty(data: int) -> float:
    unusual = 0
    for k in range(5):
        ch = NUMERIC[rev4((data >> (16 - 4 * k)) & 0xF)]
        if ch in "*U()":
            unusual += 1
    return 0.5 * unusual


def numeric_text(words: list[K.Decoded], guess: bool = True) -> tuple[str, list[bool]]:
    """guess=False: doubtful digits are shown as '?' instead of the best reading."""
    chars: list[str] = []
    flags: list[bool] = []
    for d in words:
        opts = _options(d)
        g, chosen = min(opts, key=lambda gw: gw[0] + CONTENT_WEIGHT * _numeric_penalty(data_of(gw[1])))
        data, mask = data_of(chosen), doubtful_bits(d, chosen)
        for k in range(5):
            shift = 16 - 4 * k
            doubtful = bool((mask >> shift) & 0xF)
            chars.append("?" if doubtful and not guess else NUMERIC[rev4((data >> shift) & 0xF)])
            flags.append(doubtful)
    while chars and chars[-1] == " ":
        chars.pop()
        flags.pop()
    return "".join(chars), flags


# ---------------------------------------------------------------------------- alphanumeric

def _char_penalty(v: int, ended: bool) -> float:
    if ended:
        return 0.0 if v == 0 else 1.0                       # only padding after the end
    if 32 <= v < 127 or v in (3, 4, 10, 13):
        return 0.0
    if v in (0, 23):
        return 0.3
    return 1.0                                             # other control characters


def _alpha_penalty(bits: list[int], data: int, ended: bool) -> float:
    """How implausible the characters completed by this word's bits would be."""
    start = len(bits)
    new = bits + [(data >> (19 - k)) & 1 for k in range(20)]
    total = 0.0
    first = start // 7
    for c in range(first, len(new) // 7):
        v = sum(b << k for k, b in enumerate(new[c * 7:c * 7 + 7]))
        total += _char_penalty(v, ended)
        if v in (3, 4):
            ended = True
    return total


def _ended(bits: list[int], doubt: list[bool]) -> bool:
    """Has a (trusted) end-of-message character been sent in these bits?"""
    for c in range(len(bits) // 7):
        v = sum(b << k for k, b in enumerate(bits[c * 7:c * 7 + 7]))
        if v in (3, 4) and not any(doubt[c * 7:c * 7 + 7]):
            return True
    return False


def alpha_text(words: list[K.Decoded], charset: str = "ascii", fragment: bool = False, guess: bool = True,
               maybe_shifted: bool = False) -> tuple[str, list[bool]]:
    """The text of an alphanumeric message, and which characters are doubtful.

    fragment: the message's start (its address, maybe more) was lost, so where its
    characters begin is unknown: the alignment that reads best is used, and the text
    starts with a doubtful "…". maybe_shifted: the address word was damaged, so it may
    have been a word earlier or later than taken: the alignment that reads best is
    used, and a "…" shows when that isn't the expected one. guess=False: doubtful
    characters are shown as '?'."""
    table = CHARSETS.get(charset, {})
    bits: list[int] = []
    doubt: list[bool] = []
    for d in words:
        opts = _options(d)
        if len(opts) > 1:
            ended = _ended(bits, doubt)
            g, chosen = min(opts, key=lambda gw: gw[0] + CONTENT_WEIGHT * _alpha_penalty(bits, data_of(gw[1]),
                                                                                         ended))
        else:
            chosen = opts[0][1]
        data, mask = data_of(chosen), doubtful_bits(d, chosen)
        for k in range(20):
            bits.append((data >> (19 - k)) & 1)
            doubt.append(bool((mask >> (19 - k)) & 1))
    chars: list[str] = []
    flags: list[bool] = []
    start, all_doubtful = 0, False
    if fragment or maybe_shifted:
        trusted = [b if not u else 0 for b, u in zip(bits, doubt)]
        scores = [text_score(trusted, k) for k in range(7)]
        start = max(range(7), key=lambda k: (scores[k] + (0.1 if k == 0 and not fragment else 0.0), -k))
        all_doubtful = scores[start] < 0.85
        if fragment or start:
            chars.append("…")
            flags.append(True)
    for c in range((len(bits) - start) // 7):
        at = start + c * 7
        v = sum(b << k for k, b in enumerate(bits[at:at + 7]))
        unsure = all_doubtful or any(doubt[at:at + 7])
        if v in (3, 4) and not unsure:
            break                                          # end of the message
        if v in (0, 23) and not unsure:
            continue                                       # padding
        if unsure and not guess:
            ch = "?"
        elif v in (9, 10, 13):
            ch = " "
        elif v < 32 or v == 127:
            ch = "?" if unsure else "·"
        else:
            ch = table.get(chr(v), chr(v))
        chars.append(ch)
        flags.append(unsure)
    return _strip("".join(chars), flags)


_COMMON_PUNCTUATION = set(".,:;-/()#'!?&+=*\"%$")


def char_weight(v: int) -> float:
    """How much a 7-bit character looks like pager text: letters, digits and spaces most."""
    if 65 <= v <= 90 or 97 <= v <= 122 or 48 <= v <= 57 or v == 32:
        return 1.0
    if v in (0, 3, 4, 10, 13):
        return 0.8
    if 32 <= v < 127:
        return 0.6 if chr(v) in _COMMON_PUNCTUATION else 0.2
    return 0.0


ALPHA_CHANCE = sum(char_weight(v) for v in range(128)) / 128     # the score of random characters


def text_score(bits: list[int], start: int) -> float:
    """How much the 7-bit characters read from bit `start` on look like text (0..1)."""
    n = 0
    total = 0.0
    for c in range(start, len(bits) - 6, 7):
        total += char_weight(sum(b << k for k, b in enumerate(bits[c:c + 7])))
        n += 1
    return total / n if n else 0.0


def numeric_score(words: list[K.Decoded]) -> float:
    """Share of the digits of certain message words that are ordinary (0-9, space, -)."""
    n = good = 0
    for d in words:
        if not d.certain:
            continue
        data = data_of(d.word)
        for k in range(5):
            n += 1
            good += NUMERIC[rev4((data >> (16 - 4 * k)) & 0xF)] in "0123456789 -"
    return good / n if n else 0.0


def alpha_score(words: list[K.Decoded], fragment: bool = False) -> float:
    """How much the message reads as alphanumeric text (certain words only). A fragment (its start
    lost) is read at whichever of the 7 alignments reads best."""
    bits: list[int] = []
    for d in words:
        data = data_of(d.word) if d.certain else 0
        bits.extend((data >> (19 - k)) & 1 for k in range(20))
    return max(text_score(bits, k) for k in (range(7) if fragment else (0,)))


def message_finished(words: list[K.Decoded], numeric: bool) -> bool:
    """Has this message visibly ended (end-of-message character, or numeric padding)?"""
    if not words:
        return False
    if numeric:
        last = words[-1]
        data = data_of(last.word)
        tail = [NUMERIC[rev4((data >> (16 - 4 * k)) & 0xF)] for k in (3, 4)]
        return last.certain and tail == [" ", " "]
    bits: list[int] = []
    doubt: list[bool] = []
    for d in words:
        data = data_of(d.word)
        for k in range(20):
            bits.append((data >> (19 - k)) & 1)
            doubt.append(not d.certain)
    return _ended(bits, doubt)


def _strip(text: str, flags: list[bool]) -> tuple[str, list[bool]]:
    a, b = 0, len(text)
    while a < b and text[a] == " ":
        a += 1
    while b > a and text[b - 1] == " ":
        b -= 1
    return text[a:b], flags[a:b]
