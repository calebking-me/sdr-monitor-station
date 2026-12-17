"""DMR (ETSI TS 102 361, Tier II) receiver: calls, talkgroups and radio IDs; voice via a decoder program.

The FM discriminator output is filtered with a root-raised-cosine filter (matched to
the transmitter's) and searched for the 48-bit synchronisation patterns. A sync gives
the symbol timing and the levels of the four FSK symbols; from then on every 30 ms
burst position is decoded - on a repeater the two time slots alternate - until the
signal is lost: slot type (Golay(20,8)), voice LC headers and terminators
(BPTC(196,96) and Reed-Solomon(12,9)), the link control embedded in each voice
superframe (bursts B-E, Hamming(16,11) and a checksum), and the slot number in the
CACH. Calls are listed as they happen, with talkgroup, radio ID, slot and colour code.

Voice is coded with AMBE+2, a proprietary vocoder, which this program doesn't
include. A decoder program can be set (Voice decoder command): it is given the
discriminator audio and whatever it plays is played instead of the channel's audio.
"""

from __future__ import annotations

import os
import queue
import shlex
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable, Optional

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from scipy import signal

from sdrscanner.plugins.api import (
    AUDIO_RATE, INPUT_DISCRIMINATOR, ChannelBlock, Plugin, Setting, word_wrap_setting,
)
from sdrscanner.plugins.api import parse_ranges as parse_ids

from . import codec as C

SPS = AUDIO_RATE // C.SYMBOL_RATE              # 10 samples per symbol
SLOT = 144 * SPS                               # 30 ms between bursts: CACH (12 symbols) + burst (132)
SYNC_AT = 54                                   # first sync symbol within a burst
BEFORE = (12 + SYNC_AT) * SPS                  # first CACH symbol -> first sync symbol
AFTER = (131 - SYNC_AT) * SPS                  # first sync symbol -> last burst symbol
SPAN = 23 * SPS                                # first -> last sync symbol
TEMPLATES = ("bs_voice", "ms_voice", "ts1_voice", "ts2_voice")     # data sync = the same, negated
DATA_SYNC = {"bs_voice": "bs_data", "ms_voice": "ms_data", "ts1_voice": "ts1_data", "ts2_voice": "ts2_data"}
FIND_R = 0.85            # correlation that starts a closer look while searching...
FIND_ERRORS = 4          # ...and the most sync bits (of 48) that may then be wrong
TRACK_R = 0.6            # the same at the expected position of the next burst
TRACK_ERRORS = 8
TRACK_WINDOW = 12        # samples either side of an expected burst position searched for its sync
MAX_MISSES = 8           # burst positions in a row with nothing recognised: the signal is lost
CALL_TIMEOUT = 1.0       # s without voice on a slot ends its call
GRANT_REPEAT_S = 3.0     # a grant repeated within this long is the same call
CALL_REFRESH = 1.0       # s between updates of a call's duration
AUDIO_HOLD = 1.5         # s the channel's audio stays replaced after the last DMR burst
MAX_DECODERS = 4         # decoder programs running at once
DECODER_IDLE_S = 60.0    # a channel's decoder is closed when the channel isn't received for this long
DECODER_RETRY_S = 30.0   # wait before starting a decoder again after it failed
DECODER_SCALE = 6000.0   # discriminator (1.0 = nominal deviation) -> 16-bit samples for the decoder


@dataclass
class Burst:
    """One decoded burst position."""

    pos: int                          # stream position (samples) of its first sync symbol
    phase: int                        # 0/1: burst positions alternate between the two time slots
    slot: Optional[int]               # 1 or 2 when known (from the CACH or a direct-mode sync)
    sync: Optional[str]               # sync pattern name; None for voice bursts B-F
    cc: Optional[int] = None          # colour code
    data_type: Optional[int] = None   # data bursts
    lc: Optional[dict] = None         # link control: header, terminator or completed embedded LC
    frame: int = 0                    # voice: 0 = burst A (sync) ... 5 = F
    emb: Optional[tuple[int, int, int]] = None      # voice B-F: colour code, privacy, LCSS
    direct: bool = False              # the burst came from a direct-mode (simplex) sync


def _slice(u: np.ndarray) -> np.ndarray:
    """Bits of normalised symbols (outer symbols at +-3): +3 -> 01, +1 -> 00, -1 -> 10, -3 -> 11."""
    b = np.empty(2 * len(u), dtype=np.int8)
    b[0::2] = u < 0
    b[1::2] = np.abs(u) >= 2
    return b


