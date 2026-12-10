"""POCSAG decoder plugin: code, receiver, framing, text, settings, and robustness on a modelled radio channel."""

from __future__ import annotations

import csv
import random

import bench_pocsag as B
import numpy as np
import pytest
from plugin_helpers import FakeHost, feed

from sdrscanner.plugins.builtin import pocsag as P
from sdrscanner.plugins.builtin.pocsag import code as K
from sdrscanner.plugins.builtin.pocsag import text as T
from sdrscanner.plugins.builtin.pocsag.signals import PREAMBLE_BITS, message_chunks

PAGES = [(1234567, "STRUCTURE FIRE 123 MAIN ST", "alpha"), (200001, "5551234", "numeric"),
         (300002, "", "tone")]
FADES = ((1.0, 0.04, 20.0), (2.5, 0.04, 20.0))


def signal(pages=PAGES, baud=1200, noise=0.3, dc=0.2, invert=False, seed=0, bits=None):
    x = P.fsk(bits if bits is not None else P.encode(pages), baud) * 1.8 + dc
    x = np.concatenate((np.zeros(4800), x, np.zeros(9600)))
    if invert:
        x = -x
    return x + np.random.default_rng(seed).normal(0, noise, len(x))


def run(x, tmp_path=None, **settings):
    host = FakeHost(P.PocsagPlugin, tmp_path, **settings)
    p = P.PocsagPlugin(host)
    p.start()
    feed(p, x)
    p.stop()
    return host


