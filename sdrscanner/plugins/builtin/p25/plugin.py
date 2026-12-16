"""P25 trunking: control channel decoding, call log, and following voice calls on any receiver.

Attach the plugin to a channel on a P25 control channel. The plugin:

* demodulates it as differential phase (C4FM, CQPSK and simulcast LSM alike; see
  demod.py) and decodes the trunking signalling: band plans (IDEN_UP), the
  system, RFSS and site, adjacent sites, Motorola patches and every voice grant;
* lists each call (talkgroup, radio ID, frequency, TDMA slot, encrypted and
  emergency flags) in its tab and, optionally, appends it to a daily CSV file;
* follows calls: the program receives the voice channel as a temporary channel,
  on the receiver that covers it, or on a spare receiver set to "follow trunked
  voice calls" that retunes for each call (Radio > Receivers > Extra receivers);
* plays the voice through the user's own DSD-FME program (see voice.py), because
  P25 voice uses proprietary vocoders this program doesn't include;
* handles encrypted calls as the user chooses: mute them (followed and logged,
  never heard) or ignore them (logged only). It never decrypts anything.

Uses only the public plugin API.
"""

from __future__ import annotations

import csv
import os
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Optional

import numpy as np

from sdrscanner.plugins.api import (
    INPUT_IQ, ChannelBlock, Plugin, Setting, csv_safe, in_ranges, parse_ranges, word_wrap_setting,
)

from . import messages as M
from .demod import SymbolDemod, fsk4_audio, slice_dibits
from .phase1 import FrameReceiver
from .voice import OUT_RATE, VoiceDecoder

RATE = 48_000
FOLLOW_PREFIX = "follow:"
MODULATION_SWITCH_S = 2.5          # no frame sync for this long: try the other demodulator ("auto")
DECODER_RETRY_S = 20.0
MAX_DECODERS = 6
VOICE_HOLD_S = 1.0                 # voice channel quiet this long: the follow ends (the call may go on)
REFOLLOW_S = 2.0                   # a call whose follow ended is followed again after this (if still granted)
IDLE_DECODER_S = 60.0              # an idle decoder program is kept this long for the next call
MAX_IDLE_DECODERS = 2
FOLLOWING = ("following", "encrypted (muted)")
CSV_FIELDS = ("start", "end", "seconds", "system", "site", "talkgroup", "talkgroup_name", "source",
              "frequency_mhz", "slot", "type", "encrypted", "emergency", "status")


@dataclass
class _Call:
    n: int
    key: tuple                        # (group?, talkgroup)
    tg: int
    group: bool
    source: Optional[int]
    channel: int
    freq: Optional[float]
    slot: Optional[int]
    start: float
    last: float
    encrypted: bool = False
    emergency: bool = False
    patch: bool = False
    fid: str = ""                     # follow id ("" = not followed)
    status: str = "on air"
    name: str = ""
    ended: bool = False
    shown: float = 0.0
    unfollowed_at: float = 0.0        # when its follow ended while the call went on


@dataclass
class _Site:
    """What one control channel told us."""

    cid: str
    name: str
    freq: float
    demod: SymbolDemod
    receiver: FrameReceiver
    c4fm: bool = False
    started: float = 0.0
    last_sync: float = 0.0
    nac: Optional[int] = None
    wacn: Optional[int] = None
    sysid: Optional[int] = None
    rfss: Optional[int] = None
    site: Optional[int] = None
    idens: M.IdenTable = field(default_factory=M.IdenTable)
    adjacent: dict = field(default_factory=dict)
    patches: dict = field(default_factory=dict)
    calls: dict = field(default_factory=dict)     # key -> _Call
    announced: str = ""
    no_plan_warned: set = field(default_factory=set)
    resample: Optional["_Resampler"] = None


@dataclass
class _Follow:
    """A voice channel being received for one or more calls (Phase 2: up to one per slot)."""

    fid: str
    freq: float
    phase: int
    site_cid: str
    calls: dict = field(default_factory=dict)     # call key -> slot (None for Phase 1)
    demod: Optional[SymbolDemod] = None
    receiver: Optional[FrameReceiver] = None
    decoder: Optional[VoiceDecoder] = None
    last_block: float = 0.0
    mute_slots: set = field(default_factory=set)
    play_slots: set = field(default_factory=set)
    muted: bool = False
    resample: Optional["_Resampler"] = None
    channel_id: str = ""
    created: float = field(default_factory=time.time)
    voice_seen: bool = False          # voice frames received (end-of-call frames count only after them)