class Receiver:
    """4FSK demodulator and burst framer for one channel's discriminator output (48 kHz)."""

    def __init__(self, emit: Callable[[Burst], None]):
        self.emit = emit
        self.h = C.rrc_taps(sps=SPS)
        t = np.array([C.sync_symbols(n) for n in TEMPLATES])
        self.t = t                                                 # (4, 24): +-3
        self.tz = t - t.mean(axis=1, keepdims=True)
        self.tzn = np.sqrt((self.tz ** 2).sum(axis=1))
        self.sync_bits = {}
        for j, name in enumerate(TEMPLATES):
            self.sync_bits[(j, 1)] = np.array(C.bits_of(C.SYNC[name], 48), dtype=np.int8)
            self.sync_bits[(j, -1)] = np.array(C.bits_of(C.SYNC[DATA_SYNC[name]], 48), dtype=np.int8)
        self.reset()

    def reset(self) -> None:
        self.zi = np.zeros(len(self.h) - 1)
        self.buf = np.zeros(0)
        self.base = 0                    # stream position of buf[0]
        self.searched = 0                # stream position the free search has reached
        self.locked = False
        self.next = 0                    # stream position of the next burst's first sync symbol
        self.phase = 0                   # phase of that burst
        self.misses = 0
        self.level = (1.0, 0.0)          # symbol unit and DC offset, from the last sync
        self.bs = False                  # the last sync came from a base station (repeater)
        self.direct = False              # last sync was a mobile-station (direct-mode / simplex) one
        self._unlock_state()

    def _unlock_state(self) -> None:
        self.voice: list[Optional[int]] = [None, None]          # last voice frame seen in each phase
        self.slots: list[Optional[int]] = [None, None]          # time slot of each phase
        self.frags: list[list] = [[], []]                       # embedded LC fragments collected

    @property
    def end(self) -> int:
        """Stream position after the last sample received."""
        return self.base + len(self.buf)

    def push(self, x: np.ndarray) -> None:
        y, self.zi = signal.lfilter(self.h, 1.0, np.asarray(x, dtype=np.float64), zi=self.zi)
        self.buf = np.concatenate((self.buf, y))
        while self._track() if self.locked else self._search():
            pass
        keep = (self.next if self.locked else self.searched) - BEFORE - TRACK_WINDOW - SPS
        cut = keep - self.base
        if cut > 0:
            self.buf = self.buf[cut:]
            self.base += cut

    # ------------------------------------------------------------ sync
    def _corr(self, k0: int, k1: int) -> np.ndarray:
        """Correlation (-1..1) of each template with the signal at buffer indices k0..k1-1: (4, k1-k0)."""
        w = sliding_window_view(self.buf[k0:k1 + SPAN], SPAN + 1)[:, ::SPS]
        num = w @ self.tz.T
        s1 = w.sum(axis=1)
        s2 = np.einsum("ij,ij->i", w, w)
        den = np.sqrt(np.maximum(s2 - s1 * s1 / w.shape[1], 1e-18))
        return (num / (den[:, None] * self.tzn[None, :])).T

    def _fit(self, k: int, j: int, sign: int) -> Optional[tuple[float, float, int]]:
        """Symbol unit, DC offset and wrong sync bits of template j (sign -1: data sync) at index k."""
        v = self.buf[k:k + SPAN + 1:SPS]
        t = sign * self.t[j]
        tc = t - t.mean()
        a = float(((v - v.mean()) @ tc) / (tc @ tc))
        if a <= 0:
            return None
        dc = float(v.mean() - a * t.mean())
        errors = int(np.count_nonzero(_slice((v - dc) / a) != self.sync_bits[(j, sign)]))
        return a, dc, errors

    def _search(self) -> bool:
        """Look for a sync in the new samples; lock on and decode its burst. False when more are needed."""
        lo = max(self.searched, self.base + BEFORE)
        hi = self.end - AFTER - 1
        if hi <= lo:
            return False
        k0 = lo - self.base
        r = self._corr(k0, hi - self.base)
        best = np.abs(r).max(axis=0)
        for h in np.flatnonzero(best >= FIND_R):
            seg = np.abs(r[:, h:h + 2 * SPS])
            j, dk = np.unravel_index(int(np.argmax(seg)), seg.shape)
            k = k0 + h + int(dk)
            sign = 1 if r[j, h + dk] > 0 else -1
            fit = self._fit(k, int(j), sign)
            if fit is None or fit[2] > FIND_ERRORS:
                continue
            self._unlock_state()
            if self._sync_burst(k, int(j), sign, fit, 0):
                self.locked, self.misses = True, 0
                self.next, self.phase = self.base + k + SLOT, 1
                self.searched = self.base + k + 1
                return True
        self.searched = hi
        return False

    def _track(self) -> bool:
        """Decode the burst at the next expected position. False when more samples are needed."""
        e = self.next
        if e + AFTER + TRACK_WINDOW >= self.end:
            return False
        phase = self.phase
        self.phase ^= 1
        k0 = e - self.base - TRACK_WINDOW
        r = self._corr(k0, k0 + 2 * TRACK_WINDOW + 1)
        a = np.abs(r)
        j, dk = np.unravel_index(int(np.argmax(a)), a.shape)
        if a[j, dk] >= TRACK_R:
            k = k0 + int(dk)
            sign = 1 if r[j, dk] > 0 else -1
            fit = self._fit(k, int(j), sign)
            if fit is not None and fit[2] <= TRACK_ERRORS and self._sync_burst(k, int(j), sign, fit, phase):
                self.next, self.misses = self.base + k + SLOT, 0
                return True
        self.next = e + SLOT
        v = self.voice[phase]
        if v is not None and v < 5 and self._voice_burst(e - self.base, phase, v + 1):
            self.misses = 0
            return True
        self.misses += 1
        if self.misses >= MAX_MISSES:
            self.locked = False
            self.searched = e + TRACK_WINDOW
            self._unlock_state()
        return True

    # ------------------------------------------------------------ bursts
    def _bits(self, k: int, a: float, dc: float) -> tuple[np.ndarray, np.ndarray]:
        """The 264 burst bits and the 24 CACH bits for a burst whose first sync symbol is at index k."""
        idx = k + (np.arange(-SYNC_AT - 12, 132 - SYNC_AT)) * SPS
        bits = _slice((self.buf[idx] - dc) / a)
        return bits[24:], bits[:24]

    def _slot(self, cach: np.ndarray, phase: int) -> Optional[int]:
        if self.bs:
            tact = C.tact_decode(cach)
            if tact is not None:
                slot = tact[1] + 1
                self.slots[phase], self.slots[phase ^ 1] = slot, 3 - slot
                return slot
        return self.slots[phase]

    def _sync_burst(self, k: int, j: int, sign: int, fit: tuple[float, float, int], phase: int) -> bool:
        a, dc, _ = fit
        name = TEMPLATES[j] if sign > 0 else DATA_SYNC[TEMPLATES[j]]
        bits, cach = self._bits(k, a, dc)
        burst = bits.tolist()
        cc = data_type = lc = None
        if sign < 0:
            st = C.golay2087_decode(C.slot_type_bits(burst))
            if st is None:
                return False                  # not a burst after all
            cc, data_type = st >> 4, st & 0xF
            if data_type == C.DT_CSBK:
                info, _ = C.bptc_decode(C.burst_info_bits(burst))
                raw = C.csbk_check(info) if info is not None else None
                lc = C.parse_csbk(raw) if raw is not None else None
            elif data_type in (C.DT_VOICE_LC_HEADER, C.DT_TERMINATOR):
                info, _ = C.bptc_decode(C.burst_info_bits(burst))
                if info is not None:
                    mask = C.HEADER_MASK if data_type == C.DT_VOICE_LC_HEADER else C.TERMINATOR_MASK
                    raw = C.full_lc_check(info, mask)
                    lc = C.parse_lc(raw) if raw is not None else None
        self.level = (a, dc)
        self.bs = name.startswith("bs_")
        self.direct = name.startswith("ms_")
        if name.startswith("ts1_"):
            slot: Optional[int] = 1
        elif name.startswith("ts2_"):
            slot = 2
        else:
            slot = self._slot(cach, phase)
        if sign > 0:
            self.voice[phase] = 0
            self.frags[phase] = []
        else:
            self.voice[phase] = None
        self.emit(Burst(int(self.base + k), phase, slot, name, cc, data_type, lc, direct=self.direct))
        return True

    def _voice_burst(self, k: int, phase: int, frame: int) -> bool:
        """Voice burst B-F of a superframe (no sync): EMB and a fragment of the embedded LC."""
        a, dc = self.level
        bits, cach = self._bits(k, a, dc)
        burst = bits.tolist()
        self.voice[phase] = frame
        emb_value = C.qr1676_decode(C.emb_bits(burst))
        if emb_value is None:
            self.frags[phase] = []
            return False
        emb = (emb_value >> 3, (emb_value >> 2) & 1, emb_value & 3)
        lcss = emb[2]
        frags = self.frags[phase]
        lc = None
        if lcss == 1:                              # first fragment
            frags[:] = [C.embedded_fragment(burst)]
        elif lcss == 3 and frags:                  # continuation
            frags.append(C.embedded_fragment(burst))
        elif lcss == 2 and frags:                  # last
            frags.append(C.embedded_fragment(burst))
            if len(frags) == 4:
                raw = C.embedded_lc_decode(frags)
                lc = C.parse_lc(raw) if raw is not None else None
            frags.clear()
        self.emit(Burst(int(self.base + k), phase, self._slot(cach, phase), None, emb[0], None, lc, frame,
                        emb, direct=self.direct))
        return True


