"""POCSAG decoding bench: how many pages get through a noisy, imperfect radio channel.

    python tests/bench_pocsag.py              # (in the plugin's folder) signal-to-noise sweep at every speed
    python tests/bench_pocsag.py --quick      # fewer trials

The channel is modelled where the scanner sees it: 2-FSK at +-4.5 kHz on 48 kHz complex
baseband, with mistuning, transmitter clock error, fades and white noise; then the
scanner's channel filter (12.5 kHz channel: 5.5 kHz cut-off) and FM discriminator.
The signal-to-noise ratio is measured in that 11 kHz wide filter.

Each decoded page is scored against what was sent:
  correct  capcode and text exactly right
  marked   capcode right; every wrong character is marked as uncertain (or is '?')
  wrong    a wrong capcode, or a wrong character that isn't marked (silent corruption)
  missed   not decoded at all
"""

from __future__ import annotations

import argparse
import importlib.util
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from scipy import signal

HERE = Path(__file__).resolve()
if importlib.util.find_spec("sdrscanner") is None:      # run from the program's plugins/ folder, not installed
    sys.path.insert(0, str(HERE.parents[3]))

from sdrscanner.dsp import channel_cutoff, nominal_deviation  # noqa: E402
from sdrscanner.plugins.testing import FakeHost, feed, import_plugin_folder  # noqa: E402

P = import_plugin_folder(HERE.parents[1], "pocsag")      # this plugin, whatever its folder is called

RATE = 48_000
DEVIATION = 4_500.0          # POCSAG: +-4.5 kHz

# Realistic traffic: alphanumeric dispatch text, numeric call-backs and tone-only pages.
PAGES = [
    (1234567, "STRUCTURE FIRE 123 MAIN ST APT 4B CROSS ELM/OAK ENG 2 TRK 1", "alpha"),
    (200001, "5551234", "numeric"),
    (300002, "", "tone"),
    (1500003, "MEDICAL: 67 YOF DIFFICULTY BREATHING, 4410 N RIVER RD. CALLBACK 555-0142", "alpha"),
    (44004, "911-2214-8", "numeric"),
    (812005, "Reminder: staff meeting moved to 14:30 (room B). Bring Q3 figures!", "alpha"),
    (1999996, "[TEST] {weekly} siren test #12 ok?", "alpha"),
    (77007, "0123456789", "numeric"),
    (2097151, "Code 3 - unit 14 respond", "alpha"),
]


@dataclass
class Result:
    correct: int = 0
    marked: int = 0
    wrong: int = 0
    missed: int = 0

    def add(self, other: "Result") -> None:
        self.correct += other.correct
        self.marked += other.marked
        self.wrong += other.wrong
        self.missed += other.missed


def nrz(bits, baud: float, ppm: float = 0.0, lead_s: float = 0.25, tail_s: float = 0.25,
        rng=None) -> np.ndarray:
    """+-1 frequency waveform (bit 1 = -1: the lower frequency), with clock error and some
    pre-modulation smoothing, with silence (unmodulated time) before and after."""
    rng = rng or np.random.default_rng(0)
    spb = RATE / (baud * (1.0 + ppm * 1e-6))
    t0 = rng.uniform(0, spb)                                  # random bit phase
    n = int(len(bits) * spb + t0)
    idx = ((np.arange(n) - t0) / spb).astype(np.int64)
    idx = np.clip(idx, 0, len(bits) - 1)
    x = np.where(np.asarray(bits, dtype=np.int8)[idx] == 1, -1.0, 1.0)
    k = max(1, int(spb / 8))
    x = np.convolve(x, np.ones(k) / k, mode="same")
    lead, tail = np.zeros(int(lead_s * RATE)), np.zeros(int(tail_s * RATE))
    return np.concatenate((lead, x, tail)), len(lead), len(lead) + len(x)


def channel(bits, baud: float, snr_db: float, ppm: float = 0.0, offset_hz: float = 0.0,
            fades: tuple = (), seed: int = 0, bandwidth: float = 12_500.0) -> np.ndarray:
    """The scanner's discriminator output (1.0 = nominal deviation) for a transmission of `bits`,
    on a channel of `bandwidth` (12.5 kHz: 5.5 kHz filter, 2.5 kHz nominal; 25 kHz: 8.5 / 5 kHz).
    The signal-to-noise ratio is measured in the 12.5 kHz channel's 11 kHz either way.

    fades: ((start_s, length_s, depth_db), ...) relative to the start of the data.
    """
    rng = np.random.default_rng(seed)
    f, on, off = nrz(bits, baud, ppm, rng=rng)
    freq = DEVIATION * f + offset_hz
    phase = 2 * np.pi * np.cumsum(freq) / RATE + rng.uniform(0, 2 * np.pi)
    amp = np.zeros(len(f))
    amp[on:off] = 1.0                                       # carrier only while transmitting
    for start, length, depth in fades:
        a = on + int(start * RATE)
        b = min(off, a + int(length * RATE))
        amp[a:b] *= 10 ** (-depth / 20)
    s = amp * np.exp(1j * phase)
    sigma = np.sqrt(10 ** (-snr_db / 10) * RATE / (2 * channel_cutoff(12_500.0)) / 2)
    s = s + sigma * (rng.standard_normal(len(s)) + 1j * rng.standard_normal(len(s)))
    taps = signal.firwin(255, channel_cutoff(bandwidth), fs=RATE, window=("kaiser", 7.0))
    y = signal.lfilter(taps, [1.0], s)
    d = np.angle(y[1:] * np.conj(y[:-1])) * RATE / (2 * np.pi * nominal_deviation(bandwidth))
    return np.concatenate(([0.0], d)).astype(np.float32)