def _discard(_audio) -> None:
    pass


def _close_later(dec: VoiceDecoder) -> None:
    """Close a decoder program without waiting for it here (closing can take a moment)."""
    threading.Thread(target=dec.close, name="p25-voice-close", daemon=True).start()


class _Resampler:
    """Linear-interpolation resampler for complex blocks to 48 kHz (only used if the tap isn't 48 kHz)."""

    def __init__(self, rate: float):
        self.step = rate / RATE
        self.t = 0.0
        self.last = 0j

    def push(self, x: np.ndarray) -> np.ndarray:
        x = np.concatenate(([self.last], np.asarray(x, np.complex64)))
        n = int(np.floor((len(x) - 1 - self.t) / self.step)) + 1
        if n <= 0:
            self.t -= len(x) - 1
            self.last = x[-1]
            return np.zeros(0, np.complex64)
        ts = self.t + np.arange(n) * self.step
        i = np.floor(ts).astype(int)
        f = (ts - i).astype(np.float32)
        y = x[i] * (1 - f) + x[np.minimum(i + 1, len(x) - 1)] * f
        self.t = ts[-1] + self.step - (len(x) - 1)
        self.last = x[-1]
        return y.astype(np.complex64)


class P25Plugin(Plugin):
    id = "p25"
    name = "P25 trunking"
    description = ("Decodes P25 control channels (Phase 1 and Phase 2 systems; C4FM, CQPSK and simulcast): the "
                   "system and site, every voice grant, Motorola patches. Lists calls with talkgroup, radio ID, "
                   "encryption and emergency flags, writes a CSV call log, and follows calls on a spare receiver. "
                   "Voice is played through your own DSD-FME program (P25 voice uses proprietary codecs this "
                   "program doesn't include). Encrypted calls are muted or ignored, never decrypted.")
    version = "2.0"
    author = "SDR Scanner"
    api_version = 3
    input = INPUT_IQ
    iq_rate = 48_000.0
    modes = ("FM",)
    replaces_audio = True
    permissions = ("process", "listen", "files")
    columns = (("time", "Time"), ("site", "Site"), ("talkgroup", "Talkgroup"), ("tg_name", "Name"),
               ("source", "Radio ID"), ("frequency", "MHz"), ("slot", "Slot"), ("type", "Call"),
               ("flags", "Flags"), ("status", "Status"), ("duration", "Seconds"))
    settings = (
        Setting("follow", "Follow voice calls", "bool", True,
                "Receive each call on its voice channel (on a receiver that covers it, or on an extra receiver "
                "set to follow trunked voice calls). Talkgroups locked out in Radio > Talkgroups are not followed."),
        Setting("decoder", "DSD-FME program", "text", "",
                "Full path of your dsd-fme executable (e.g. C:\\dsd-fme\\dsd-fme.exe). It decodes the voice; "
                "without it calls are logged and followed but not heard. Only enter programs you trust."),
        Setting("decoder_args", "Extra DSD-FME options", "text", "",
                "Added to the command line, e.g. -N for its text interface. Leave empty normally."),
        Setting("encrypted", "Encrypted calls", "choice", "mute",
                "Encrypted calls can't be heard. Mute: follow and log them, play nothing. Ignore: log them but "
                "don't follow them (keeps receivers free for calls you can hear).",
                choices=(("mute", "Mute (follow and log, no audio)"), ("ignore", "Ignore (log only, don't follow)"))),
        Setting("private", "Follow private (radio-to-radio) calls", "bool", False),
        Setting("call_timeout", "End a call after no updates for (s)", "float", 3.0, minimum=1.0, maximum=30.0),
        Setting("modulation", "Control channel modulation", "choice", "auto",
                "Auto tries both. Simulcast (LSM) and CQPSK systems are 'linear'; single-site systems are "
                "usually C4FM.", choices=(("auto", "Auto"), ("cqpsk", "CQPSK / LSM (simulcast)"), ("c4fm", "C4FM"))),
        Setting("csv", "Write a CSV call log", "bool", True,
                "One file a day, p25-calls-YYYY-MM-DD.csv, a row per call when it ends"),
        Setting("csv_folder", "CSV log folder", "text", "",
                "Empty: the p25 folder in the recordings folder"),
        Setting("alert_tgs", "Alert on talkgroups / radio IDs", "text", "",
                "Comma-separated numbers or ranges, e.g. 17500, 17400-17499"),
        Setting("alert_emergency", "Alert on emergency calls", "bool", True),
        word_wrap_setting(False),
    )

    def __init__(self, host):
        super().__init__(host)
        self._sites: dict[str, _Site] = {}
        self._follows: dict[str, _Follow] = {}         # follow id -> _Follow
        self._calls_n = 0
        self._keys = uuid.uuid4().hex[:8]
        self._lock = threading.Lock()
        self._decoder_failed = 0.0
        self._no_decoder_said = False
        self._csv_failed = False
        self._ranges: list = []
        self._idle: list[tuple[tuple, float, VoiceDecoder]] = []      # (key, since, decoder) kept for reuse
        self._made_dirs: set[Path] = set()            # CSV folders already created
        self._default_dir: Optional[Path] = None
        self.settings_changed()

    # ------------------------------------------------------------ settings
    def settings_changed(self) -> None:
        self._ranges = parse_ranges(self.host.setting("alert_tgs"))
        for f in list(self._follows.values()):
            if f.decoder is not None:
                _close_later(f.decoder)
                f.decoder = None
        idle, self._idle = self._idle, []
        for _key, _t, dec in idle:
            _close_later(dec)
        for s in self._sites.values():
            self._apply_modulation(s, reset=True)

    def _apply_modulation(self, s: _Site, reset: bool = False) -> None:
        m = self.host.setting("modulation")
        want = s.c4fm if m == "auto" else (m == "c4fm")
        if want != s.demod.c4fm or reset:
            s.c4fm = want
            s.demod = SymbolDemod(RATE, 4800, c4fm=want)

    def wants_audio_for(self, channel_id: str) -> bool:
        return channel_id.startswith(FOLLOW_PREFIX) and channel_id[len(FOLLOW_PREFIX):] in self._follows

    # ------------------------------------------------------------ blocks
    def process(self, block: ChannelBlock) -> None:
        cid = block.channel_id
        now = time.time()
        if cid.startswith(FOLLOW_PREFIX) and cid[len(FOLLOW_PREFIX):] in self._follows:
            self._voice_block(self._follows[cid[len(FOLLOW_PREFIX):]], block, now)
        elif not cid.startswith(FOLLOW_PREFIX):
            self._control_block(cid, block, now)
        self._housekeeping(now)

    def _iq(self, holder, block: ChannelBlock) -> np.ndarray:
        x = np.asarray(block.samples)
        if abs(block.rate - RATE) < 1:
            return x
        if holder.resample is None or abs(holder.resample.step - block.rate / RATE) > 1e-9:
            holder.resample = _Resampler(block.rate)
        return holder.resample.push(x)

    def _control_block(self, cid: str, block: ChannelBlock, now: float) -> None:
        s = self._sites.get(cid)
        if s is None:
            s = _Site(cid, block.channel_name, block.frequency, SymbolDemod(RATE, 4800), None, started=now)
            s.receiver = FrameReceiver(lambda k, info, cid=cid: self._control_frame(cid, k, info))
            self._sites[cid] = s
            self._apply_modulation(s, reset=True)
        s.name, s.freq = block.channel_name, block.frequency
        before = s.receiver.syncs
        s.receiver.push(s.demod.push(self._iq(s, block)))
        if s.receiver.syncs != before:
            s.last_sync = now
        elif self.host.setting("modulation") == "auto" and \
                now - max(s.last_sync, s.started) > MODULATION_SWITCH_S:
            s.c4fm = not s.c4fm                       # nothing decodes: try the other demodulator
            s.demod = SymbolDemod(RATE, 4800, c4fm=s.c4fm)
            s.started = now

    def channel_removed(self, channel_id: str) -> None:
        if channel_id.startswith(FOLLOW_PREFIX):
            f = self._follows.get(channel_id[len(FOLLOW_PREFIX):])
            if f is not None:
                # The program ended the follow (quiet for a while, or its receiver went to a more
                # important call). Calls still granted are followed again (see _grant).
                site = self._sites.get(f.site_cid)
                for key in list(f.calls):
                    call = site.calls.get(key) if site is not None else None
                    if call is not None and call.fid == f.fid:
                        call.unfollowed_at = time.time()
                self._drop_follow(f, ended=True)
            return
        s = self._sites.pop(channel_id, None)
        if s is not None:
            for call in list(s.calls.values()):
                self._end_call(s, call, time.time())

    def stop(self) -> None:
        for cid in list(self._sites):
            self.channel_removed(cid)
        for f in list(self._follows.values()):
            self._drop_follow(f, ended=False)
        idle, self._idle = self._idle, []
        for _key, _t, dec in idle:
            _close_later(dec)

    # ------------------------------------------------------------ control channel messages
    def _control_frame(self, cid: str, kind: str, info: dict) -> None:
        s = self._sites.get(cid)
        if s is None:
            return
        now = time.time()
        if kind == "nid":
            if s.nac != info["nac"]:
                s.nac = info["nac"]
                s.receiver.expect_nac = s.nac
            return
        if kind == "tsbk":
            msg = M.parse_tsbk(info["tsbk"])
        elif kind == "lc":
            msg = M.parse_lc(info["lc"])
        else:
            return
        if msg is not None:
            self._message_in(s, msg, now)

    def _message_in(self, s: _Site, msg: dict, now: float) -> None:
        k = msg["kind"]
        if k == "iden":
            if s.idens.update(msg):
                s.no_plan_warned.clear()
        elif k == "network":
            s.wacn, s.sysid = msg["wacn"], msg["sysid"]
            self._announce(s)
        elif k == "rfss":
            s.sysid, s.rfss, s.site = msg["sysid"], msg["rfss"], msg["site"]
            self._announce(s)
        elif k == "adjacent":
            s.adjacent[(msg["rfss"], msg["site"])] = msg["channel"]
        elif k == "patch":
            s.patches[msg["supergroup"]] = msg["members"]
        elif k == "patch_end":
            s.patches.pop(msg["supergroup"], None)
        elif k == "grant":
            self._grant(s, msg, now)
        elif k == "grant_update":
            for u in msg["updates"]:
                self._grant(s, {"group": True, "talkgroup": u["talkgroup"], "channel": u["channel"],
                                "source": None, "encrypted": u.get("encrypted"),
                                "emergency": u.get("emergency"), "patch": msg.get("patch", False)}, now)

    def _announce(self, s: _Site) -> None:
        if s.sysid is None:
            return
        text = f"system {s.sysid:03X}" + (f" (WACN {s.wacn:05X})" if s.wacn is not None else "")
        if s.site is not None:
            text += f", RFSS {s.rfss} site {s.site}"
            info = self._lookup("site", (s.sysid, s.rfss, s.site))
            if info and info.get("name"):
                text += f" — {info['name']}"
        if s.nac is not None:
            text += f", NAC {s.nac:03X}"
        if text != s.announced:
            s.announced = text
            self.host.message(f"{s.name}: {text}")

    def _lookup(self, kind: str, key) -> Optional[dict]:
        fn = getattr(self.host, "lookup", None)
        if fn is None:
            return None
        try:
            r = fn(kind, key)
        except Exception:
            return None
        return r if isinstance(r, dict) else None

    def _site_text(self, s: _Site) -> str:
        if s.site is None:
            return s.name
        return f"{s.rfss}-{s.site}"

    # ------------------------------------------------------------ calls
    def _grant(self, s: _Site, g: dict, now: float) -> None:
        group = bool(g.get("group", True))
        tg = int(g["talkgroup"])
        key = (group, tg)
        where = s.idens.lookup(g["channel"])
        freq, slot = where if where else (None, None)
        call: Optional[_Call] = s.calls.get(key)
        if call is not None and not call.ended and call.channel == g["channel"]:
            call.last = now
            if call.freq is None and freq is not None:          # the band plan has arrived since
                call.freq, call.slot = freq, slot
                call.status = self._maybe_follow(s, call, self._lookup("talkgroup", tg) if group else None)
                call.shown = 0.0
            if g.get("source"):
                call.source = g["source"]
            if g.get("encrypted") is not None and bool(g["encrypted"]) != call.encrypted:
                self._set_encrypted(s, call, bool(g["encrypted"]))
            if g.get("emergency"):
                call.emergency = True
            if not call.fid and call.unfollowed_at and call.status in FOLLOWING and call.freq is not None \
                    and now - call.unfollowed_at >= REFOLLOW_S:
                call.unfollowed_at = 0.0                   # its follow ended but the call goes on
                call.status = self._maybe_follow(s, call, self._lookup("talkgroup", tg) if group else None)
                call.shown = 0.0
            self._show(s, call, now)
            return
        if call is not None and not call.ended:
            self._end_call(s, call, now)              # the talkgroup moved to another channel
        if freq is None and g["channel"] not in s.no_plan_warned:
            s.no_plan_warned.add(g["channel"])
        self._calls_n += 1
        info = self._lookup("talkgroup", tg) if group else None
        call = _Call(self._calls_n, key, tg, group, g.get("source"), g["channel"], freq, slot, now, now,
                     encrypted=bool(g.get("encrypted")), emergency=bool(g.get("emergency")),
                     patch=bool(g.get("patch")), name=(info or {}).get("name", "") if info else "")
        if group and tg in s.patches:
            call.patch = True
        s.calls[key] = call
        call.status = self._maybe_follow(s, call, info)
        self._show(s, call, now, force=True)
        self._alert(s, call)

    def _maybe_follow(self, s: _Site, call: _Call, info: Optional[dict]) -> str:
        if call.freq is None:
            return f"channel {M.channel_text(call.channel)} (band plan not received yet)"
        if not self.host.setting("follow"):
            return "on air"
        if not call.group and not self.host.setting("private"):
            return "on air (private call, not followed)"
        if call.encrypted and self.host.setting("encrypted") == "ignore":
            return "encrypted (ignored)"
        if info and info.get("lockout"):
            return "locked out"
        decoder = str(self.host.setting("decoder")).strip()
        if not decoder and not self._no_decoder_said:
            self._no_decoder_said = True
            self.host.message("calls are followed but not heard: set the DSD-FME program in the P25 trunking "
                              "plugin's settings to hear them")
        # Phase 2: another call may already be on this carrier's other slot.
        for f in self._follows.values():
            if abs(f.freq - call.freq) < 1 and f.site_cid == s.cid:
                f.calls[call.key] = call.slot
                call.fid = f.fid
                self._update_follow_audio(call)
                return "encrypted (muted)" if call.encrypted else "following"
        label = (call.name or (f"TG {call.tg}" if call.group else f"ID {call.tg}"))
        if call.source:
            label += f" ← {call.source}"
        fid = self.host.follow(call.freq, "FM", 12_500.0, label=label[:64], hold=VOICE_HOLD_S,
                               decoders=[self.id], talkgroup=call.tg if call.group else None,
                               source=call.source)
        if not fid:
            return "not followed (no receiver free)"
        f = _Follow(fid, call.freq, 2 if call.slot is not None else 1, s.cid, channel_id=FOLLOW_PREFIX + fid)
        f.calls[call.key] = call.slot
        self._follows[fid] = f
        call.fid = fid
        self._update_follow_audio(call)
        return "encrypted (muted)" if call.encrypted else "following"

    def _set_encrypted(self, s: _Site, call: _Call, encrypted: bool) -> None:
        """The call's encryption flag changed (a grant update, or the voice channel's link control)."""
        call.encrypted = encrypted
        call.shown = 0.0
        if encrypted and call.fid and self.host.setting("encrypted") == "ignore":
            f = self._follows.get(call.fid)
            call.status = "encrypted (ignored)"
            if f is not None:
                f.calls.pop(call.key, None)
                call.fid = ""
                if not f.calls:
                    self.host.end_follow(f.fid)
                    self._drop_follow(f, ended=True)
                else:
                    self._update_follow_audio(next(iter(c for c in s.calls.values() if c.fid == f.fid), call))
            return
        if call.status in FOLLOWING:
            call.status = "encrypted (muted)" if encrypted else "following"
        self._update_follow_audio(call)

    def _update_follow_audio(self, call: _Call) -> None:
        f = self._follows.get(call.fid)
        if f is None:
            return
        site = self._sites.get(f.site_cid)
        calls = [site.calls.get(k) for k in f.calls] if site else []
        calls = [c for c in calls if c is not None and not c.ended]
        with self._lock:
            f.play_slots = {c.slot or 0 for c in calls if not c.encrypted}
            f.mute_slots = {c.slot or 0 for c in calls if c.encrypted}
            f.muted = not f.play_slots

    def _expire_calls(self, s: _Site, now: float) -> None:
        timeout = float(self.host.setting("call_timeout"))
        for call in list(s.calls.values()):
            if not call.ended and now - call.last > timeout:
                self._end_call(s, call, now)
            elif not call.ended and now - call.shown >= 2.0:
                self._show(s, call, now)

    def _end_call(self, s: _Site, call: _Call, now: float) -> None:
        if call.ended:
            return
        call.ended = True
        if call.status in ("following", "on air"):
            call.status = "ended"
        elif call.status == "encrypted (muted)":
            call.status = "ended (encrypted, muted)"
        self._show(s, call, now, force=True)
        self._write_csv(s, call)
        if s.calls.get(call.key) is call:
            del s.calls[call.key]
        f = self._follows.get(call.fid)
        if f is not None:
            f.calls.pop(call.key, None)
            if not f.calls:
                self.host.end_follow(f.fid)
                self._drop_follow(f, ended=True)
            else:
                self._update_follow_audio(next(iter(c for c in s.calls.values() if c.fid == f.fid), call))

    def _show(self, s: _Site, call: _Call, now: float, force: bool = False) -> None:
        if not force and now - call.shown < 1.0:
            return
        call.shown = now
        flags = []
        if call.encrypted:
            flags.append("ENCRYPTED")
        if call.emergency:
            flags.append("EMERGENCY")
        if call.patch:
            flags.append("patch")
        slot = "" if call.slot is None else f"TDMA {call.slot + 1}"
        self.host.publish({
            "_key": f"{self._keys}:{call.n}", "time": datetime.fromtimestamp(call.start).strftime("%H:%M:%S"),
            "site": self._site_text(s), "talkgroup": call.tg, "tg_name": call.name,
            "source": "" if not call.source else call.source,
            "frequency": "" if call.freq is None else round(call.freq / 1e6, 5), "slot": slot,
            "type": "group" if call.group else "private", "flags": " ".join(flags), "status": call.status,
            "duration": round(max(0.0, (now if not call.ended else call.last) - call.start), 1),
            "alert": self._alert_match(call)})

    def _alert_match(self, call: _Call) -> bool:
        if call.emergency and self.host.setting("alert_emergency"):
            return True
        return any(in_ranges(v, self._ranges) for v in (call.tg, call.source) if v)

    def _alert(self, s: _Site, call: _Call) -> None:
        if not self._alert_match(call):
            return
        what = "EMERGENCY call" if call.emergency else "Call"
        name = f" ({call.name})" if call.name else ""
        self.host.alert(f"P25 {what} on talkgroup {call.tg}{name}" + (f" from {call.source}" if call.source else ""))

    # ------------------------------------------------------------ CSV
    def _csv_path(self, when: float) -> Path:
        folder = str(self.host.setting("csv_folder")).strip().strip('"')
        base = Path(folder).expanduser() if folder else self._data_dir()
        return base / f"p25-calls-{datetime.fromtimestamp(when).strftime('%Y-%m-%d')}.csv"

    def _data_dir(self) -> Path:
        if self._default_dir is None:
            self._default_dir = Path(self.host.data_dir())
        return self._default_dir

    def _write_csv(self, s: _Site, call: _Call) -> None:
        if not self.host.setting("csv"):
            return
        path = None
        try:
            path = self._csv_path(call.start)
            if path.parent not in self._made_dirs:              # once per folder, not for every call
                path.parent.mkdir(parents=True, exist_ok=True)
                self._made_dirs.add(path.parent)
            with open(path, "a", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh)
                if fh.tell() == 0:                               # a new file: the header first
                    w.writerow(CSV_FIELDS)
                system = "" if s.sysid is None else (f"{s.wacn:05X}." if s.wacn is not None else "") + f"{s.sysid:03X}"
                row = (datetime.fromtimestamp(call.start).isoformat(timespec="seconds"),
                       datetime.fromtimestamp(call.last).isoformat(timespec="seconds"),
                       round(max(0.0, call.last - call.start), 1), system, self._site_text(s), call.tg, call.name,
                       call.source or "", "" if call.freq is None else f"{call.freq / 1e6:.5f}",
                       "" if call.slot is None else call.slot + 1, "group" if call.group else "private",
                       "yes" if call.encrypted else "no", "yes" if call.emergency else "no", call.status)
                w.writerow([csv_safe(v) for v in row])
            self._csv_failed = False
        except (OSError, ValueError) as e:
            self._made_dirs.clear()
            if not self._csv_failed:
                self._csv_failed = True
                where = f" ({path})" if path is not None else ""
                self.host.message(f"cannot write the CSV call log{where}: {e}. Check 'CSV log folder' in the "
                                  "plugin's settings (a local folder you can write to); calls are still listed "
                                  "in the tab, and Export CSV saves them")

    # ------------------------------------------------------------ voice channels
    def _voice_block(self, f: _Follow, block: ChannelBlock, now: float) -> None:
        f.last_block = now
        if f.demod is None:
            site = self._sites.get(f.site_cid)
            baud = 6000 if f.phase == 2 else 4800
            f.demod = SymbolDemod(RATE, baud, c4fm=bool(site and site.c4fm and f.phase == 1))
            if f.phase == 1:
                f.receiver = FrameReceiver(lambda k, info, fid=f.fid: self._voice_frame(fid, k, info),
                                           expect_nac=site.nac if site else None)
        soft = f.demod.push(self._iq(f, block))
        if f.receiver is not None and len(soft):
            f.receiver.push(soft)
        if f.muted or not len(soft):
            return
        dec = self._decoder_for(f)
        if dec is not None:
            dec.feed(fsk4_audio(slice_dibits(soft), RATE // f.demod.baud))

    def _voice_frame(self, fid: str, kind: str, info: dict) -> None:
        f = self._follows.get(fid)
        if f is None:
            return
        site = self._sites.get(f.site_cid)
        if site is None:
            return
        now = time.time()
        for key in list(f.calls):
            call = site.calls.get(key)
            if call is None:
                continue
            if kind == "voice":
                f.voice_seen = True
                call.last = now                    # the call is still on the air
            elif kind == "lc":
                lc = M.parse_lc(info["lc"])
                if lc and lc["kind"] == "voice_user" and lc["talkgroup"] == call.tg:
                    if lc["source"]:
                        call.source = lc["source"]
                    if lc["encrypted"] and not call.encrypted:
                        self._set_encrypted(site, call, True)
                elif lc and lc["kind"] == "call_end" and f.voice_seen:
                    self._end_call(site, call, now)
            elif kind == "tdu" and f.phase == 1 and f.voice_seen:
                # Only after this call's voice: a channel still sends the previous call's
                # terminators for a moment after it is granted again.
                self._end_call(site, call, now)

    def _decoder_key(self, f: _Follow) -> Optional[tuple]:
        """What a decoder program for this voice channel is started with; None = not possible yet."""
        exe = str(self.host.setting("decoder")).strip().strip('"')
        if not exe:
            return None
        p2 = None
        if f.phase == 2:
            site = self._sites.get(f.site_cid)
            p2 = (site.wacn or 0, site.sysid or 0, site.nac or 0) if site is not None else (0, 0, 0)
            if not all(p2):
                return None              # Phase 2 voice can't be unscrambled without the system's IDs yet
        return exe, str(self.host.setting("decoder_args")), f.phase, p2

    def _decoder_for(self, f: _Follow) -> Optional[VoiceDecoder]:
        dec = f.decoder
        key = self._decoder_key(f)
        if dec is not None:
            if dec.alive and dec.key == key:
                return dec
            f.decoder = None
            _close_later(dec)
            if not dec.alive and not dec.closing:
                self._decoder_failed = time.monotonic()
                self.host.message("the DSD-FME program stopped; trying again in "
                                  f"{DECODER_RETRY_S:.0f} s")
                return None
        if key is None or time.monotonic() - self._decoder_failed < DECODER_RETRY_S:
            return None
        # A decoder left running by an earlier call (same program, options and system) is reused.
        for i, (k, _t, idle) in enumerate(self._idle):
            if k == key and idle.alive:
                del self._idle[i]
                idle.on_audio = lambda a, fid=f.fid: self._decoded(fid, a)
                f.decoder = idle
                return idle
        if sum(1 for x in self._follows.values() if x.decoder is not None) >= MAX_DECODERS:
            return None
        exe, args, phase, p2 = key
        if not os.path.isfile(exe):
            self._decoder_failed = time.monotonic()
            self.host.message(f"DSD-FME program not found: {exe}")
            return None
        try:
            f.decoder = VoiceDecoder(exe, args, phase, p2, lambda a, fid=f.fid: self._decoded(fid, a),
                                     self.host.message)
        except (OSError, ValueError) as e:
            self._decoder_failed = time.monotonic()
            self.host.message(f"cannot start DSD-FME ({exe}): {e}")
            return None
        f.decoder.key = key
        return f.decoder

    def _decoded(self, fid: str, a: np.ndarray) -> None:
        """Audio from the decoder program (its own thread)."""
        f = self._follows.get(fid)
        if f is None:
            return
        with self._lock:
            play, muted = set(f.play_slots), f.muted
        if muted:
            return
        if a.ndim == 2:
            cols = [c for c in (0, 1) if c in play]
            if not cols:
                return
            out = a[:, cols].sum(axis=1) if len(cols) > 1 else a[:, cols[0]]
        else:
            out = a
        self.host.play(f.channel_id, np.clip(out, -1.0, 1.0).astype(np.float32), OUT_RATE)

    def _drop_follow(self, f: _Follow, ended: bool) -> None:
        self._follows.pop(f.fid, None)
        dec, f.decoder = f.decoder, None
        if dec is not None:
            # Keep it running for the next call (starting the program takes a while); the rest
            # are closed on another thread so this one keeps decoding the control channel.
            dec.on_audio = _discard
            if ended and dec.alive and getattr(dec, "key", None) is not None \
                    and len(self._idle) < MAX_IDLE_DECODERS:
                self._idle.append((dec.key, time.time(), dec))
            else:
                _close_later(dec)
        site = self._sites.get(f.site_cid)
        if site is not None:
            for key in list(f.calls):
                call = site.calls.get(key)
                if call is not None and call.fid == f.fid:
                    call.fid = ""

    def _housekeeping(self, now: float) -> None:
        for s in list(self._sites.values()):
            self._expire_calls(s, now)
        if self._idle:
            keep = []
            for item in self._idle:
                if item[2].alive and now - item[1] < IDLE_DECODER_S:
                    keep.append(item)
                else:
                    _close_later(item[2])
            self._idle = keep
        for f in list(self._follows.values()):
            never = not f.last_block and time.time() - f.created > 5.0     # refused, or no receiver free
            if never or (f.last_block and now - f.last_block > 30):
                self.host.end_follow(f.fid)
                site = self._sites.get(f.site_cid)
                if never and site is not None:
                    for key in f.calls:
                        call = site.calls.get(key)
                        if call is not None and call.status in ("following", "encrypted (muted)"):
                            call.status = "not followed (no receiver free, or locked out)"
                            self._show(site, call, now, force=True)
                self._drop_follow(f, ended=True)

    # ------------------------------------------------------------ self-test
    @classmethod
    def self_test(cls, run) -> str:
        from .demod import modulate
        from .phase1 import tsdu_dibits
        blocks = [M.tsbk_iden_up(2, 851_006_250, 6_250, tdma_type=3), M.tsbk_network(0xBEE00, 0x2A5, 11),
                  M.tsbk_rfss(0x2A5, 1, 10, 11)]
        grant = [M.tsbk_grant(0x2062, 17500, 1234567), M.tsbk_iden_up(1, 851_012_500, 12_500)]
        dib: list[int] = []
        for i in range(12):
            dib += tsdu_dibits(0x2A0, blocks if i % 2 == 0 else grant)
        x = modulate(np.array(dib), cqpsk=True, snr_db=20.0, offset_hz=120.0)
        rows = run(x, settings={"follow": False, "csv": False})
        hit = [r for r in rows if r.get("talkgroup") == 17500]
        if not hit:
            raise RuntimeError(f"no grant decoded: {rows[:3]}")
        r = hit[-1]
        if r.get("frequency") != round((851_006_250 + 6_250 * 49) / 1e6, 5) or r.get("slot") != "TDMA 1":
            raise RuntimeError(f"wrong channel: {r}")
        return f"CQPSK control channel: TG 17500 from {r['source']} at {r['frequency']} MHz {r['slot']}"