# ---------------------------------------------------------------------------- calls

@dataclass
class _Call:
    n: int
    slot: Optional[int]
    start: float
    last: float
    cc: Optional[int] = None
    group: Optional[bool] = None
    dst: Optional[int] = None
    src: Optional[int] = None
    encrypted: bool = False
    emergency: bool = False
    direct: bool = False
    voice: int = 0
    emb_ok: int = 0
    has_lc: bool = False
    ended: bool = False
    shown_at: float = -1.0
    dirty: bool = True
    alerted: bool = False
    alias: Optional[str] = None
    alias_fmt: str = ""
    alias_shown: bool = False
    ta_frags: dict = field(default_factory=dict)      # talker-alias fragments collected: flco -> 9 bytes

    @property
    def confirmed(self) -> bool:
        """Enough decoded to be sure it is a call, not a sync pattern found in noise."""
        return self.has_lc or self.emb_ok >= 2

    def kind(self) -> str:
        text = "Group" if self.group else "Private" if self.group is not None else "Voice"
        if self.direct:
            text = "Direct " + text
        if self.encrypted:
            text += ", encrypted"
        if self.emergency:
            text += ", EMERGENCY"
        return text


@dataclass
class _Chan:
    cid: str
    name: str
    freq: float
    receiver: Receiver
    calls: dict = field(default_factory=dict)       # slot key -> _Call
    end_time: float = 0.0                           # time of the sample after the last one pushed
    next_start: Optional[int] = None                # expected ChannelBlock.start of the next block
    held: Optional[ChannelBlock] = None             # last block skipped with the squelch closed
    grants: dict = field(default_factory=dict)      # (lpcn, lsn, dst, src) -> monotonic time last seen
    follows: dict = field(default_factory=dict)     # follow id -> (frequency, monotonic time)
    vendor_seen: bool = False

    def time_of(self, pos: int) -> float:
        return float(self.end_time - (self.receiver.end - pos) / AUDIO_RATE)