def noise(seconds: float, seed: int = 0, bandwidth: float = 12_500.0) -> np.ndarray:
    """The discriminator output with no signal at all (just the receiver's noise)."""
    rng = np.random.default_rng(seed)
    n = int(seconds * RATE)
    s = rng.standard_normal(n) + 1j * rng.standard_normal(n)
    taps = signal.firwin(255, channel_cutoff(bandwidth), fs=RATE, window=("kaiser", 7.0))
    y = signal.lfilter(taps, [1.0], s)
    d = np.angle(y[1:] * np.conj(y[:-1])) * RATE / (2 * np.pi * nominal_deviation(bandwidth))
    return np.concatenate(([0.0], d)).astype(np.float32)


def decode(x: np.ndarray, **settings) -> list[dict]:
    host = FakeHost(P.PocsagPlugin, **settings)
    plugin = P.PocsagPlugin(host)
    plugin.start()
    feed(plugin, x)
    plugin.stop()
    return host.final()


def _marked_positions(rec: dict) -> set[int]:
    marks = (rec.get("_marks") or {}).get("message") or []
    out = set()
    for a, b in marks:
        out.update(range(int(a), int(b)))
    out.update(i for i, ch in enumerate(rec.get("message", "")) if ch == "?")
    return out


def score(records: list[dict], pages=PAGES) -> Result:
    res = Result()
    pool = list(records)
    for capcode, text, kind in pages:
        rec = next((r for r in pool if r.get("capcode") == f"{capcode:07d}"), None)
        if rec is None:
            res.missed += 1
            continue
        pool.remove(rec)
        got = rec.get("message", "")
        if got == text:
            res.correct += 1
            continue
        marked = _marked_positions(rec)
        bad = [i for i in range(max(len(got), len(text)))
               if i >= len(got) or i >= len(text) or got[i] != text[i]]
        if all(i in marked or i >= len(got) for i in bad) and (len(got) >= len(text) or marked):
            res.marked += 1
        else:
            res.wrong += 1
    for rec in pool:                           # pages with no sent capcode
        if (rec.get("_marks") or {}).get("capcode") and _unmarked_text_was_sent(rec, pages):
            res.marked += 1                        # its capcode shown as doubtful; the rest right
            res.missed = max(0, res.missed - 1)
        else:
            res.wrong += 1                         # wrong capcode not marked, or garbage
    return res


def _unmarked_text_was_sent(rec: dict, pages) -> bool:
    """Every run of characters not marked doubtful appears in one message that was sent."""
    text, marked = rec.get("message", ""), _marked_positions(rec)
    runs, cur = [], ""
    for i, ch in enumerate(text):
        if i in marked:
            if cur:
                runs.append(cur)
            cur = ""
        else:
            cur += ch
    if cur:
        runs.append(cur)
    runs = [r for r in runs if r.strip()]
    return bool(runs) and any(all(r in t for r in runs) for _, t, _ in pages if t)


def run(baud: int, snr_db: float, trials: int = 3, ppm: float = 0.0, offset_hz: float = 0.0,
        fades: tuple = (), seed: int = 0, bandwidth: float = 12_500.0, **settings) -> Result:
    total = Result()
    for t in range(trials):
        x = channel(P.encode(PAGES), baud, snr_db, ppm, offset_hz, fades, seed=seed + 1000 * t,
                    bandwidth=bandwidth)
        total.add(score(decode(x, **settings)))
    return total


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--quick", action="store_true", help="1 trial per point")
    ap.add_argument("--bauds", default="512,1200,2400")
    ap.add_argument("--snr", default="4,6,8,10,12,14")
    args = ap.parse_args()
    trials = 1 if args.quick else 3
    bauds = [int(b) for b in args.bauds.split(",")]
    snrs = [float(s) for s in args.snr.split(",")]
    n = len(PAGES) * trials
    t_start = time.time()
    print(f"{n} pages per point (correct / marked / wrong / missed)")
    scenarios = [("clean", {}),
                 ("mistuned 800 Hz, clock +300 ppm", {"offset_hz": 800.0, "ppm": 300.0}),
                 ("25 kHz channel, mistuned 2 kHz", {"offset_hz": 2000.0, "bandwidth": 25_000.0}),
                 ("two 40 ms fades of 20 dB", {"fades": ((1.0, 0.04, 20.0), (2.5, 0.04, 20.0))})]
    for name, kw in scenarios:
        print(f"\n{name}")
        print("SNR dB " + "".join(f"{b:>20}" for b in bauds))
        for snr in snrs:
            cells = []
            for b in bauds:
                r = run(b, snr, trials, **kw)
                cells.append(f"{r.correct:>4} /{r.marked:>3} /{r.wrong:>3} /{r.missed:>3}")
            print(f"{snr:>6.1f} " + "".join(f"{c:>20}" for c in cells), flush=True)
    print(f"\n{time.time() - t_start:.0f} s")


if __name__ == "__main__":
    main()
