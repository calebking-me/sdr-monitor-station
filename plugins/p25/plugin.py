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
  never heard) or ignore them (logged only). It never decrypts anything;
* in Advanced mode, gathers everything else the system sends in the clear: talkgroup
  affiliations, registrations, unit status, messages, call alerts, radio checks,
  data and phone calls, acknowledgements, queued and denied requests, the system's
  time, services, sites, band plans and call sign, and on Phase 1 voice channels
  the encryption algorithm and key ID (the voice frames' metadata, not the voice).
  Each kind of data can be turned off, and the extra columns are only shown then
  (visible_columns).

Uses only the public plugin API.
"""

from __future__ import annotations

import calendar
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
NO_SYNC_S = 10.0                   # no control channel this long after a channel starts: say so in its status
STATUS_REFRESH_S = 5.0             # a channel's status line is checked this often
DECODER_RETRY_S = 20.0
MAX_DECODERS = 6
VOICE_HOLD_S = 1.0                 # voice channel quiet this long: the follow ends (the call may go on)
REFOLLOW_S = 2.0                   # a call whose follow ended is followed again after this (if still granted)
IDLE_DECODER_S = 60.0              # an idle decoder program is kept this long for the next call
MAX_IDLE_DECODERS = 2
FOLLOWING = ("following", "encrypted (muted)")
CSV_FIELDS = ("start", "end", "seconds", "system", "site", "talkgroup", "talkgroup_name", "source",
              "frequency_mhz", "slot", "type", "encrypted", "emergency", "status")
EVENT_CSV_FIELDS = ("time", "site", "system", "nac", "event", "talkgroup", "talkgroup_name", "radio_id", "target",
                    "frequency_mhz", "channel", "details")

# Advanced mode. The columns of the basic view, the call details, and those of other activity.
BASE_COLUMNS = ("time", "site", "talkgroup", "tg_name", "source", "frequency", "slot", "type", "flags", "status",
                "duration")
DETAIL_COLUMNS = ("priority", "options", "channel", "system", "nac", "encryption")
EVENT_COLUMNS = ("event", "target", "details")
# Message kind -> (the setting that shows it, its name in the Event column).
EVENTS = {
    "affiliation": ("show_affiliations", "Affiliation"),
    "location": ("show_affiliations", "Location registration"),
    "registration": ("show_registrations", "Registration"),
    "registration_command": ("show_registrations", "Registration request"),
    "deregistration": ("show_registrations", "Deregistration"),
    "status": ("show_unit", "Status"),
    "status_query": ("show_unit", "Status query"),
    "message": ("show_unit", "Message"),
    "call_alert": ("show_unit", "Call alert"),
    "monitor": ("show_unit", "Radio monitor"),
    "extended": ("show_unit", "Radio command"),
    "answer_request": ("show_unit", "Call request"),
    "phone_grant": ("show_data", "Phone call"),
    "phone_user": ("show_data", "Phone call"),
    "data_grant": ("show_data", "Data channel grant"),
    "data_page": ("show_data", "Data page"),
    "ack": ("show_responses", "Acknowledged"),
    "queued": ("show_responses", "Queued"),
    "denied": ("show_responses", "Denied"),
    "time": ("show_system", "System time"),
    "services": ("show_system", "Services"),
    "secondary": ("show_system", "Control channel"),
    "data_channel": ("show_system", "Data channel"),
    "adjacent": ("show_system", "Adjacent site"),
    "rfss": ("show_system", "This site"),
    "network": ("show_system", "Network"),
    "iden": ("show_system", "Band plan"),
    "patch": ("show_system", "Patch"),
    "patch_end": ("show_system", "Patch ended"),
    "station": ("show_system", "Station ID"),
    "other": ("show_other", "Not decoded"),
    "vendor": ("show_other", "Vendor message"),
}
SYSTEM_REFRESH_S = 60.0            # a repeated system broadcast's row is refreshed this often
MAX_EVENT_KEYS = 4000
ESS_AGREE = 2                      # voice frames that must agree on the algorithm and key ID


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
    priority: Optional[int] = None    # Advanced mode: service options of the grant
    options: str = ""
    encryption: str = ""              # algorithm and key ID from the voice channel (Phase 1)
    alg_votes: dict = field(default_factory=dict)


@dataclass
class _Site:
    """What one control channel told us."""

    cid: str
    name: str
    freq: float
    demod: SymbolDemod
    receiver: FrameReceiver
    c4fm: bool = False
    status: str = ""                              # its line at the top of the tab, as last shown
    status_at: float = 0.0
    created: float = field(default_factory=time.time)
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
    version = "2.1"
    author = "SDR Scanner"
    api_version = 5
    trunking = ("talkgroups", "sites", "following")
    input = INPUT_IQ
    iq_rate = 48_000.0
    modes = ("FM",)
    replaces_audio = True
    permissions = ("process", "listen", "files")
    columns = (("time", "Time"), ("site", "Site"), ("event", "Event"), ("talkgroup", "Talkgroup"),
               ("tg_name", "Name"), ("source", "Radio ID"), ("target", "Target"), ("frequency", "MHz"),
               ("slot", "Slot"), ("type", "Call"), ("flags", "Flags"), ("priority", "Priority"),
               ("options", "Options"), ("channel", "Channel"), ("system", "System"), ("nac", "NAC"),
               ("encryption", "Encryption"), ("details", "Details"), ("status", "Status"), ("duration", "Seconds"))
    settings = (
        Setting("follow", "Follow voice calls", "bool", True,
                "Receive each call on its voice channel (on a receiver that covers it, or on an extra receiver "
                "set to follow trunked voice calls). Talkgroups locked out in the Talkgroups tab are not followed."),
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
        Setting("advanced", "Advanced mode", "bool", False,
                "Gather all the metadata the system sends in the clear, with extra columns, and a row for each "
                "kind of activity ticked below (written to a daily p25-events CSV file too, with the CSV call "
                "log on). Right-click the column titles in the tab to hide single columns."),
        Setting("show_details", "Advanced: call details", "bool", True,
                "Priority, service options, channel number, system and NAC columns; on Phase 1 voice channels "
                "also the encryption algorithm and key ID (experimental)"),
        Setting("show_affiliations", "Advanced: talkgroup affiliations", "bool", True,
                "Which radio joins which talkgroup, and radios moving to this site"),
        Setting("show_registrations", "Advanced: registrations", "bool", True,
                "Radios registering on the system and leaving it (switched on and off)"),
        Setting("show_unit", "Advanced: status, messages and radio commands", "bool", True,
                "Status updates, short messages, call alerts (pages), radio checks, inhibits and monitoring"),
        Setting("show_data", "Advanced: data and phone calls", "bool", True,
                "Data channel grants and pages (SNDCP), and telephone interconnect calls"),
        Setting("show_responses", "Advanced: acknowledged, queued and denied requests", "bool", True),
        Setting("show_system", "Advanced: system information", "bool", True,
                "System time, services, this and adjacent sites, control and data channels, band plans, "
                "patches and the station's call sign (each time it changes)"),
        Setting("show_other", "Advanced: messages not decoded", "bool", False,
                "Other messages as hex, for study"),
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
        self._adv = False
        self._events: dict[tuple, dict] = {}          # advanced mode: one row per distinct activity
        self._events_n = 0
        self.settings_changed()

    @classmethod
    def visible_columns(cls, setting) -> tuple:
        """The columns for the current settings: the basic ones, or all of advanced mode's."""
        if not setting("advanced"):
            return BASE_COLUMNS
        shown = set(BASE_COLUMNS) | set(EVENT_COLUMNS) | (set(DETAIL_COLUMNS) if setting("show_details") else set())
        return tuple(k for k, _ in cls.columns if k in shown)

    # ------------------------------------------------------------ settings
    def settings_changed(self) -> None:
        self._status("voice", "")                     # worked out again with the new settings
        self._no_decoder_said = False
        self._ranges = parse_ranges(self.host.setting("alert_tgs"))
        self._adv = bool(self.host.setting("advanced"))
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
            self._site_status(s, now)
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
            self._status(channel_id, "")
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
        if self._adv:
            self._advanced(s, msg, now)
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
            info = self._lookup("site", {"system": self._system(s), "sysid": s.sysid, "rfss": s.rfss,
                                         "site": s.site})
            if info and info.get("name"):
                text += f" — {info['name']}"
        if s.nac is not None:
            text += f", NAC {s.nac:03X}"
        if text != s.announced:
            s.announced = text
            self._site_status(s, time.time())

    # ------------------------------------------------------------ status lines (top of the tab)
    def _status(self, key: str, text: str) -> None:
        """A line at the top of the plugin's tab, where the user looks ("" removes it)."""
        fn = getattr(self.host, "status", None)
        if fn is not None:
            try:
                fn(key, text)
            except Exception:
                pass
        elif text:
            self.host.message(text)                   # programs before 0.9.6: in Messages

    def _problem(self, key: str, text: str) -> None:
        """Something the user must fix: on the tab until it's fixed, and in Messages to keep."""
        self._status(key, text)
        self.host.message(text)

    def _site_status(self, s: _Site, now: float) -> None:
        """A control channel's line: found or not, its system and site, the system configuration it uses."""
        s.status_at = now
        mod = "C4FM" if s.c4fm else "CQPSK"
        if not s.receiver.syncs:
            text = (f"looking for the control channel ({mod})…" if now - s.created < NO_SYNC_S else
                    "no P25 control channel found yet: check the frequency, the signal and 'Control channel "
                    "modulation' (Settings tab)")
        else:
            text = f"P25 control channel ({mod})"
            if s.announced:
                text += f", {s.announced}"
            conf = self._lookup("system", {"frequency": s.freq, "sysid": s.sysid, "rfss": s.rfss, "site": s.site})
            if conf and conf.get("name"):
                text += f". System configuration: {conf['name']}"
            if s.last_sync and now - s.last_sync > NO_SYNC_S:
                text += f". No control channel frames for {now - s.last_sync:.0f} s"
        line = f"{s.name} ({s.freq / 1e6:.4f} MHz): {text}"
        if line != s.status:
            s.status = line
            self._status(s.cid, line)

    def _system(self, s: _Site) -> Optional[str]:
        """The id of the user's system configuration this control channel belongs to (its talkgroups and
        sites), found by its frequency, system ID and site; None without any."""
        info = self._lookup("system", {"frequency": s.freq, "sysid": s.sysid, "rfss": s.rfss, "site": s.site})
        return info.get("id") if info else None

    def _tg_info(self, s: _Site, tg: int) -> Optional[dict]:
        return self._lookup("talkgroup", {"tg": tg, "system": self._system(s)})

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

    @staticmethod
    def _system_text(s: _Site) -> str:
        if s.sysid is None:
            return ""
        return (f"{s.wacn:05X}." if s.wacn is not None else "") + f"{s.sysid:03X}"

    # ------------------------------------------------------------ advanced mode: everything else
    def _advanced(self, s: _Site, msg: dict, now: float) -> None:
        """A row (new, or updated when it repeats) for a message that isn't a call, if its kind is shown."""
        spec = EVENTS.get(msg["kind"])
        if spec is None or not self.host.setting(spec[0]):
            return
        f = self._event_fields(s, msg, now)
        if f is None:
            return
        system = spec[0] == "show_system"
        key = (s.cid, msg["kind"]) + f.pop("key")
        e = self._events.get(key)
        if e is not None:
            e["count"] += 1
            changed = e.get("stable", e["details"]) != f.get("stable", f["details"])
            e.update(f)
            e["last"] = now
            if not changed and now - e["shown"] < (SYSTEM_REFRESH_S if system else 1.0):
                return                                # the same again: shown at most every so often
        else:
            if len(self._events) >= MAX_EVENT_KEYS:
                for k in sorted(self._events, key=lambda k: self._events[k]["last"])[:MAX_EVENT_KEYS // 2]:
                    del self._events[k]
            self._events_n += 1
            e = self._events[key] = {"n": self._events_n, "count": 1, "last": now, "shown": 0.0, **f}
            changed = True
        e["shown"] = now
        tg = e.get("talkgroup")
        name = ""
        if tg:
            info = self._tg_info(s, tg)
            name = (info or {}).get("name", "")
        freq = None
        if e.get("channel"):
            where = s.idens.lookup(e["channel"])
            freq = where[0] if where else None
        details = e["details"] + (f" (×{e['count']})" if e["count"] > 1 and not system else "")
        ids = [v for v in (tg, e.get("source"), e.get("target")) if v]
        self.host.publish({
            "_key": f"{self._keys}:e{e['n']}", "time": datetime.fromtimestamp(now).strftime("%H:%M:%S"),
            "site": self._site_text(s), "event": spec[1], "talkgroup": tg or "", "tg_name": name,
            "source": e.get("source") or "", "target": e.get("target") or "",
            "frequency": "" if freq is None else round(freq / 1e6, 5),
            "channel": M.channel_text(e["channel"]) if e.get("channel") else "",
            "system": self._system_text(s), "nac": "" if s.nac is None else f"{s.nac:03X}", "details": details,
            "alert": any(in_ranges(v, self._ranges) for v in ids)})
        if changed:
            self._write_event_csv(s, spec[1], e, freq, name, now)

    def _event_fields(self, s: _Site, m: dict, now: float) -> Optional[dict]:
        """key (what makes the row distinct), talkgroup, source, target, channel and details of a message."""
        k = m["kind"]
        res = M.RESPONSES
        if k == "affiliation":
            text = f"joined talkgroup {m['talkgroup']}: {res[m['result']]}"
            if m["announcement"] and m["announcement"] != m["talkgroup"]:
                text += f" (announcement group {m['announcement']})"
            return {"key": (m["target"], m["talkgroup"]), "talkgroup": m["talkgroup"], "source": m["target"],
                    "details": text + (", local" if m["local"] else "")}
        if k == "location":
            return {"key": (m["target"],), "talkgroup": m["talkgroup"] or None, "source": m["target"],
                    "details": f"at RFSS {m['rfss']} site {m['site']}: {res[m['result']]}"}
        if k == "registration":
            text = f"registered: {res[m['result']]}, system {m['sysid']:03X}"
            if m["unit"] and m["unit"] != m["source"]:
                text += f", unit ID {m['unit']}"
            return {"key": (m["source"],), "source": m["source"], "details": text}
        if k == "registration_command":
            return {"key": (m["target"],), "source": m["target"], "details": "asked to register"}
        if k == "deregistration":
            return {"key": (m["source"],), "source": m["source"],
                    "details": f"left the system (WACN {m['wacn']:05X}, system {m['sysid']:03X})"}
        if k == "status":
            return {"key": (m["source"], m["target"]), "source": m["source"], "target": m["target"],
                    "details": f"unit status {m['unit_status']}, user status {m['user_status']}"}
        if k == "status_query":
            return {"key": (m["source"], m["target"]), "source": m["source"], "target": m["target"],
                    "details": "status requested"}
        if k == "message":
            return {"key": (m["source"], m["target"], m["message"]), "source": m["source"], "target": m["target"],
                    "details": f"message {m['message']} (0x{m['message']:04X})"}
        if k == "call_alert":
            return {"key": (m["source"], m["target"]), "source": m["source"], "target": m["target"],
                    "details": "call alert (page)"}
        if k == "monitor":
            return {"key": (m["source"], m["target"]), "source": m["source"], "target": m["target"],
                    "details": "radio unit monitor: the radio is made to transmit"}
        if k == "extended":
            return {"key": (m["target"], m["function"]), "target": m["target"],
                    "details": f"{M.named(M.EXTENDED_FUNCTIONS, m['function'], 4)}"
                               + (f", argument {m['argument']}" if m["argument"] else "")}
        if k == "answer_request":
            return {"key": (m["source"], m["target"]), "source": m["source"], "target": m["target"],
                    "details": "radio-to-radio call requested" + (", emergency" if m["emergency"] else "")}
        if k in ("phone_grant", "phone_user"):
            text = "phone call" + (f", {m['timer_s']:.0f} s limit" if m["timer_s"] else "")
            if m.get("encrypted"):
                text += ", encrypted"
            return {"key": (m["target"],), "target": m["target"], "channel": m.get("channel"), "details": text}
        if k == "data_grant":
            text = "data channel granted"
            if m["channel_rx"] and m["channel_rx"] != m["channel"]:
                text += f" (receive {M.channel_text(m['channel_rx'])})"
            return {"key": (m["target"],), "target": m["target"], "channel": m["channel"], "details": text}
        if k == "data_page":
            return {"key": (m["target"],), "target": m["target"], "details": "data page (asked to take data)"}
        if k in ("ack", "queued", "denied"):
            service = M.named(M.SERVICES, m["service"])
            if k == "ack":
                text = f"{service} acknowledged"
            else:
                reasons = M.QUEUE_REASONS if k == "queued" else M.DENY_REASONS
                text = f"{service} {k}: {M.named(reasons, m['reason'])}"
            src = m.get("source") or (m.get("info") if k != "ack" else None)
            return {"key": (m["target"], m["service"], m.get("reason")), "target": m["target"],
                    "source": src, "details": text}
        if k == "time":
            parts, stable = [], []
            if "date" in m:
                parts.append("{:04d}-{:02d}-{:02d}".format(*m["date"]))
            if "time" in m:
                parts.append("{:02d}:{:02d}:{:02d} UTC".format(*m["time"]))
                if "date" in m:
                    drift = round(calendar.timegm((*m["date"], *m["time"], 0, 0, 0)) - now)
                    if abs(drift) < 86_400:
                        parts.append(f"({drift:+d} s from this computer's clock)")
                        stable.append(round(drift / 10))          # the clock itself moves on: not a change
            if "offset_min" in m:
                o = m["offset_min"]
                parts.append(f"local time UTC{'+' if o >= 0 else '-'}{abs(o) // 60}:{abs(o) % 60:02d}")
                stable.append(o)
            return {"key": (), "details": " ".join(parts), "stable": (m.get("date"), *stable)}
        if k == "services":
            return {"key": (), "details": f"available 0x{m['available']:06X}, supported 0x{m['supported']:06X}, "
                                          f"request priority {m['priority']}"}
        if k == "secondary":
            chans = ", ".join(self._chan_text(s, c) for c in m["channels"])
            return {"key": (m["rfss"], m["site"]), "details": f"RFSS {m['rfss']} site {m['site']}: {chans}"}
        if k == "data_channel":
            return {"key": (), "channel": m["channel"], "details": "data (SNDCP) channel of this site"}
        if k == "adjacent":
            info = self._lookup("site", {"system": self._system(s), "sysid": m["sysid"], "rfss": m["rfss"],
                                         "site": m["site"]})
            name = f" ({info['name']})" if info and info.get("name") else ""
            return {"key": (m["sysid"], m["rfss"], m["site"]), "channel": m["channel"],
                    "details": f"system {m['sysid']:03X} RFSS {m['rfss']} site {m['site']}{name}: "
                               f"{self._chan_text(s, m['channel'])}"}
        if k == "rfss":
            return {"key": (), "channel": m["channel"],
                    "details": f"system {m['sysid']:03X} RFSS {m['rfss']} site {m['site']}, control channel "
                               f"{self._chan_text(s, m['channel'])}"}
        if k == "network":
            return {"key": (), "details": f"WACN {m['wacn']:05X}, system {m['sysid']:03X}, control channel "
                                          f"{self._chan_text(s, m['channel'])}"}
        if k == "iden":
            tdma = f", TDMA {m['slots']} slots" if m.get("slots", 1) > 1 else ""
            return {"key": (m["iden"],), "details": f"band plan {m['iden']}: {m['base_hz'] / 1e6:.5f} MHz + "
                                                    f"n × {m['spacing_hz'] / 1e3:g} kHz{tdma}"}
        if k == "patch":
            return {"key": (m["supergroup"],), "talkgroup": m["supergroup"],
                    "details": "patched talkgroups " + ", ".join(str(g) for g in m["members"])}
        if k == "patch_end":
            return {"key": (m["supergroup"],), "talkgroup": m["supergroup"], "details": "patch ended"}
        if k == "station":
            return {"key": (), "channel": m["channel"] or None, "details": f"call sign {m['callsign']}"}
        if k in ("other", "vendor"):
            what = "link control" if m.get("lc") else "TSBK"
            mfid = f" MFID 0x{m['mfid']:02X}" if "mfid" in m else ""
            return {"key": (m.get("raw", ""),), "details": f"{what} opcode 0x{m['opcode']:02X}{mfid}: {m.get('raw', '')}"}
        return None

    def _chan_text(self, s: _Site, channel: int) -> str:
        where = s.idens.lookup(channel)
        text = M.channel_text(channel)
        return f"{text} ({where[0] / 1e6:.5f} MHz)" if where else text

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
                call.status = self._maybe_follow(s, call, self._tg_info(s, tg) if group else None)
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
                call.status = self._maybe_follow(s, call, self._tg_info(s, tg) if group else None)
                call.shown = 0.0
            self._show(s, call, now)
            return
        if call is not None and not call.ended:
            self._end_call(s, call, now)              # the talkgroup moved to another channel
        if freq is None and g["channel"] not in s.no_plan_warned:
            s.no_plan_warned.add(g["channel"])
        self._calls_n += 1
        info = self._tg_info(s, tg) if group else None
        call = _Call(self._calls_n, key, tg, group, g.get("source"), g["channel"], freq, slot, now, now,
                     encrypted=bool(g.get("encrypted")), emergency=bool(g.get("emergency")),
                     patch=bool(g.get("patch")), name=(info or {}).get("name", "") if info else "")
        if "priority" in g:
            call.priority, call.options = g["priority"], M.options_text(g)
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
            self._status("voice", "Voice: calls are followed but not heard. Set the DSD-FME program in the "
                                  "Settings tab to hear them (P25 voice needs it)")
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
                               source=call.source, system=self._system(s))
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
        rec = {
            "_key": f"{self._keys}:{call.n}", "time": datetime.fromtimestamp(call.start).strftime("%H:%M:%S"),
            "site": self._site_text(s), "talkgroup": call.tg, "tg_name": call.name,
            "source": "" if not call.source else call.source,
            "frequency": "" if call.freq is None else round(call.freq / 1e6, 5), "slot": slot,
            "type": "group" if call.group else "private", "flags": " ".join(flags), "status": call.status,
            "duration": round(max(0.0, (now if not call.ended else call.last) - call.start), 1),
            "alert": self._alert_match(call)}
        if self._adv:
            rec.update({"event": "Call" if call.group else "Private call",
                        "priority": "" if call.priority is None else call.priority, "options": call.options,
                        "channel": M.channel_text(call.channel), "system": self._system_text(s),
                        "nac": "" if s.nac is None else f"{s.nac:03X}", "encryption": call.encryption})
        self.host.publish(rec)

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
    def _csv_path(self, when: float, what: str = "calls") -> Path:
        folder = str(self.host.setting("csv_folder")).strip().strip('"')
        base = Path(folder).expanduser() if folder else self._data_dir()
        return base / f"p25-{what}-{datetime.fromtimestamp(when).strftime('%Y-%m-%d')}.csv"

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
            if self._csv_failed:
                self._csv_failed = False
                self._status("csv", "")
        except (OSError, ValueError) as e:
            self._made_dirs.clear()
            if not self._csv_failed:
                self._csv_failed = True
                where = f" ({path})" if path is not None else ""
                self._problem("csv", f"CSV log: cannot write the CSV call log{where}: {e}. Check 'CSV log folder' "
                                     "in the Settings tab (a local folder you can write to); calls are still "
                                     "listed in the tab, and Export CSV saves them")

    def _write_event_csv(self, s: _Site, event: str, e: dict, freq: Optional[float], name: str, now: float) -> None:
        if not self.host.setting("csv"):
            return
        path = None
        try:
            path = self._csv_path(now, "events")
            if path.parent not in self._made_dirs:
                path.parent.mkdir(parents=True, exist_ok=True)
                self._made_dirs.add(path.parent)
            with open(path, "a", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh)
                if fh.tell() == 0:
                    w.writerow(EVENT_CSV_FIELDS)
                row = (datetime.fromtimestamp(now).isoformat(timespec="seconds"), self._site_text(s),
                       self._system_text(s), "" if s.nac is None else f"{s.nac:03X}", event, e.get("talkgroup") or "",
                       name, e.get("source") or "", e.get("target") or "",
                       "" if freq is None else f"{freq / 1e6:.5f}",
                       M.channel_text(e["channel"]) if e.get("channel") else "", e["details"])
                w.writerow([csv_safe(v) for v in row])
        except (OSError, ValueError) as err:
            self._made_dirs.clear()
            if not self._csv_failed:
                self._csv_failed = True
                where = f" ({path})" if path is not None else ""
                self._problem("csv", f"CSV log: cannot write the CSV event log{where}: {err}")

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
                elif lc and self._adv:
                    self._advanced(site, lc, now)
            elif kind == "ldu_lc":
                # The voice frames' own link control (experimental decoding): shown, never used to mute.
                lc = M.parse_lc(info["lc"])
                if lc and lc["kind"] == "voice_user" and lc["talkgroup"] == call.tg:
                    if lc["source"]:
                        call.source = lc["source"]
                    call.priority, call.options = lc["priority"], M.options_text(lc)
            elif kind in ("ess", "hdu"):
                if kind == "hdu" and info.get("talkgroup") not in (call.tg, 0):
                    continue
                votes = call.alg_votes
                key = (info["algid"], info["kid"])
                votes[key] = votes.get(key, 0) + (ESS_AGREE if kind == "hdu" else 1)
                if votes[key] >= ESS_AGREE:
                    text = ("unencrypted" if key[0] == M.ALGID_CLEAR else
                            f"{M.algorithm_text(key[0])}, key 0x{key[1]:04X}")
                    if text != call.encryption:
                        call.encryption = text
                        call.shown = 0.0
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
                self._problem("voice", f"Voice: the DSD-FME program stopped; trying again in "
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
            self._problem("voice", f"Voice: the DSD-FME program was not found: {exe}. Check 'DSD-FME program' in "
                                   "the Settings tab")
            return None
        try:
            f.decoder = VoiceDecoder(exe, args, phase, p2, lambda a, fid=f.fid: self._decoded(fid, a),
                                     self.host.message)
        except (OSError, ValueError) as e:
            self._decoder_failed = time.monotonic()
            self._problem("voice", f"Voice: cannot start DSD-FME ({exe}): {e}")
            return None
        f.decoder.key = key
        self._status("voice", "")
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
            found_now = s.receiver.syncs and "P25 control channel" not in s.status
            if found_now or now - s.status_at >= STATUS_REFRESH_S:
                self._site_status(s, now)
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
        grant = [M.tsbk_grant(0x2062, 17500, 1234567), M.tsbk_iden_up(1, 851_012_500, 12_500),
                 M.tsbk_affiliation(17500, 7654321)]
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
        if any(row.get("event") for row in rows):
            raise RuntimeError("advanced-mode rows without advanced mode")
        rows = run(x, settings={"follow": False, "csv": False, "advanced": True})
        aff = [row for row in rows if row.get("event") == "Affiliation"]
        if not aff or aff[-1].get("source") != 7654321 or aff[-1].get("talkgroup") != 17500:
            raise RuntimeError(f"advanced mode: no affiliation decoded: {rows[:4]}")
        return (f"CQPSK control channel: TG 17500 from {r['source']} at {r['frequency']} MHz {r['slot']}; "
                f"advanced mode: radio {aff[-1]['source']} joined TG 17500")