def words_of(bits):
    """[(batch, index, start bit, word)] of an encoded transmission."""
    out = []
    for b in range((len(bits) - PREAMBLE_BITS) // 544):
        for i in range(16):
            start = PREAMBLE_BITS + b * 544 + 32 + 32 * i
            w = 0
            for bit in bits[start:start + 32]:
                w = (w << 1) | bit
            out.append((b, i, start, w))
    return out


def flip(bits, start, positions):
    bits = list(bits)
    for k in positions:
        bits[start + k] ^= 1
    return bits


def got(host):
    return [(r["capcode"], r["message"]) for r in host.final()]


# ---------------------------------------------------------------------------- code

def test_code_words_and_the_error_table():
    assert len(K._ERRORS) == 1 + 32 + 32 * 31 // 2          # every pattern of <= 2 errors, all distinct
    for w in (K.SYNC, K.IDLE, K.encode_codeword(0x12345)):
        assert K.syndrome(w) == 0
    # The all-ones word is a code word: an inverted code word is a code word too (why a sync word
    # must decide the polarity, and why slips need care: the code is cyclic).
    assert K.syndrome(0xFFFFFFFF) == 0 and K.syndrome(K.IDLE ^ 0xFFFFFFFF) == 0
    rng = random.Random(1)
    for _ in range(300):
        cw = K.encode_codeword(rng.getrandbits(21))
        bad = cw
        for i in rng.sample(range(32), rng.randint(0, 2)):
            bad ^= 1 << i
        assert K.hard_decode(bad)[0] == cw


def test_errors_and_erasures_within_the_guarantee():
    """2 errors, or 5 erasures, or 1 error + 3 erasures (2e + f < 6): always corrected and trusted;
    3 confident errors: never trusted."""
    rng = random.Random(2)
    for _ in range(1500):
        cw = K.encode_codeword(rng.getrandbits(21))
        e = rng.randint(0, 2)
        f = rng.randint(0, 5 - 2 * e)
        where = rng.sample(range(32), e + f)
        hard, alphas = cw, [1.0] * 32
        for i in where[:e]:
            hard ^= 1 << i
        for i in where[e:]:
            alphas[i] = 0.0
            if rng.random() < 0.5:
                hard ^= 1 << i
        d = K.decode(hard, alphas)
        assert d.certain and d.word == cw, (e, f)
    for _ in range(500):
        cw = K.encode_codeword(rng.getrandbits(21))
        hard = cw
        for i in rng.sample(range(32), 3):
            hard ^= 1 << i
        d = K.decode(hard, [1.0] * 32)
        assert not d.certain and d.found                    # candidates offered, none trusted


# ---------------------------------------------------------------------------- decoding

@pytest.mark.parametrize("baud", P.BAUDS)
def test_pages_are_decoded_at_every_speed(baud):
    host = run(signal(baud=baud))
    rows = host.final()
    assert [(r["capcode"], r["type"], r["message"], r["baud"], r["quality"]) for r in rows] == [
        ("1234567", "Alpha", "STRUCTURE FIRE 123 MAIN ST", baud, "good"),
        ("0200001", "Numeric", "5551234", baud, "good"),
        ("0300002", "Tone", "", baud, "good")]
    assert not any(r.get("_marks") for r in rows)


def test_inverted_signal_and_function_codes():
    host = run(signal(invert=True))
    assert [r["capcode"] for r in host.final()] == ["1234567", "0200001", "0300002"]
    assert [r["function"] for r in host.final()] == ["3", "0", "1"]


@pytest.mark.parametrize("baud", P.BAUDS)
def test_weak_mistuned_signals_with_clock_error(baud):
    """The modelled radio channel (see bench_pocsag.py): 7 dB in the channel, 800 Hz off, +300 ppm."""
    for kw in ({}, {"offset_hz": 800.0, "ppm": 300.0}):
        r = B.run(baud, 7.0, trials=1, **kw)
        assert r.correct == len(B.PAGES) and r.wrong == 0, (kw, r)


@pytest.mark.parametrize("baud", P.BAUDS)
def test_fades_leave_marked_damage_never_silent_errors(baud):
    r = B.run(baud, 8.0, trials=1, fades=FADES)
    assert r.wrong == 0 and r.missed == 0 and r.correct >= len(B.PAGES) - 3, r


def test_noise_and_voice_give_no_pages():
    assert B.decode(B.noise(20.0, seed=5)) == []
    assert B.decode(B.noise(10.0, seed=6, bandwidth=25_000.0)) == []
    t = np.arange(48_000 * 10) / 48_000
    assert B.decode((0.6 * np.sin(2 * np.pi * 800 * t) * np.sin(2 * np.pi * 3 * t)).astype(np.float32)) == []


def test_flywheel_keeps_a_page_across_a_destroyed_sync():
    text = "A LONG MESSAGE THAT RUNS ON FROM ONE BATCH INTO THE NEXT ONE, AND THEN SOME MORE TEXT"
    bits = P.encode([(1234567, text, "alpha")])
    second_sync = PREAMBLE_BITS + 544
    bits = flip(bits, second_sync, range(0, 32, 2))          # 16 of its 32 bits wrong
    assert got(run(signal(bits=bits, noise=0.1))) == [("1234567", text)]


def test_a_slipped_bit_is_found_again():
    text = "THE TIMING SLIPS IN THE MIDDLE OF THIS MESSAGE BUT THE NEXT PAGE IS FINE"
    bits = P.encode([(1234567, text, "alpha"), (1500003, "SECOND PAGE OK", "alpha")])
    start = next(s for b, i, s, w in words_of(bits) if w & K.FLAG and b == 0 and i > 8)
    bits = bits[:start + 10] + bits[start + 11:]               # one bit lost
    rows = {r["capcode"]: r for r in run(signal(bits=bits, noise=0.1)).final()}
    assert rows["1500003"]["message"] == "SECOND PAGE OK"
    first = rows["1234567"]
    marked = {i for a, b in first["_marks"]["message"] for i in range(a, b)}
    assert first["quality"] == "damaged" and marked
    assert all(c == text[i] for i, c in enumerate(first["message"]) if i not in marked and i < len(text))


@pytest.mark.parametrize("errors", [3, 4])
def test_a_damaged_idle_word_ends_the_page_cleanly(errors):
    bits = P.encode([(1234567, "FIRE", "alpha")])
    words = words_of(bits)
    at = next(k for k, (b, i, s, w) in enumerate(words) if w & K.FLAG)
    idle = next(s for b, i, s, w in words[at + 1:] if w == K.IDLE)     # the idle word after the message
    rng = random.Random(errors)
    while True:                                  # errors past correcting: no code word within 2 bits
        where = rng.sample(range(32), errors)
        damaged = K.IDLE
        for k in where:
            damaged ^= 1 << (31 - k)
        if K.hard_decode(damaged)[0] is None:
            break
    rows = run(signal(bits=flip(bits, idle, where), noise=0.05)).final()
    assert [(r["capcode"], r["message"], r["quality"]) for r in rows] == [("1234567", "FIRE", "good")]


def test_a_lost_address_never_merges_two_pages():
    first, second = "FIRST PAGE ENDS HERE", "THE SECOND PAGE TEXT IS LONG ENOUGH TO READ"
    bits = P.encode([(1234567, first, "alpha"), (1500003, second, "alpha")])
    addr = next(s for b, i, s, w in words_of(bits) if w == K.encode_codeword(((1500003 >> 3) << 2) | 3))
    bits = flip(bits, addr, range(1, 32, 3))                   # the second page's address destroyed
    rows = run(signal(bits=bits, noise=0.05)).final()
    texts = [r["message"] for r in rows]
    assert first in texts and not any(first in t and t != first for t in texts)
    lost = [r for r in rows if r["message"] != first]
    assert len(lost) == 1 and lost[0]["_marks"].get("capcode")  # shown, its capcode marked doubtful
    unmarked = "".join(c for i, c in enumerate(lost[0]["message"])
                       if not any(a <= i < b for a, b in lost[0]["_marks"].get("message", [])))
    assert unmarked.strip() and unmarked.strip() in second


def test_damaged_part_of_a_message_is_marked_and_strict_shows_question_marks():
    text = "PARTLY DAMAGED MESSAGE WITH A BAD WORD IN THE MIDDLE OF IT"
    bits = P.encode([(1234567, text, "alpha")])
    msg = [s for b, i, s, w in words_of(bits) if w & K.FLAG]
    bits = flip(bits, msg[3], (1, 5, 9, 14, 22))               # 5 errors in the 4th message word
    row = run(signal(bits=bits, noise=0.05)).final()[0]
    marks = row["_marks"]["message"]
    marked = {i for a, b in marks for i in range(a, b)}
    assert row["quality"] == "damaged" and 2 <= len(marked) <= 5
    assert all(c == text[i] for i, c in enumerate(row["message"]) if i not in marked)
    strict = run(signal(bits=bits, noise=0.05), correction="strict").final()[0]
    assert "?" in strict["message"] and all(strict["message"][i] == "?" for i in marked)


def test_content_picks_the_reading_that_is_text():
    """Two candidate code words for a damaged word: the one that reads as text is chosen (and marked)."""
    def chars(*values):                                        # 7-bit characters, first bit sent = LSB
        bits = [(v >> k) & 1 for v in values for k in range(7)] + [0] * 6
        return K.encode_codeword((1 << 20) | sum(b << (19 - k) for k, b in enumerate(bits)))
    good, bad = chars(ord("A"), ord("B")), chars(1, 2)          # bad: control characters
    word = K.Decoded(good, bad, True, False, 6.5, 3, [(6.5, bad), (6.9, good)], [1.0] * 32)
    text, flags = T.alpha_text([word])
    assert text == "AB" and all(flags)                         # the better reading, still underlined
    # After the end of the message only padding is plausible.
    ended = K.encode_codeword((1 << 20) | message_chunks("", "alpha")[0])    # EOT, then zeros
    noisy = K.encode_codeword((1 << 20) | 0x0F0F0)
    after = K.Decoded(noisy, noisy, True, False, 6.2, 3, [(6.2, noisy), (6.6, ended)], [1.0] * 32)
    assert T.alpha_text([K.Decoded(ended, ended, True, True, 0.0, 0), after])[0] == ""


def test_numeric_or_alphanumeric_is_judged_by_content_when_the_address_is_doubtful():
    numeric = [K.Decoded(w, w, True, True) for w in
               (K.encode_codeword((1 << 20) | c) for c in message_chunks("5551234", "numeric"))]
    alpha = [K.Decoded(w, w, True, True) for w in
             (K.encode_codeword((1 << 20) | c) for c in message_chunks("CALL ME BACK", "alpha"))]
    assert T.numeric_score(numeric) > 0.95 and T.alpha_score(alpha) > 0.95
    assert T.numeric_score(alpha) < 0.95


# ---------------------------------------------------------------------------- settings

def test_alerts_on_capcodes_and_keywords():
    host = run(signal(), alert_capcodes="200000-200005", alert_keywords="main st, nothing")
    rows = {r["capcode"]: r for r in host.final()}
    assert rows["0200001"]["alert"] and rows["1234567"]["alert"] and not rows["0300002"]["alert"]
    assert len(host.alerts) == 2
    pages = [(1234567, "FIREWORKS SHOW TONIGHT", "alpha"), (200001, "FIRE AT THE MILL", "alpha")]
    whole = run(signal(pages, noise=0.05), alert_keywords="FIRE", whole_words=True, format="alpha")
    assert [r["alert"] for r in whole.final()] == [False, True]


def test_filters_tone_only_and_damaged_pages():
    caps = lambda h: [r["capcode"] for r in h.final()]          # noqa: E731
    assert caps(run(signal(), only_capcodes="1234567, 300000-300010")) == ["1234567", "0300002"]
    assert caps(run(signal(), hide_capcodes="200001")) == ["1234567", "0300002"]
    assert caps(run(signal(), tone_only=False)) == ["1234567", "0200001"]
    bits = P.encode(PAGES)
    msg = [s for b, i, s, w in words_of(bits) if w & K.FLAG]
    damaged = flip(bits, msg[1], (2, 7, 12, 20))
    assert caps(run(signal(bits=damaged, noise=0.05), damaged="hide")) == ["0200001", "0300002"]


def test_repeats_are_shown_once_and_a_clean_copy_replaces_a_damaged_one():
    page = [(1234567, "REPEATED MESSAGE TEXT", "alpha")]
    bits = P.encode(page)
    msg = [s for b, i, s, w in words_of(bits) if w & K.FLAG]
    damaged = flip(bits, msg[1], (2, 7, 12, 20))
    x = np.concatenate((signal(bits=damaged, noise=0.05), signal(bits=bits, noise=0.05, seed=1),
                        signal(bits=bits, noise=0.05, seed=2)))
    host = run(x, repeats=60)
    assert [(r["message"], r["quality"]) for r in host.final()] == [("REPEATED MESSAGE TEXT", "good")]
    assert len({r["_key"] for r in host.records}) == 1           # the clean copy replaced the damaged row
    assert len(run(x).final()) == 3                               # repeats=0: every copy


def test_character_sets_and_speeds():
    pages = [(1234567, "[Gruss] {an} |alle| ~", "alpha")]
    assert got(run(signal(pages, noise=0.05), charset="german"))[0][1] == "ÄGrussÜ äanü öalleö ß"
    assert got(run(signal(pages, noise=0.05)))[0][1] == "[Gruss] {an} |alle| ~"
    assert got(run(signal(baud=1200), baud_1200=False)) == []
    assert len(got(run(signal(baud=1200), baud_512=False, baud_2400=False))) == 3


def test_decoding_with_the_squelch_closed():
    x = signal()
    closed = lambda i: False                                       # noqa: E731
    host = FakeHost(P.PocsagPlugin, decode_when="squelch")
    feed(P.PocsagPlugin(host), x, squelch=closed)
    assert host.final() == []
    host = FakeHost(P.PocsagPlugin)                                # the default: decode all the time
    plugin = P.PocsagPlugin(host)
    feed(plugin, x, squelch=closed)
    plugin.stop()
    assert len(host.final()) == 3


def test_csv_output_is_daily_formula_safe_and_marks_doubtful_characters(tmp_path):
    pages = [(1234567, "=SUM(A1) CALL", "alpha"), (200001, "5551234", "numeric")]
    host = run(signal(pages), tmp_path, csv=True)
    files = list(tmp_path.glob("pocsag_*.csv"))
    assert len(files) == 1 and len(host.final()) == 2
    with open(files[0], newline="", encoding="utf-8") as f:
        rows = list(csv.reader(f))
    assert rows[0] == P.plugin.CSV_HEADER
    assert rows[1][4] == "1234567" and rows[1][8] == "'=SUM(A1) CALL" and rows[1][9] == "good"
    # A file of the same day written by an older version (other columns) isn't appended to.
    old = tmp_path / "old"
    old.mkdir()
    day = files[0].name[len("pocsag_"):-len(".csv")]
    (old / f"pocsag_{day}.csv").write_text("date,time,channel\n", encoding="utf-8")
    run(signal(pages), tmp_path, csv=True, csv_folder=str(old))
    assert (old / f"pocsag_{day}_2.csv").exists()
    bad = run(signal(pages), tmp_path, csv=True, csv_folder="relative/folder")
    assert any("full path" in m for m in bad.messages)


def test_mistuning_hint_names_the_fine_tune_to_set():
    x = B.channel(P.encode(PAGES), 1200, 12.0, offset_hz=900.0, seed=3)
    host = run(x)
    assert len(host.final()) == 3
    assert any("fine tune to +900 Hz" in m for m in host.messages), host.messages


def test_self_test():
    def run_test(samples, mode="FM", settings=None):
        host = FakeHost(P.PocsagPlugin, **(settings or {}))
        plugin = P.PocsagPlugin(host)
        feed(plugin, samples, mode=mode)
        plugin.channel_removed("ch1")
        return host.final()
    assert P.PocsagPlugin.self_test(run_test)


ALARM = (1700004, "ALARM PANEL 3 ZONE 12 SMOKE DETECTOR, KEYHOLDER ON THE WAY", "alpha")


@pytest.mark.parametrize("baud,at,seed", [(512, 2.1, 0), (1200, 0.9, 0), (1200, 3.9, 0), (1200, 4.2, 1000),
                                          (1200, 4.5, 1000), (1200, 4.8, 0), (2400, 1.2, 0), (2400, 2.4, 0)])
def test_a_fade_over_addresses_and_idle_runs_never_gives_wrong_pages(baud, at, seed):
    """Fades that once made phantom 'good' pages (idle words read out of step), split messages,
    or misaligned the text of a page whose address was hit."""
    pages = B.PAGES + [ALARM]
    x = B.channel(P.encode(pages), baud, 8.0, seed=seed, fades=((at, 0.05, 20.0),))
    r = B.score(B.decode(x), pages)
    assert r.wrong == 0 and r.correct >= len(pages) - 2, r
