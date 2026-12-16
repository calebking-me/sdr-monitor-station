"""Morse code (CW) decoder: SSB/CW beacons, AM, and the morse IDs of FM repeaters.

The channel's audio (before the squelch) is searched for a steady tone
(300-1500 Hz, or a fixed pitch). That tone's envelope - mixed down and averaged
over 5 ms - is the key: on when it is well above the noise *and* most of the
audio's power is in that tone, which keeps speech and noise from being read as
dots and dashes. Dot length adapts to the sender (5-60 WPM).
"""

from __future__ import annotations

import uuid
from collections import deque
from datetime import datetime
from typing import Optional

import numpy as np

from sdrscanner.plugins.api import (
    AUDIO_RATE, INPUT_AUDIO, ChannelBlock, Plugin, Setting, word_wrap_setting,
)

MORSE = {
    ".-": "A", "-...": "B", "-.-.": "C", "-..": "D", ".": "E", "..-.": "F", "--.": "G", "....": "H",
    "..": "I", ".---": "J", "-.-": "K", ".-..": "L", "--": "M", "-.": "N", "---": "O", ".--.": "P",
    "--.-": "Q", ".-.": "R", "...": "S", "-": "T", "..-": "U", "...-": "V", ".--": "W", "-..-": "X",
    "-.--": "Y", "--..": "Z",
    "-----": "0", ".----": "1", "..---": "2", "...--": "3", "....-": "4", ".....": "5", "-....": "6",
    "--...": "7", "---..": "8", "----.": "9",
    ".-.-.-": ".", "--..--": ",", "..--..": "?", ".----.": "'", "-.-.--": "!", "-..-.": "/",
    "-.--.": "(", "-.--.-": ")", ".-...": "&", "---...": ":", "-.-.-.": ";", "-...-": "=",
    ".-.-.": "+", "-....-": "-", "..--.-": "_", ".-..-.": '"', "...-..-": "$", ".--.-.": "@",
    "...-.-": "<SK>", "...-.": "<SN>", "........": "<HH>", "-.-.-": "<KA>",
}
# "-.--." is both "(" and the prosign <KN>; "(" reads better in running text.
ENCODE = {v: k for k, v in MORSE.items() if len(v) == 1}

STEP = 240                    # 5 ms at 48 kHz: one envelope sample
FFT_N = 4_096                 # pitch search window (85 ms, 11.7 Hz resolution)
HISTORY = 8_192               # audio kept so the first elements aren't lost while the pitch is found
PITCH_LO, PITCH_HI = 300.0, 1500.0
NEW_LINE_S = 3.0              # silence that starts a new line of text
PURITY_ON = 0.12              # share of the audio power that must be in the tone for "key down"


class _Channel:
    def __init__(self, cid: str, name: str, wpm: float, line_no: int):
        self.cid, self.name = cid, name
        self.pitch = 0.0
        self.phase = 0.0
        self.carry = np.zeros(0, dtype=np.float32)
        self.hist = np.zeros(0, dtype=np.float32)        # recent audio for the pitch search
        self.since_search = 0
        self.sig = 0.0                                   # tone level (peak, slow decay)
        self.noise = -1.0                                # floor (fast down, slow up); <0 = not measured
        self.key = False
        self.run = 0                                     # envelope samples in the current key state
        self.pending = 0                                 # samples of a state change not yet confirmed
        self.dot = 1200.0 / max(5.0, wpm) / 5.0          # dot length in 5 ms samples
        self.marks: deque = deque(maxlen=10)             # recent mark lengths (dot/dash clustering)
        # Until the speed is known (dots and dashes told apart), elements wait in a backlog:
        # ("m" mark | "g" gap, length in 5 ms steps), decoded once it is known.
        self.settled = False
        self.backlog: list[tuple[str, int]] = []
        self.z_prev = 0j                                 # previous 5 ms tone sample (10 ms averaging)
        self.code = ""
        self.word_gap = True
        self.line = ""
        self.line_no = line_no
        self.line_time = 0.0
        self.silent = 0.0
        self.now = 0.0                                   # end time of the last block