class _Decoder:
    """A voice decoder program for one channel: discriminator audio in (stdin), 16-bit PCM out (stdout)."""

    def __init__(self, command: str, rate: int, channels: int, on_audio: Callable[[np.ndarray, int], None]):
        if os.name == "nt":
            args: object = command
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        else:
            args = shlex.split(command)
            flags = 0
        if not args:
            raise ValueError("no command")
        self.proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, bufsize=0, creationflags=flags)
        self.rate, self.channels, self.on_audio = rate, channels, on_audio
        self.q: queue.Queue = queue.Queue(maxsize=40)
        self.closing = False
        self._w = threading.Thread(target=self._writer, name="dmr-decoder-in", daemon=True)
        self._r = threading.Thread(target=self._reader, name="dmr-decoder-out", daemon=True)
        self._w.start()
        self._r.start()

    @property
    def alive(self) -> bool:
        return self.proc.poll() is None

    def feed(self, x: np.ndarray) -> None:
        pcm = np.clip(np.asarray(x, dtype=np.float32) * DECODER_SCALE, -32767, 32767).astype("<i2")
        try:
            self.q.put_nowait(pcm.tobytes())
        except queue.Full:
            pass                              # the program isn't keeping up: skip a block

    def _writer(self) -> None:
        out = self.proc.stdin
        try:
            while True:
                data = self.q.get()
                if data is None:
                    break
                view = memoryview(data)
                while view:
                    n = out.write(view)
                    view = view[n or 0:]
        except (OSError, ValueError):
            pass
        finally:
            try:
                out.close()
            except OSError:
                pass

    def _reader(self) -> None:
        src = self.proc.stdout
        frame = 2 * self.channels
        rest = b""
        try:
            while True:
                data = src.read(8192)
                if not data:
                    break
                data = rest + data
                n = len(data) // frame * frame
                rest = data[n:]
                if n:
                    a = np.frombuffer(data[:n], dtype="<i2").astype(np.float32) / 32768.0
                    if self.channels == 2:
                        a = np.clip(a.reshape(-1, 2).sum(axis=1), -1.0, 1.0)
                    self.on_audio(a, self.rate)
        except (OSError, ValueError):
            pass

    def close(self) -> None:
        self.closing = True
        while True:
            try:
                self.q.put_nowait(None)
                break
            except queue.Full:
                try:
                    self.q.get_nowait()
                except queue.Empty:
                    pass
        try:
            self.proc.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                try:
                    self.proc.wait(timeout=1.0)
                except subprocess.TimeoutExpired:
                    pass
        self._w.join(timeout=0.5)
        self._r.join(timeout=0.5)
        for f in (self.proc.stdout,):
            try:
                f.close()
            except OSError:
                pass


def parse_channel_plan(text: str) -> dict[int, float]:
    """'1=451.0125, 2=451.5125' -> {1: 451012500.0, 2: 451512500.0} (MHz; bad entries skipped)."""
    out: dict[int, float] = {}
    for part in str(text or "").replace(";", ",").split(","):
        k, sep, v = part.partition("=")
        if not sep:
            continue
        try:
            lcn, mhz = int(k.strip()), float(v.strip())
        except ValueError:
            continue
        if 0 <= lcn < 4096 and 0.1 <= mhz <= 6000:
            out[lcn] = round(mhz * 1e6)
    return dict(list(out.items())[:512])


class DmrPlugin(Plugin):
    id = "dmr"
    name = "DMR"
    description = ("Decodes DMR (Tier II) on FM channels, repeater and direct-mode (simplex): lists calls with "
                   "talkgroup, radio ID, time slot, colour code and talker alias, flags encrypted calls, alerts on "
                   "chosen talkgroups or IDs, and silences the digital noise. Voice audio needs a separate decoder "
                   "program (DMR voice uses the proprietary AMBE+2 codec); encrypted voice is not decrypted.")
    version = "1.0"
    input = INPUT_DISCRIMINATOR
    modes = ("FM",)
    replaces_audio = True
    trunking = ("talkgroups", "following")         # the program's tabs in the settings (API 5; ignored before)
    columns = (("time", "Time"), ("channel", "Channel"), ("slot", "Slot"), ("cc", "CC"), ("type", "Call"),
               ("to", "To (talkgroup / ID)"), ("from", "From (radio ID)"), ("alias", "Talker alias"),
               ("duration", "Seconds"), ("status", "Status"))
    settings = (
        Setting("alert_ids", "Alert on talkgroups / radio IDs", "text", "",
                "Comma-separated numbers or ranges, e.g. 91, 3100, 3101000-3101999; a call to or from one of "
                "them alerts"),
        Setting("mute", "Silence the digital noise", "bool", True,
                "While a DMR signal is received, play silence (or the decoder program's audio) instead of "
                "the buzz"),
        Setting("decoder", "Voice decoder command (optional)", "text", "",
                "A program that reads 48 kHz 16-bit mono FM discriminator audio on its standard input and "
                "writes 16-bit audio on its standard output, such as a DSD build that supports pipes; one runs "
                "for each DMR channel (up to 4). Only enter programs you trust."),
        Setting("decoder_rate", "Decoder output sample rate (Hz)", "int", 8000, minimum=8000, maximum=48000),
        Setting("decoder_channels", "Decoder output channels", "choice", "1",
                choices=(("1", "Mono"), ("2", "Stereo (mixed to mono)"))),
        Setting("ignore_squelch", "Decode while the squelch is closed", "bool", False,
                "Normally only blocks with the squelch open are decoded"),
        Setting("follow", "Follow Tier III voice grants (trunking)", "bool", False,
                "On a DMR Tier III control channel, receive each voice call on its traffic channel as a "
                "temporary channel (needs the channel plan below). The Talkgroups tab names talkgroups and locks "
                "them out; the Following tab sets how calls are received"),
        Setting("channel_plan", "Trunking channel plan", "text", "",
                "Logical channel numbers and their frequencies in MHz, e.g. 1=451.0125, 2=451.5125"),
        word_wrap_setting(False),
    )

    def __init__(self, host):
        super().__init__(host)
        self._chans: dict[str, _Chan] = {}
        self._active: dict[str, float] = {}          # channel id -> monotonic time of the last DMR burst
        self._decoders: dict[str, _Decoder] = {}
        self._decoder_failed: dict[str, float] = {}
        self._decoder_seen: dict[str, float] = {}
        self._calls = 0
        self._keys = uuid.uuid4().hex[:8]      # row keys unique across restarts
        self._ids: list[tuple[int, int]] = []
        self._mute = True
        self.settings_changed()

    # ------------------------------------------------------------ settings
    def settings_changed(self) -> None:
        self._ids = parse_ids(self.host.setting("alert_ids"))
        self._follow = bool(self.host.setting("follow"))
        self._plan = parse_channel_plan(self.host.setting("channel_plan"))
        self._mute = bool(self.host.setting("mute"))
        self._close_decoders()

    def wants_audio_for(self, channel_id: str) -> bool:
        t = self._active.get(channel_id)
        if t is None or time.monotonic() - t > AUDIO_HOLD:
            return False
        return self._mute or channel_id in self._decoders

    # ------------------------------------------------------------ decoding
    def process(self, block: ChannelBlock) -> None:
        cid = block.channel_id
        ch = self._chans.get(cid)
        if ch is None:
            ch = self._chans[cid] = _Chan(cid, block.channel_name, block.frequency,
                                          Receiver(lambda b, cid=cid: self._burst(cid, b)))
        ch.name, ch.freq = block.channel_name, block.frequency
        now = time.monotonic()
        self._decoder_seen[cid] = now
        self._reap_decoders(now)
        on = block.squelch_open or bool(self.host.setting("ignore_squelch"))
        dec = self._decoders.get(cid)
        if dec is not None:
            if dec.alive:
                dec.feed(block.samples if on else np.zeros(len(block.samples), dtype=np.float32))
            else:
                self._decoder_stopped(cid, dec)
        if not on:
            ch.held = block
            self._expire_calls(ch, block.time + len(block.samples) / AUDIO_RATE)
            return
        blocks = [block]
        if ch.held is not None and ch.held.start + len(ch.held.samples) == block.start:
            blocks.insert(0, ch.held)                # the start of the transmission, before the squelch opened
        ch.held = None
        found = False
        for b in blocks:
            if ch.next_start is not None and b.start != ch.next_start:
                ch.receiver.reset()                  # samples were lost: start over
            ch.next_start = b.start + len(b.samples)
            ch.end_time = float(b.time) + len(b.samples) / AUDIO_RATE
            before = self._active.get(cid)
            ch.receiver.push(b.samples)
            found = found or self._active.get(cid) != before
        if found and cid not in self._decoders:
            self._start_decoder(cid)
        self._expire_calls(ch, ch.end_time)
        self._show_calls(ch)

    def channel_removed(self, channel_id: str) -> None:
        ch = self._chans.pop(channel_id, None)
        if ch is not None:
            for call in ch.calls.values():
                self._end(ch, call)
            self._show_calls(ch)
        self._active.pop(channel_id, None)

    def stop(self) -> None:
        for cid in list(self._chans):
            self.channel_removed(cid)
        self._close_decoders()

    @classmethod
    def self_test(cls, run) -> str:
        call = C.voice_call_bursts(cc=1, dst=5678, src=1234, group=False, superframes=1)
        calls = [(r["to"], r["from"]) for r in run(discriminator(C.repeater_symbols(call, [], cc=1)))]
        if calls != [(5678, 1234)]:
            raise RuntimeError(f"repeater call decoded {calls}")
        # Direct mode (simplex) with a talker alias.
        dm = C.voice_call_bursts(cc=1, dst=9, src=2401234, group=True, bs=False, talker_alias="PD0ABC Jan")
        rows = run(discriminator(C.direct_symbols(dm), lead=2000))
        hit = [r for r in rows if r.get("from") == 2401234]
        if not hit:
            raise RuntimeError(f"direct-mode call not decoded: {[(r.get('to'), r.get('from')) for r in rows]}")
        if hit[-1].get("alias") != "PD0ABC Jan":
            raise RuntimeError(f"talker alias wrong: {hit[-1].get('alias')!r}")
        return f"repeater call, direct-mode call + talker alias {hit[-1].get('alias')!r} decoded"

    def _burst(self, cid: str, b: Burst) -> None:
        ch = self._chans[cid]
        self._active[cid] = time.monotonic()
        t = ch.time_of(b.pos)
        key = f"s{b.slot}" if b.slot else f"p{b.phase}"
        call = ch.calls.get(key)
        if b.sync is None or b.sync.endswith("_voice"):
            if call is None:
                call = self._new_call(ch, key, b.slot, t)
            call.voice += 1
            call.last = t
            call.direct = call.direct or b.direct
            if b.emb is not None:
                call.emb_ok += 1
                call.encrypted = call.encrypted or bool(b.emb[1])
                if call.cc is None:
                    call.cc = b.emb[0]
            if b.lc is not None:
                if "ta" in b.lc:
                    self._talker_alias(ch, call, b.lc)
                elif "gps" not in b.lc:
                    self._apply_lc(ch, key, call, b.lc, t)
        elif b.data_type == C.DT_VOICE_LC_HEADER and b.lc is not None and "group" in b.lc:
            if call is None:
                call = self._new_call(ch, key, b.slot, t)
            call = self._apply_lc(ch, key, call, b.lc, t)
            call.cc, call.last, call.direct = b.cc, t, call.direct or b.direct
        elif b.data_type == C.DT_TERMINATOR and call is not None:
            if b.lc is not None and "group" in b.lc:
                call = self._apply_lc(ch, key, call, b.lc, t)
            call.last = t
            self._end(ch, call)
        elif b.data_type == C.DT_PI_HEADER and call is not None:
            call.encrypted, call.dirty = True, True
        elif b.data_type == C.DT_CSBK and b.lc is not None:
            self._csbk(ch, b, t)

    # ------------------------------------------------------------ trunking (Tier III grants)
    def _csbk(self, ch: _Chan, b: Burst, t: float) -> None:
        c = b.lc
        if c.get("vendor") and not ch.vendor_seen:
            ch.vendor_seen = True
            self.host.message(f"{ch.name}: {c['vendor']} control signalling seen (not decoded; only standard "
                              "Tier III grants are followed)")
        if "grant" not in c:
            return
        now = time.monotonic()
        key = (c["lpcn"], c["lsn"], c["dst"], c["src"])
        if now - ch.grants.get(key, -1e9) < GRANT_REPEAT_S:
            ch.grants[key] = now                       # grants repeat while the call runs
            return
        ch.grants[key] = now
        for k in [k for k, v in ch.grants.items() if now - v > 60]:
            del ch.grants[k]
        freq = self._plan.get(c["lpcn"])
        self.host.publish({
            "_key": f"{self._keys}:g{len(ch.grants)}:{now}", "time": datetime.fromtimestamp(t).strftime("%H:%M:%S"),
            "channel": ch.name, "frequency": round(ch.freq / 1e6, 5), "slot": str(c["lsn"] + 1),
            "cc": "" if b.cc is None else b.cc, "type": f"grant: {c['grant']}" + (" EMERGENCY" if c["emergency"]
                                                                                  else ""),
            "to": c["dst"], "from": c["src"], "talkgroup": c["dst"] if c["group"] else None, "alias": "",
            "duration": "", "status": (f"channel {c['lpcn']} = {freq / 1e6:.5f} MHz" if freq
                                       else f"channel {c['lpcn']} (not in the channel plan)"),
            "alert": any(lo <= v <= hi for v in (c["dst"], c["src"]) for lo, hi in self._ids)})
        if not (self._follow and freq and "voice" in c["grant"]):
            return
        if any(f == freq for f, _ in ch.follows.values()):
            return                                     # already receiving that channel
        label = (f"TG {c['dst']}" if c["group"] else f"ID {c['dst']}") + f" ← {c['src']}"
        fid = self.host.follow(freq, "FM", 12_500.0, label=label, hold=2.0, decoders=["dmr"],
                               talkgroup=c["dst"] if c["group"] else None, source=c["src"])
        if fid:
            ch.follows[fid] = (freq, now)
        for k in [k for k, (_, at) in ch.follows.items() if now - at > 600]:
            del ch.follows[k]

    def _new_call(self, ch: _Chan, key: str, slot: Optional[int], t: float) -> _Call:
        self._calls += 1
        call = _Call(self._calls, slot, t, t)
        ch.calls[key] = call
        return call

    def _apply_lc(self, ch: _Chan, key: str, call: _Call, lc: dict, t: float) -> _Call:
        if call.has_lc and (lc["group"], lc["dst"], lc["src"]) != (call.group, call.dst, call.src):
            self._end(ch, call)                       # someone else on the slot now
            call = self._new_call(ch, key, call.slot, t)
        call.group, call.dst, call.src = lc["group"], lc["dst"], lc["src"]
        call.encrypted = call.encrypted or bool(lc["options"] & 0x40)
        call.emergency = call.emergency or bool(lc["options"] & 0x80)
        call.has_lc = call.dirty = True
        return call

    def _talker_alias(self, ch: _Chan, call: _Call, lc: dict) -> None:
        """Collect a talker-alias fragment and, once decodable, set the call's alias text."""
        call.ta_frags[lc["ta"]] = lc["raw"]
        info = C.assemble_talker_alias(call.ta_frags)
        if info and info["text"] and info["text"] != call.alias:
            call.alias, call.alias_fmt, call.dirty = info["text"], info["format"], True

    def _end(self, ch: _Chan, call: _Call) -> None:
        if not call.ended:
            call.ended = call.dirty = True

    def _expire_calls(self, ch: _Chan, now: float) -> None:
        for call in ch.calls.values():
            if not call.ended and now - call.last > CALL_TIMEOUT:
                self._end(ch, call)
        self._show_calls(ch)

    def _show_calls(self, ch: _Chan) -> None:
        for key, call in list(ch.calls.items()):
            if call.confirmed and (call.dirty or (not call.ended and call.last - call.shown_at >= CALL_REFRESH)):
                self._publish(ch, call)
            if call.ended:
                del ch.calls[key]

    def _publish(self, ch: _Chan, call: _Call) -> None:
        call.dirty, call.shown_at = False, call.last
        alert = self._alert_match(call)
        self.host.publish({
            "_key": f"{self._keys}:{ch.cid}:{call.n}", "time": datetime.fromtimestamp(call.start).strftime("%H:%M:%S"),
            "channel": ch.name, "frequency": round(ch.freq / 1e6, 5),
            "slot": "—" if call.direct else str(call.slot or ""),
            "cc": "" if call.cc is None else call.cc, "type": call.kind(),
            "to": "" if call.dst is None else call.dst, "from": "" if call.src is None else call.src,
            "alias": call.alias or "", "duration": round(max(0.0, call.last - call.start), 1),
            "status": "ended" if call.ended else "on air", "alert": alert})
        if call.alias and not call.alias_shown:
            call.alias_shown = True
            self.host.message(f"DMR talker alias on {ch.name}: {call.alias}"
                              + (f" (ID {call.src})" if call.src is not None else ""))
        if alert and not call.alerted:
            call.alerted = True
            where = f"{ch.name}" + (f", slot {call.slot}" if call.slot else "")
            to = f"talkgroup {call.dst}" if call.group else f"ID {call.dst}"
            self.host.alert(f"DMR call to {to} from {call.src} ({where})")

    def _alert_match(self, call: _Call) -> bool:
        if not call.has_lc:
            return False
        return any(lo <= v <= hi for v in (call.dst, call.src) if v is not None for lo, hi in self._ids)

    # ------------------------------------------------------------ voice decoder program
    def _start_decoder(self, cid: str) -> None:
        command = str(self.host.setting("decoder")).strip()
        if not command or len(self._decoders) >= MAX_DECODERS:
            return
        if time.monotonic() - self._decoder_failed.get(cid, -1e9) < DECODER_RETRY_S:
            return
        try:
            self._decoders[cid] = _Decoder(command, int(self.host.setting("decoder_rate")),
                                           int(self.host.setting("decoder_channels")),
                                           lambda a, rate, cid=cid: self._decoded(cid, a, rate))
        except (OSError, ValueError) as e:
            self._decoder_failed[cid] = time.monotonic()
            self.host.message(f"cannot start the voice decoder ({command}): {e}")

    def _decoded(self, cid: str, audio: np.ndarray, rate: int) -> None:
        self.host.play(cid, audio, rate)
        if len(audio) and float(np.max(np.abs(audio))) > 0.01:
            self._active[cid] = time.monotonic()

    def _decoder_stopped(self, cid: str, dec: _Decoder) -> None:
        self._decoders.pop(cid, None)
        self._decoder_failed[cid] = time.monotonic()
        if not dec.closing:
            self.host.message(f"the voice decoder stopped (exit code {dec.proc.returncode}); "
                              f"trying again in {DECODER_RETRY_S:.0f} s")
        dec.close()

    def _reap_decoders(self, now: float) -> None:
        for cid, dec in list(self._decoders.items()):
            if now - self._decoder_seen.get(cid, now) > DECODER_IDLE_S:
                self._decoders.pop(cid, None)
                dec.close()

    def _close_decoders(self) -> None:
        decoders, self._decoders = self._decoders, {}
        for dec in decoders.values():
            dec.close()


# ---------------------------------------------------------------------------- test signals

def discriminator(symbols: list[int], deviation_hz: float = 2_500.0, noise: float = 0.0,
                  seed: int = 0, lead: int = 0) -> np.ndarray:
    """What the channel's FM discriminator gives for a DMR symbol stream (1.0 = deviation_hz)."""
    x = C.fsk4_deviation(symbols, AUDIO_RATE) / deviation_hz
    if lead:
        x = np.concatenate((np.zeros(lead), x))
    if noise:
        x = x + np.random.default_rng(seed).normal(0.0, noise, len(x))
    return x.astype(np.float32)