class CwPlugin(Plugin):
    id = "cw"
    name = "Morse (CW)"
    description = ("Decodes Morse code: CW on SSB channels, AM beacons and the morse IDs of FM repeaters. "
                   "Finds the tone pitch and the sending speed by itself.")
    version = "1.0"
    input = INPUT_AUDIO
    columns = (("time", "Time"), ("channel", "Channel"), ("wpm", "WPM"), ("pitch", "Pitch (Hz)"),
               ("text", "Text"))
    settings = (
        Setting("pitch", "Tone pitch (Hz)", "int", 0, "0 = find it automatically (300-1500 Hz)",
                minimum=0, maximum=3000),
        Setting("wpm", "Starting speed (WPM)", "int", 20,
                "The speed is followed automatically from here. Set it near the expected speed for "
                "messages made only of dots or only of dashes (EEE, 555, TTT, 000)",
                minimum=5, maximum=60),
        Setting("ignore_squelch", "Decode while there is no signal above the squelch", "bool", False,
                "Normally only audio with a signal above the channel's squelch level is decoded (the noise "
                "after an FM carrier drops would otherwise look like elements). Turn on for weak CW on SSB "
                "channels whose squelch is set above it."),
        word_wrap_setting(True),
    )

    def __init__(self, host):
        super().__init__(host)
        self._ch: dict[str, _Channel] = {}
        self._lines = 0
        self._keys = uuid.uuid4().hex[:8]      # row keys unique across restarts

    def process(self, block: ChannelBlock) -> None:
        st = self._ch.get(block.channel_id)
        if st is None:
            st = self._ch[block.channel_id] = _Channel(block.channel_id, block.channel_name,
                                                       float(self.host.setting("wpm")), self._next_line())
        st.name = block.channel_name
        st.now = block.time + len(block.samples) / AUDIO_RATE
        if not block.carrier and not self.host.setting("ignore_squelch"):
            self._idle(st, len(block.samples), block.time)      # no signal: as if the key were up
            return
        x = np.concatenate((st.carry, np.asarray(block.samples, dtype=np.float32)))
        n = len(x) // STEP * STEP
        st.carry = x[n:]
        x = x[:n]
        if not n:
            return
        replay = self._track_pitch(st, x)
        if st.pitch <= 0:
            self._silence(st, n / AUDIO_RATE, block.time)
            return
        t0 = block.time
        if replay is not None:            # pitch just found: decode the audio that led to it as well
            t0 -= len(replay) / AUDIO_RATE
            x = np.concatenate((replay, x))
            n = len(x)
        t = st.phase + np.arange(n) * (2 * np.pi * st.pitch / AUDIO_RATE)
        st.phase = float(t[-1] + 2 * np.pi * st.pitch / AUDIO_RATE) % (2 * np.pi)
        z = (x * np.exp(-1j * t)).reshape(-1, STEP).mean(axis=1)
        # Average the tone over 10 ms (two 5 ms steps): half the noise bandwidth, still fine at 60 WPM.
        z2 = 0.5 * (z + np.concatenate(([st.z_prev], z[:-1])))
        st.z_prev = complex(z[-1])
        tone = 2 * np.abs(z2) ** 2                        # power of the tone (a full-scale sine: 0.5)
        total = np.mean(x.reshape(-1, STEP) ** 2, axis=1) + 1e-12
        self._keying(st, tone, tone / total, t0)

    # ------------------------------------------------------------ pitch
    def _track_pitch(self, st: _Channel, x: np.ndarray) -> Optional[np.ndarray]:
        """Keep the pitch up to date. Returns the earlier audio to decode when it was just found."""
        fixed = int(self.host.setting("pitch"))
        if fixed > 0:
            st.pitch = float(fixed)
            return None
        before = st.hist
        st.hist = np.concatenate((st.hist, x))[-HISTORY:]
        if len(st.hist) < FFT_N:
            return None
        w = st.hist[-FFT_N:]
        spec = np.abs(np.fft.rfft(w * np.hanning(FFT_N))) ** 2
        f = np.fft.rfftfreq(FFT_N, 1 / AUDIO_RATE)
        band = (f >= PITCH_LO) & (f <= PITCH_HI)
        k = int(np.argmax(np.where(band, spec, 0)))
        floor = float(np.median(spec[band])) + 1e-20
        if spec[k] / floor < 100:                           # no clear tone (20 dB over the band median)
            return None
        # Refine between bins (the peak's neighbours) for a steadier pitch.
        a, b, c = (spec[k - 1], spec[k], spec[k + 1]) if 0 < k < len(spec) - 1 else (0, 1, 0)
        shift = 0.5 * (a - c) / (a - 2 * b + c) if (a - 2 * b + c) else 0.0
        pitch = float(f[k] + shift * (f[1] - f[0]))
        if st.pitch <= 0:
            st.pitch = pitch
            k = min(len(before), max(0, HISTORY - len(x))) // STEP * STEP    # whole 5 ms steps
            return before[len(before) - k:] if k else None
        if abs(pitch - st.pitch) > 40:                      # a different station / beat note
            st.pitch = pitch
        return None

    # ------------------------------------------------------------ keying
    def _keying(self, st: _Channel, tone: np.ndarray, purity: np.ndarray, t0: float) -> None:
        for i, (p, q) in enumerate(zip(tone.tolist(), purity.tolist())):
            now = t0 + i * STEP / AUDIO_RATE
            st.noise = p if (p < st.noise or st.noise < 0) else st.noise + 0.002 * (p - st.noise)
            st.sig = max(p, st.sig * 0.995)
            span = st.sig - st.noise
            if span <= 1e-12:
                want = False
            elif st.key:
                want = p > st.noise + 0.25 * span and q > PURITY_ON / 2
            else:
                want = p > st.noise + 0.45 * span and q > PURITY_ON and st.sig > 10 * st.noise
            if want != st.key:
                st.pending += 1
                if st.pending < 2:                          # a change must last 10 ms (debounce)
                    st.run += 1
                    if not st.key:
                        self._gap(st, now)
                    continue
                self._edge(st, st.run, now)
                st.key, st.run, st.pending = want, st.pending, 0
            else:
                st.pending = 0
                st.run += 1
                if not st.key:
                    self._gap(st, now)

    def _edge(self, st: _Channel, length: int, now: float) -> None:
        """The key changed: classify the element that just ended."""
        if not st.key:                                      # a gap ended
            if not st.settled and st.backlog:
                st.backlog.append(("g", length))
            return
        if length < 0.3 * st.dot and length < 3:
            return                                          # a click, not an element
        st.silent = 0.0
        if not st.line and not st.code and not st.backlog:
            st.line_time = now - length * STEP / AUDIO_RATE
        if not st.settled:
            st.backlog.append(("m", length))
            self._try_settle(st, now)
            return
        st.code += self._classify(st, length)
        st.dot = min(48.0, max(4.0, st.dot))                # 5-60 WPM

    def _try_settle(self, st: _Channel, now: float) -> None:
        """Speed known once the backlog has short and long marks (or several alike): decode it."""
        marks = sorted(n for kind, n in st.backlog if kind == "m")
        gaps = [n for kind, n in st.backlog if kind == "g"]
        if len(marks) >= 2 and marks[-1] >= 2 * marks[0]:
            ratios = [marks[i + 1] / marks[i] for i in range(len(marks) - 1)]
            k = int(np.argmax(ratios))
            short, long = float(np.mean(marks[:k + 1])), float(np.mean(marks[k + 1:]))
            st.dot = 0.5 * (short + long / 3.0)
            threshold = np.sqrt(short * long)
        elif len(marks) >= 4 and gaps:
            # All alike. Gaps a third as long as the marks are the gaps inside a character: dashes.
            # Gaps as long as the marks fit dots (EEEE, 5) and lone dashes (T T T) alike: take the
            # reading nearer the speed assumed so far.
            m, g = float(np.median(marks)), float(min(gaps))
            if g < 0.5 * m or abs(np.log(m / 3.0 / st.dot)) < abs(np.log(m / st.dot)):
                st.dot = m / 3.0
            else:
                st.dot = m
            threshold = 2.0 * st.dot
        else:
            return
        st.dot = min(48.0, max(4.0, st.dot))
        self._replay(st, threshold, now)

    def _replay(self, st: _Channel, threshold: float, now: float) -> None:
        backlog, st.backlog = st.backlog, []
        st.settled = True
        for kind, n in backlog:
            if kind == "m":
                st.marks.append(n)
                st.code += "." if n < threshold else "-"
            else:
                self._gap_done(st, n, now)

    def _gap_done(self, st: _Channel, n: int, now: float) -> None:
        """A whole gap of n steps from the backlog: end the character and/or word it ends."""
        if st.code and n >= 2.5 * st.dot:
            self._add(st, MORSE.get(st.code, "*"), now)
            st.code = ""
            st.word_gap = False
        if not st.code and not st.word_gap and n >= 6.0 * st.dot:
            self._add(st, " ", now)
            st.word_gap = True

    def _flush_backlog(self, st: _Channel, now: float) -> None:
        """The sending stopped before the speed was clear: decode with the speed assumed so far."""
        if st.backlog:
            self._replay(st, 2.0 * st.dot, now)
            st.settled = False
        if st.code:                                         # the pause ends the last character too
            self._add(st, MORSE.get(st.code, "*"), now)
            st.code = ""
            st.word_gap = False

    @staticmethod
    def _classify(st: _Channel, length: int) -> str:
        """Dot or dash. With both seen recently, split the recent marks into a short and a long group."""
        st.marks.append(length)
        m = sorted(st.marks)
        if len(m) >= 3 and m[-1] >= 2 * m[0]:
            ratios = [m[i + 1] / m[i] for i in range(len(m) - 1)]
            k = int(np.argmax(ratios))
            short = float(np.mean(m[:k + 1]))
            long = float(np.mean(m[k + 1:]))
            if long >= 2 * short:
                st.dot = 0.5 * st.dot + 0.5 * 0.5 * (short + long / 3.0)
                return "." if length < np.sqrt(short * long) else "-"
        if length < 2.0 * st.dot:
            st.dot = 0.7 * st.dot + 0.3 * length
            return "."
        st.dot = 0.7 * st.dot + 0.3 * length / 3.0
        return "-"

    def _gap(self, st: _Channel, now: float) -> None:
        """While the key is up: end the character / word when the gap is long enough."""
        if not st.settled:
            if st.backlog:
                longest = max(n for kind, n in st.backlog if kind == "m")
                if st.run >= max(4 * longest, 0.6 * AUDIO_RATE / STEP):
                    self._flush_backlog(st, now)
            if st.run * STEP / AUDIO_RATE >= NEW_LINE_S:
                self._new_line(st)
            return
        if st.code and st.run >= 2.5 * st.dot:
            self._add(st, MORSE.get(st.code, "*"), now)
            st.code = ""
            st.word_gap = False
        elif not st.code and not st.word_gap and st.run >= 6.0 * st.dot:
            self._add(st, " ", now)
            st.word_gap = True
        if st.run * STEP / AUDIO_RATE >= NEW_LINE_S:
            self._new_line(st)

    def _idle(self, st: _Channel, n: int, now: float) -> None:
        """A block without a signal: end an element in progress and count the time as a gap."""
        st.carry = np.zeros(0, dtype=np.float32)
        st.z_prev = 0j
        if st.pitch <= 0:
            self._silence(st, n / AUDIO_RATE, now)
            return
        if st.key:
            self._edge(st, st.run, now)
            st.key, st.run = False, 0
        if st.pending:
            st.pending = 0
        st.run += n // STEP
        self._gap(st, now)

    def _silence(self, st: _Channel, seconds: float, now: float) -> None:
        st.silent += seconds
        if st.silent >= NEW_LINE_S:
            if st.backlog:
                self._flush_backlog(st, now)
            if st.code:
                self._add(st, MORSE.get(st.code, "*"), now)
                st.code = ""
            self._new_line(st)

    def _new_line(self, st: _Channel) -> None:
        """A pause of NEW_LINE_S: what follows goes on a new line, and may be another station."""
        if st.line.strip():
            st.line = ""
            st.line_no = self._next_line()
        if st.settled or st.marks:
            st.settled = False
            st.marks.clear()

    def _add(self, st: _Channel, text: str, now: float) -> None:
        if text == " " and (not st.line or st.line.endswith(" ")):
            return
        if not st.line:
            st.line_time = st.line_time or now
        st.line += text
        wpm = 1200.0 / (st.dot * 5.0)
        self.host.publish({"_key": f"{self._keys}:{st.cid}:{st.line_no}",
                           "time": datetime.fromtimestamp(st.line_time).strftime("%H:%M:%S"),
                           "channel": st.name, "wpm": int(round(wpm)), "pitch": int(round(st.pitch)),
                           "text": st.line.strip()})

    def _next_line(self) -> int:
        self._lines += 1
        return self._lines

    def channel_removed(self, channel_id: str) -> None:
        st = self._ch.pop(channel_id, None)
        if st is not None:                       # finish what was being sent when the channel went away
            if st.key:
                self._edge(st, st.run, st.now)
                st.key = False
            self._flush_backlog(st, st.now)

    @classmethod
    def self_test(cls, run) -> str:
        x = np.concatenate((morse_audio("TEST DE SDR", 20), np.zeros(AUDIO_RATE // 2, dtype=np.float32)))
        text = [r["text"] for r in run(x, mode="USB")]
        if text != ["TEST DE SDR"]:
            raise RuntimeError(f"decoded {text}")
        return "Morse decoded"


# ---------------------------------------------------------------------------- test signals

def morse_audio(text: str, wpm: float, pitch: float = 700.0, rate: int = AUDIO_RATE,
                amplitude: float = 0.5, lead: float = 0.5) -> np.ndarray:
    """Keyed tone (5 ms raised-cosine edges) sending `text` at `wpm` (PARIS timing)."""
    dot = 1.2 / wpm
    keys: list[tuple[bool, float]] = [(False, lead)]
    for w, word in enumerate(text.upper().split()):
        if w:
            keys.append((False, 7 * dot))
        for c, ch in enumerate(word):
            if c:
                keys.append((False, 3 * dot))
            for e, el in enumerate(ENCODE.get(ch, "")):
                if e:
                    keys.append((False, dot))
                keys.append((True, dot if el == "." else 3 * dot))
    keys.append((False, lead))
    env = np.concatenate([np.full(int(d * rate), 1.0 if on else 0.0) for on, d in keys])
    ramp = int(0.005 * rate)
    edges = np.convolve(env, np.ones(ramp) / ramp, mode="same")      # soft key edges, no clicks
    t = np.arange(len(env)) / rate
    return (amplitude * np.clip(edges, 0, 1) * np.sin(2 * np.pi * pitch * t)).astype(np.float32)


def best_pitch_hint(x: np.ndarray) -> Optional[float]:
    """Strongest tone in 300-1500 Hz of a signal (tests and tools)."""
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x))))
    f = np.fft.rfftfreq(len(x), 1 / AUDIO_RATE)
    band = (f >= PITCH_LO) & (f <= PITCH_HI)
    return float(f[np.argmax(np.where(band, spec, 0))]) if band.any() else None
