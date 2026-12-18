"""NXDN: trunked (Type-C) and conventional NXDN, NXDN48 (Kenwood NEXEDGE 4800, 6.25 kHz) and NXDN96 (12.5 kHz).

Attach the plugin to a channel on an NXDN control channel, or on a conventional NXDN channel. The
plugin, like the P25 trunking plugin it is modelled on:

* demodulates the four-level FSK (2400 or 4800 symbols/s, found by itself or set), finds the
  frames and decodes the control channel (CAC) and the traffic channels' signalling (SACCH,
  FACCH1): see frames.py and messages.py;
* lists each call (talkgroup or unit called, calling unit ID, channel and frequency, emergency
  and encryption flags) in its tab and, optionally, in a daily CSV file;
* follows trunked calls: Type-C control channels send channel numbers, so the user gives their
  frequencies (each site's channel plan, in the Channel plans tab of the plugin's settings, pasted
  from RadioReference); the program receives the call as a temporary channel on the receiver that
  covers it, or on a spare receiver set to "follow trunked voice calls";
* reads the call's details on the traffic channel (the encryption, the unit talking, the end);
* plays the voice through the user's own DSD-FME program (NXDN voice uses AMBE+2, a proprietary
  vocoder this program doesn't include), on followed calls and on conventional channels;
* mutes or ignores encrypted calls, as the user chooses. It never decrypts anything;
* in Advanced mode, shows the rest: site and service information, adjacent sites, registrations,
  disconnects, and call details (priority, channel, RAN, encryption and key ID).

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

from . import frames as F
from . import messages as M
from .demod import BAUD, FSK4Demod, fsk4_audio, slice_dibits
from .voice import OUT_RATE, VoiceDecoder

RATE = 48_000
FOLLOW_PREFIX = "follow:"
LOST_S = 10.0                       # no frames this long ("auto"): look for both NXDN rates again
VOICE_HOLD_S = 1.0                  # a followed channel quiet this long: the follow ends
CONV_END_S = 1.5                    # a conventional transmission ends after this long without frames
DECODER_RETRY_S = 20.0
MAX_DECODERS = 6
IDLE_DECODER_S = 60.0
MAX_IDLE_DECODERS = 2
DIAGNOSE_FRAMES = 60                # frames without a single decoded message: say so (once)
NO_FRAMES_S = 10.0                  # no frames this long after a channel starts: say so in its status
STATUS_REFRESH_S = 5.0              # a channel's status line is checked this often (channel plans can change)
FOLLOWING = ("following", "encrypted (muted)")
CIPHER_NAMES = M.CIPHERS
CSV_FIELDS = ("start", "end", "seconds", "site", "type", "talkgroup", "talkgroup_name", "unit", "channel",
              "frequency_mhz", "ran", "encryption", "emergency", "status")
EVENT_CSV_FIELDS = ("time", "site", "event", "talkgroup", "talkgroup_name", "unit", "target", "channel",
                    "frequency_mhz", "ran", "details")
BASE_COLUMNS = ("time", "site", "talkgroup", "tg_name", "source", "frequency", "type", "flags", "status",
                "duration")
DETAIL_COLUMNS = ("priority", "channel", "ran", "system", "encryption")
EVENT_COLUMNS = ("event", "target", "details")
EVENTS = {"site": ("show_system", "Site"), "services": ("show_system", "Services"),
          "control": ("show_system", "Control channel"), "adjacent": ("show_system", "Adjacent site"),
          "registration": ("show_registrations", "Registration"),
          "group_registration": ("show_registrations", "Group registration"),
          "disconnect": ("show_registrations", "Disconnect"), "other": ("show_other", "Not decoded")}
SYSTEM_REFRESH_S = 60.0
MAX_EVENT_KEYS = 4000
@dataclass
class _Call:
    n: int
    key: tuple                        # (group?, talkgroup or unit called) or (site channel id, "conv")
    dest: int
    group: bool
    source: Optional[int]
    channel: Optional[int]
    freq: Optional[float]
    start: float
    last: float
    emergency: bool = False
    priority: int = 0
    cipher: int = 0
    key_id: int = 0
    conventional: bool = False
    fid: str = ""
    status: str = "on air"
    name: str = ""
    ended: bool = False
    shown: float = 0.0
    ran: Optional[int] = None
    unfollowed_at: float = 0.0        # when its follow ended while the call went on

    @property
    def encrypted(self) -> bool:
        return self.cipher != 0

    def encryption_text(self) -> str:
        if not self.cipher:
            return ""
        return f"{CIPHER_NAMES.get(self.cipher, 'cipher')}, key {self.key_id}"


class _Link:
    """Symbols and frames of one channel: both NXDN rates until frames are found at one ("auto")."""

    def __init__(self, mode: str, on_frame):
        self.mode, self.on_frame = mode, on_frame
        self.now = 0.0
        self.last_frame = 0.0
        self.sacch: dict[int, list[int]] = {}       # superframe parts by their position
        self.reset()

    def reset(self) -> None:
        bauds = [BAUD[self.mode]] if self.mode in BAUD else [2400, 4800]
        self.rx = {b: (FSK4Demod(RATE, b), F.FrameReceiver(lambda k, i, b=b: self._frame(b, k, i)))
                   for b in bauds}
        self.baud: Optional[int] = bauds[0] if len(bauds) == 1 else None
        self.soft = np.zeros(0, np.float32)

    def push(self, x: np.ndarray, now: float) -> None:
        self.now = now
        for b, (dm, rx) in list(self.rx.items()):
            soft = dm.push(x)
            if b == self.baud:
                self.soft = soft
            rx.push(soft)
        if self.mode == "auto" and self.baud is not None and now - self.last_frame > LOST_S:
            self.reset()

    def _frame(self, baud: int, kind: str, info: dict) -> None:
        if self.baud is None:
            self.baud = baud                          # (a confirmed frame: the flywheel saw two)
            self.rx = {baud: self.rx[baud]}
        if baud != self.baud:
            return
        if kind == "lich":
            self.last_frame = self.now
        self.on_frame(kind, info)

    def stats(self) -> dict:
        out = {"syncs": 0, "decoded": {}, "failed": {}}
        for _b, (_dm, rx) in self.rx.items():
            out["syncs"] += rx.syncs
            for k, v in rx.decoded.items():
                out["decoded"][k] = out["decoded"].get(k, 0) + v
            for k, v in rx.failed.items():
                out["failed"][k] = out["failed"].get(k, 0) + v
        return out


@dataclass
class _Site:
    """An attached channel: an NXDN control channel, or a conventional channel."""

    cid: str
    name: str
    freq: float
    link: _Link
    rf: Optional[int] = None
    ran: Optional[int] = None
    loc: Optional[dict] = None
    adjacent: dict = field(default_factory=dict)
    calls: dict = field(default_factory=dict)
    announced: str = ""
    decoder: Optional[VoiceDecoder] = None         # conventional channels: the voice
    muted: bool = False
    last_traffic: float = 0.0
    created: float = field(default_factory=time.time)
    missing: set = field(default_factory=set)     # channel numbers granted that the channel plan doesn't have
    cc_numbers: list = field(default_factory=list)  # the control channel numbers its site information gives
    undecoded: int = 0                            # frames found, nothing in them decoded (shown as a problem)
    status: str = ""                              # its line at the top of the tab, as last shown
    status_at: float = 0.0


@dataclass
class _Follow:
    fid: str
    freq: float
    site_cid: str
    link: _Link
    calls: set = field(default_factory=set)
    decoder: Optional[VoiceDecoder] = None
    last_block: float = 0.0
    muted: bool = False
    channel_id: str = ""
    created: float = field(default_factory=time.time)
    voice_seen: bool = False


def _close_later(dec: VoiceDecoder) -> None:
    threading.Thread(target=dec.close, name="nxdn-voice-close", daemon=True).start()


class NXDNPlugin(Plugin):
    id = "nxdn"
    name = "NXDN"
    description = ("Decodes NXDN: Type-C trunking control channels and conventional channels, NXDN48 (Kenwood "
                   "NEXEDGE 4800, 6.25 kHz) and NXDN96 (12.5 kHz). Lists calls with talkgroup, unit ID, channel, "
                   "emergency and encryption, writes a CSV call log, and follows trunked calls on a spare "
                   "receiver using your channel plan. Voice is played through your own DSD-FME program (NXDN "
                   "voice uses a proprietary codec this program doesn't include). Encrypted calls are muted or "
                   "ignored, never decrypted.")
    version = "1.0"
    author = "SDR Scanner"
    api_version = 5
    trunking = ("talkgroups", "channel_plans", "following")
    input = INPUT_IQ
    iq_rate = 48_000.0
    modes = ("FM",)
    replaces_audio = True
    permissions = ("process", "listen", "files")
    columns = (("time", "Time"), ("site", "Site"), ("event", "Event"), ("talkgroup", "Talkgroup / to"),
               ("tg_name", "Name"), ("source", "Unit ID"), ("target", "Target"), ("frequency", "MHz"),
               ("type", "Call"), ("flags", "Flags"), ("priority", "Priority"), ("channel", "Channel"),
               ("ran", "RAN"), ("system", "System"), ("encryption", "Encryption"), ("details", "Details"),
               ("status", "Status"), ("duration", "Seconds"))
    settings = (
        Setting("nxdn_type", "NXDN type", "choice", "auto",
                "Automatic finds the symbol rate by itself. NXDN48 is Kenwood's NEXEDGE 4800 (6.25 kHz "
                "channels); NXDN96 uses 12.5 kHz channels.",
                choices=(("auto", "Automatic"), ("nxdn48", "NXDN48 / NEXEDGE 4800 (6.25 kHz)"),
                         ("nxdn96", "NXDN96 (12.5 kHz)"))),
        Setting("follow", "Follow voice calls", "bool", True,
                "Receive each trunked call on its traffic channel (on a receiver that covers it, or on an extra "
                "receiver set to follow trunked voice calls). Needs the site's channel plan: paste it from "
                "RadioReference in the Channel plans tab. Talkgroups locked out in the Talkgroups tab are not "
                "followed."),
        Setting("decoder", "DSD-FME program", "text", "",
                "Full path of your dsd-fme executable (e.g. C:\\dsd-fme\\dsd-fme.exe). It decodes the voice; "
                "without it calls are logged and followed but not heard. Only enter programs you trust."),
        Setting("decoder_args", "Extra DSD-FME options", "text", "",
                "Added to the command line. Leave empty normally."),
        Setting("conventional_voice", "Voice on conventional channels", "bool", True,
                "On a conventional NXDN channel, play the voice through DSD-FME instead of the digital noise"),
        Setting("encrypted", "Encrypted calls", "choice", "mute",
                "Encrypted calls can't be heard. Mute: follow and log them, play nothing. Ignore: stop following "
                "them once the traffic channel shows the encryption (keeps receivers free).",
                choices=(("mute", "Mute (follow and log, no audio)"), ("ignore", "Ignore (log only)"))),
        Setting("private", "Follow individual (unit-to-unit) calls", "bool", False),
        Setting("call_timeout", "End a call after no updates for (s)", "float", 5.0, minimum=1.0, maximum=60.0),
        Setting("csv", "Write a CSV call log", "bool", True,
                "One file a day, nxdn-calls-YYYY-MM-DD.csv, a row per call when it ends"),
        Setting("csv_folder", "CSV log folder", "text", "", "Empty: the nxdn folder in the recordings folder"),
        Setting("alert_tgs", "Alert on talkgroups / unit IDs", "text", "",
                "Comma-separated numbers or ranges, e.g. 100, 200-299"),
        Setting("alert_emergency", "Alert on emergency calls", "bool", True),
        Setting("advanced", "Advanced mode", "bool", False,
                "Gather the rest of what the system sends in the clear, with extra columns and a row for each "
                "kind ticked below (written to a daily nxdn-events CSV file too, with the CSV call log on)"),
        Setting("show_details", "Advanced: call details", "bool", True,
                "Priority, channel number, RAN, system and the encryption type and key ID"),
        Setting("show_registrations", "Advanced: registrations and disconnects", "bool", True),
        Setting("show_system", "Advanced: system information", "bool", True,
                "Site and service information, control channels and adjacent sites (when they change)"),
        Setting("show_other", "Advanced: messages not decoded", "bool", False, "Other messages as hex"),
        word_wrap_setting(False),
    )

    def __init__(self, host):
        super().__init__(host)
        self._sites: dict[str, _Site] = {}
        self._follows: dict[str, _Follow] = {}
        self._calls_n = 0
        self._keys = uuid.uuid4().hex[:8]
        self._lock = threading.Lock()
        self._ranges: list = []
        self._adv = False
        self._events: dict[tuple, dict] = {}
        self._events_n = 0
        self._idle: list[tuple[tuple, float, VoiceDecoder]] = []
        self._decoder_failed = 0.0
        self._said: set[str] = set()
        self._alerted: set[int] = set()
        self._csv_failed = False
        self._made_dirs: set[Path] = set()
        self._default_dir: Optional[Path] = None
        self.settings_changed()

    @classmethod
    def visible_columns(cls, setting) -> tuple:
        if not setting("advanced"):
            return BASE_COLUMNS
        shown = set(BASE_COLUMNS) | set(EVENT_COLUMNS) | (set(DETAIL_COLUMNS) if setting("show_details") else set())
        return tuple(k for k, _ in cls.columns if k in shown)

    # ------------------------------------------------------------ settings
    def settings_changed(self) -> None:
        self._status("voice", "")                     # worked out again with the new settings
        self._ranges = parse_ranges(self.host.setting("alert_tgs"))
        self._adv = bool(self.host.setting("advanced"))
        mode = str(self.host.setting("nxdn_type"))
        for s in self._sites.values():
            if s.link.mode != mode:
                s.link.mode = mode
                s.link.reset()
        for f in list(self._follows.values()):
            if f.decoder is not None:
                _close_later(f.decoder)
                f.decoder = None
        for s in self._sites.values():
            if s.decoder is not None:
                _close_later(s.decoder)
                s.decoder = None
        idle, self._idle = self._idle, []
        for _k, _t, dec in idle:
            _close_later(dec)

    def wants_audio_for(self, channel_id: str) -> bool:
        if channel_id.startswith(FOLLOW_PREFIX):
            return channel_id[len(FOLLOW_PREFIX):] in self._follows
        s = self._sites.get(channel_id)
        return bool(s is not None and s.rf not in (None, F.RCCH) and self._conventional_voice()
                    and time.time() - s.last_traffic < CONV_END_S)

    def _conventional_voice(self) -> bool:
        return bool(self.host.setting("conventional_voice"))

    def _say_once(self, key: str, text: str) -> None:
        if key not in self._said:
            self._said.add(key)
            self.host.message(text)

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
            self._say_once(f"status:{key}:{text}", text)       # programs before 0.9.6: in Messages

    def _problem(self, key: str, text: str) -> None:
        """Something the user must fix: on the tab until it's fixed, and in Messages to keep."""
        self._status(key, text)
        self.host.message(text)

    def _site_status(self, s: _Site, now: float) -> None:
        """A channel's line: what it is, its system, site and RAN, the channel plan it uses, what is missing."""
        s.status_at = now
        if s.rf is None:
            text = ("looking for NXDN frames…" if now - s.created < NO_FRAMES_S else
                    "no NXDN frames found yet: check the frequency, the signal and the NXDN type (Settings tab)")
        else:
            what = {2400: "NXDN48", 4800: "NXDN96"}.get(s.link.baud or 0, "NXDN")
            parts = [f"{what} {F.RF_NAMES.get(s.rf, 'channel')}"]
            if s.loc:
                parts.append(M.location_text(s.loc))
            if s.ran is not None:
                parts.append(f"RAN {s.ran}")
            text = ", ".join(parts)
            if s.rf == F.RCCH:
                site = self._plan_site(s)
                plan = (site or {}).get("channels") or {}
                own = s.cc_numbers[0] if s.cc_numbers else None
                if own is not None:
                    text += f". This control channel is channel {own}"
                if plan:
                    sysinfo = self._lookup("system", {"frequency": s.freq})
                    label = site.get("name") or f"site {site.get('site')}"
                    text += f". Channel plan: {label} ({len(plan)} channels" + \
                        (f", system {sysinfo['name']})" if sysinfo and sysinfo.get("name") else ")")
                    mine = sorted(n for n, f in plan.items() if abs(f - s.freq) < 500)
                    if own is not None and mine and own not in mine:
                        text += (f", but it has {s.freq / 1e6:.4f} MHz as channel {mine[0]}: the plan's numbers "
                                 f"probably aren't the system's, so calls would be followed to the wrong frequencies "
                                 "(edit the numbers in the Channel plans tab)")
                else:
                    text += (". No channel plan for this control channel: paste the site's frequencies from "
                             "RadioReference in the Channel plans tab of the settings to follow its calls")
                if s.link.last_frame and now - s.link.last_frame > NO_FRAMES_S:
                    text += f". No frames for {now - s.link.last_frame:.0f} s"
                s.missing = {c for c in s.missing if c not in plan}
                if s.missing:
                    nums = sorted(s.missing)
                    text += (f". Not in the channel plan: channel{'s' if len(nums) > 1 else ''} "
                             + ", ".join(str(n) for n in nums[:8]) + (" and more" if len(nums) > 8 else "")
                             + " (calls there aren't followed)")
        if s.undecoded:
            text += (f". {s.undecoded} NXDN frames received but none of their contents decoded: please record the "
                     "channel (Radio > Record IQ) for a minute and report it (Help > Report a bug)")
        line = f"{s.name} ({s.freq / 1e6:.4f} MHz): {text}"
        if line != s.status:
            s.status = line
            self._status(s.cid, line)

    # ------------------------------------------------------------ blocks
    def process(self, block: ChannelBlock) -> None:
        cid, now = block.channel_id, time.time()
        if cid.startswith(FOLLOW_PREFIX):
            f = self._follows.get(cid[len(FOLLOW_PREFIX):])
            if f is not None:
                self._follow_block(f, block, now)
        else:
            self._site_block(cid, block, now)
        self._housekeeping(now)

    def _site_block(self, cid: str, block: ChannelBlock, now: float) -> None:
        s = self._sites.get(cid)
        if s is None:
            link = _Link(str(self.host.setting("nxdn_type")), lambda k, i, cid=cid: self._site_frame(cid, k, i))
            s = self._sites[cid] = _Site(cid, block.channel_name, block.frequency, link)
            self._site_status(s, now)
        s.name, s.freq = block.channel_name, block.frequency
        s.link.push(np.asarray(block.samples), now)
        if s.rf not in (None, F.RCCH) and now - s.last_traffic < CONV_END_S and len(s.link.soft):
            self._conventional_audio(s)

    def channel_removed(self, channel_id: str) -> None:
        if channel_id.startswith(FOLLOW_PREFIX):
            f = self._follows.get(channel_id[len(FOLLOW_PREFIX):])
            if f is not None:
                site = self._sites.get(f.site_cid)
                for key in list(f.calls):          # calls still granted are followed again (see _grant)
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
            if s.decoder is not None:
                _close_later(s.decoder)

    def stop(self) -> None:
        for cid in list(self._sites):
            self.channel_removed(cid)
        for f in list(self._follows.values()):
            self._drop_follow(f, ended=False)
        idle, self._idle = self._idle, []
        for _k, _t, dec in idle:
            _close_later(dec)

    # ------------------------------------------------------------ frames of an attached channel
    def _site_frame(self, cid: str, kind: str, info: dict) -> None:
        s = self._sites.get(cid)
        if s is None:
            return
        now = time.time()
        if kind == "lich":
            if s.rf != info["rf"]:
                s.rf = info["rf"]
                self._site_status(s, now)
            if s.rf != F.RCCH:
                s.last_traffic = now
            return
        msg = self._message_of(kind, info, s.link)
        if kind in ("cac", "sacch"):
            ran = F.value_of(info["bits"][2:8])
            if ran != s.ran:
                s.ran = ran
                self._announce(s)
        if s.rf == F.RCCH or kind == "cac":
            if msg is not None:
                self._control_message(s, msg, now)
            return
        # A conventional (or traffic) channel attached directly.
        call = self._conventional_call(s, now)
        if msg is not None:
            self._traffic_message(s, call, msg, now)
        if kind == "voice":
            call.last = now
            self._show(s, call, now)

    def _message_of(self, kind: str, info: dict, link: _Link) -> Optional[dict]:
        bits = info.get("bits")
        if kind == "cac":
            return M.parse(F.bytes_of(bits[8:152]))
        if kind == "facch1":
            return M.parse(F.bytes_of(bits))
        if kind == "sacch":
            sr = F.value_of(bits[0:2])
            link.sacch[sr] = bits[8:26]
            if sr == 0 and all(k in link.sacch for k in (3, 2, 1)):
                data = link.sacch[3] + link.sacch[2] + link.sacch[1] + link.sacch[0]
                link.sacch.clear()
                return M.parse(F.bytes_of(data))
        return None

    def _announce(self, s: _Site) -> None:
        parts = []
        if s.loc:
            parts.append(M.location_text(s.loc))
        if s.ran is not None:
            parts.append(f"RAN {s.ran}")
        text = ", ".join(parts)
        if text and text != s.announced:
            s.announced = text
            self._site_status(s, time.time())

    def _site_text(self, s: _Site) -> str:
        if s.loc:
            return f"{s.loc['system']}-{s.loc['site']}"
        return s.name

    def _system(self, s: _Site) -> Optional[str]:
        """The id of the user's system configuration this control channel belongs to (found by its frequency)."""
        info = self._lookup("system", {"frequency": s.freq})
        return info.get("id") if info else None

    def _tg_info(self, s: _Site, tg: int) -> Optional[dict]:
        return self._lookup("talkgroup", {"tg": tg, "system": self._system(s)})

    def _plan_site(self, s: _Site) -> Optional[dict]:
        """The site whose control channel this is (its frequency), or else the one with this site number, in the
        system configuration's channel plans."""
        system = self._system(s)
        info = self._lookup("site", {"system": system, "frequency": s.freq})
        if (info is None or not info.get("channels")) and s.loc:
            info = self._lookup("site", {"system": system, "site": s.loc["site"]})
        return info

    def _plan(self, s: _Site) -> dict[int, float]:
        """{channel number: Hz}: the channel plan of the site (see _plan_site)."""
        chans = (self._plan_site(s) or {}).get("channels") or {}
        out = {}
        for n, f in chans.items():
            try:
                out[int(n)] = float(f)
            except (TypeError, ValueError):
                continue
        return out

    def _lookup(self, kind: str, key) -> Optional[dict]:
        fn = getattr(self.host, "lookup", None)
        if fn is None:
            return None
        try:
            r = fn(kind, key)
        except Exception:
            return None
        return r if isinstance(r, dict) else None

    # ------------------------------------------------------------ control channel
    def _control_message(self, s: _Site, m: dict, now: float) -> None:
        k = m["kind"]
        if self._adv:
            self._advanced(s, m, now)
        if k == "grant":
            self._grant(s, m, now)
        elif k in ("site", "services", "control") and "location" in m:
            if s.loc is None or s.loc["location"] != m["location"]:
                s.loc = {x: m[x] for x in ("location", "category", "system", "site")}
                self._announce(s)
            if m.get("channels") and m["channels"] != s.cc_numbers:
                s.cc_numbers = list(m["channels"])
                self._site_status(s, now)
        elif k == "adjacent":
            for a in m["sites"]:
                s.adjacent[a["location"]] = a["channel"]
        elif k == "disconnect":
            call = s.calls.get((m["group"], m["destination"]))
            if call is not None:
                self._end_call(s, call, now)

    def _grant(self, s: _Site, g: dict, now: float) -> None:
        group = g["group"]
        key = (group, g["destination"])
        freq = self._plan(s).get(g["channel"])
        call = s.calls.get(key)
        if call is not None and not call.ended and call.channel == g["channel"]:
            call.last = now
            if g["source"]:
                call.source = g["source"]
            call.emergency = call.emergency or g["emergency"]
            if not call.fid and call.unfollowed_at and call.status in FOLLOWING and now - call.unfollowed_at >= 2.0:
                call.unfollowed_at = 0.0                   # its follow ended but the call goes on
                call.status = self._maybe_follow(s, call, self._tg_info(s, call.dest) if group else None)
                call.shown = 0.0
            self._show(s, call, now)
            return
        if call is not None and not call.ended:
            self._end_call(s, call, now)
        self._calls_n += 1
        info = self._tg_info(s, g["destination"]) if group else None
        call = _Call(self._calls_n, key, g["destination"], group, g["source"] or None, g["channel"], freq, now,
                     now, emergency=g["emergency"], priority=g["priority"], name=(info or {}).get("name", ""),
                     ran=s.ran)
        s.calls[key] = call
        call.status = self._maybe_follow(s, call, info)
        self._show(s, call, now, force=True)
        self._alert(call)

    def _maybe_follow(self, s: _Site, call: _Call, info: Optional[dict]) -> str:
        if not self.host.setting("follow"):
            return "on air"
        if call.freq is None:
            if call.channel is not None and call.channel not in s.missing:
                s.missing.add(call.channel)
                self._site_status(s, time.time())
            return f"channel {call.channel} (not in the channel plan)"
        if not call.group and not self.host.setting("private"):
            return "on air (individual call, not followed)"
        if info and info.get("lockout"):
            return "locked out"
        if not str(self.host.setting("decoder")).strip():
            self._status("voice", "Voice: calls are followed but not heard. Set the DSD-FME program in the "
                                  "Settings tab to hear them (NXDN voice needs it)")
        label = call.name or (f"TG {call.dest}" if call.group else f"Unit {call.dest}")
        if call.source:
            label += f" ← {call.source}"
        bw = 6_250.0 if s.link.baud == 2400 else 12_500.0
        fid = self.host.follow(call.freq, "FM", bw, label=label[:64], hold=VOICE_HOLD_S, decoders=[self.id],
                               talkgroup=call.dest if call.group else None, source=call.source,
                               system=self._system(s))
        if not fid:
            return "not followed (no receiver free)"
        link = _Link({2400: "nxdn48", 4800: "nxdn96"}.get(s.link.baud or 0, "auto"),
                     lambda k, i, fid=fid: self._follow_frame(fid, k, i))
        f = _Follow(fid, call.freq, s.cid, link, channel_id=FOLLOW_PREFIX + fid)
        f.calls.add(call.key)
        self._follows[fid] = f
        call.fid = fid
        return "following"

    # ------------------------------------------------------------ traffic channels
    def _follow_block(self, f: _Follow, block: ChannelBlock, now: float) -> None:
        f.last_block = now
        f.link.push(np.asarray(block.samples), now)
        if f.muted or not len(f.link.soft) or f.link.baud is None:
            return
        dec = self._decoder_for(f, f.link.baud)
        if dec is not None:
            dec.feed(fsk4_audio(slice_dibits(f.link.soft), RATE // f.link.baud))

    def _follow_frame(self, fid: str, kind: str, info: dict) -> None:
        f = self._follows.get(fid)
        site = self._sites.get(f.site_cid) if f is not None else None
        if f is None or site is None:
            return
        now = time.time()
        msg = self._message_of(kind, info, f.link)
        for key in list(f.calls):
            call = site.calls.get(key)
            if call is None:
                continue
            if kind == "voice":
                f.voice_seen = True
                call.last = now
            if msg is not None:
                self._traffic_message(site, call, msg, now, follow=f)

    def _traffic_message(self, s: _Site, call: _Call, m: dict, now: float, follow: Optional[_Follow] = None) -> None:
        k = m["kind"]
        if k == "vcall":
            if call.conventional and (call.dest, call.group) != (m["destination"], m["group"]) and call.source:
                self._end_call(s, call, now)                   # another call on the same channel
                call = self._conventional_call(s, now)
            call.last = now
            if m["source"]:
                call.source = m["source"]
            if call.conventional:
                call.dest, call.group = m["destination"], m["group"]
                if not call.name and call.group:
                    call.name = (self._tg_info(s, call.dest) or {}).get("name", "")
            call.emergency = call.emergency or m["emergency"]
            call.priority = m["priority"]
            if (m["cipher"], m["key"]) != (call.cipher, call.key_id):
                call.cipher, call.key_id = m["cipher"], m["key"]
                self._encryption_changed(s, call, follow)
            call.shown = 0.0
            self._show(s, call, now)
            if call.conventional and call.n not in self._alerted:
                self._alert(call)
        elif k in ("release", "disconnect"):
            self._end_call(s, call, now)
        elif self._adv:
            self._advanced(s, m, now)

    def _encryption_changed(self, s: _Site, call: _Call, follow: Optional[_Follow]) -> None:
        mute = call.encrypted
        if call.conventional:
            s.muted = mute
            call.status = "encrypted (muted)" if mute else "on air"
            return
        if follow is None:
            return
        if mute and self.host.setting("encrypted") == "ignore":
            call.status = "encrypted (ignored)"
            follow.calls.discard(call.key)
            call.fid = ""
            if not follow.calls:
                self.host.end_follow(follow.fid)
                self._drop_follow(follow, ended=True)
            return
        with self._lock:
            follow.muted = mute
        if call.status in FOLLOWING:
            call.status = "encrypted (muted)" if mute else "following"

    def _conventional_call(self, s: _Site, now: float) -> _Call:
        key = (s.cid, "conv")
        call = s.calls.get(key)
        if call is None or call.ended:
            self._calls_n += 1
            call = _Call(self._calls_n, key, 0, True, None, None, s.freq, now, now, conventional=True, ran=s.ran)
            s.calls[key] = call
            s.muted = False
        return call

    def _conventional_audio(self, s: _Site) -> None:
        if not self._conventional_voice() or s.muted or s.link.baud is None:
            return
        dec = s.decoder
        key = self._decoder_key(s.link.baud)
        if dec is not None and (not dec.alive or dec.key != key):
            _close_later(dec)
            s.decoder = dec = None
        if dec is None:
            dec = s.decoder = self._new_decoder(key, lambda a, cid=s.cid: self._play(cid, a))
        if dec is not None:
            dec.feed(fsk4_audio(slice_dibits(s.link.soft), RATE // s.link.baud))

    # ------------------------------------------------------------ calls
    def _end_call(self, s: _Site, call: _Call, now: float) -> None:
        if call.ended:
            return
        call.ended = True
        if call.status in ("following", "on air"):
            call.status = "ended"
        elif call.status == "encrypted (muted)":
            call.status = "ended (encrypted, muted)"
        if call.conventional and not call.source and not call.dest:
            s.calls.pop(call.key, None)                 # nothing was learnt about it: not listed
            return
        self._show(s, call, now, force=True)
        self._write_csv(s, call)
        if s.calls.get(call.key) is call:
            del s.calls[call.key]
        f = self._follows.get(call.fid)
        if f is not None:
            f.calls.discard(call.key)
            if not f.calls:
                self.host.end_follow(f.fid)
                self._drop_follow(f, ended=True)

    def _show(self, s: _Site, call: _Call, now: float, force: bool = False) -> None:
        if not force and now - call.shown < 1.0:
            return
        if call.conventional and not call.source and not call.dest:
            return                                       # wait for the call's details
        call.shown = now
        flags = []
        if call.encrypted:
            flags.append("ENCRYPTED")
        if call.emergency:
            flags.append("EMERGENCY")
        rec = {"_key": f"{self._keys}:{call.n}", "time": datetime.fromtimestamp(call.start).strftime("%H:%M:%S"),
               "site": self._site_text(s), "talkgroup": call.dest, "tg_name": call.name,
               "source": call.source or "", "frequency": "" if call.freq is None else round(call.freq / 1e6, 5),
               "type": ("group" if call.group else "individual") + (" (conventional)" if call.conventional else ""),
               "flags": " ".join(flags), "status": call.status,
               "duration": round(max(0.0, (now if not call.ended else call.last) - call.start), 1),
               "alert": self._alert_match(call)}
        if self._adv:
            rec.update({"event": "Call", "priority": call.priority,
                        "channel": "" if call.channel is None else call.channel,
                        "ran": "" if call.ran is None else call.ran,
                        "system": "" if not s.loc else s.loc["system"], "encryption": call.encryption_text()})
        self.host.publish(rec)

    def _alert_match(self, call: _Call) -> bool:
        if call.emergency and self.host.setting("alert_emergency"):
            return True
        return any(in_ranges(v, self._ranges) for v in (call.dest, call.source) if v)

    def _alert(self, call: _Call) -> None:
        if not self._alert_match(call):
            return
        self._alerted.add(call.n)
        if len(self._alerted) > 1000:
            self._alerted.clear()
        what = "EMERGENCY call" if call.emergency else "Call"
        to = f"talkgroup {call.dest}" if call.group else f"unit {call.dest}"
        name = f" ({call.name})" if call.name else ""
        self.host.alert(f"NXDN {what} to {to}{name}" + (f" from {call.source}" if call.source else ""))

    def _expire_calls(self, s: _Site, now: float) -> None:
        timeout = float(self.host.setting("call_timeout"))
        for call in list(s.calls.values()):
            limit = CONV_END_S if call.conventional else timeout
            if not call.ended and now - call.last > limit:
                self._end_call(s, call, now)
            elif not call.ended and now - call.shown >= 2.0:
                self._show(s, call, now)

    # ------------------------------------------------------------ advanced mode
    def _advanced(self, s: _Site, m: dict, now: float) -> None:
        spec = EVENTS.get(m["kind"])
        if spec is None or not self.host.setting(spec[0]):
            return
        for f in self._event_fields(s, m):
            system = spec[0] == "show_system"
            key = (s.cid, m["kind"]) + f.pop("key")
            e = self._events.get(key)
            if e is not None:
                e["count"] += 1
                changed = e["details"] != f["details"]
                e.update(f)
                if not changed and now - e["shown"] < (SYSTEM_REFRESH_S if system else 1.0):
                    continue
            else:
                if len(self._events) >= MAX_EVENT_KEYS:
                    for k in sorted(self._events, key=lambda k: self._events[k]["shown"])[:MAX_EVENT_KEYS // 2]:
                        del self._events[k]
                self._events_n += 1
                e = self._events[key] = {"n": self._events_n, "count": 1, "shown": 0.0, **f}
                changed = True
            e["shown"] = now
            tg = e.get("talkgroup")
            name = (self._tg_info(s, tg) or {}).get("name", "") if tg else ""
            freq = self._plan(s).get(e["channel"]) if e.get("channel") else None
            details = e["details"] + (f" (×{e['count']})" if e["count"] > 1 and not system else "")
            ids = [v for v in (tg, e.get("source"), e.get("target")) if v]
            self.host.publish({
                "_key": f"{self._keys}:e{e['n']}", "time": datetime.fromtimestamp(now).strftime("%H:%M:%S"),
                "site": self._site_text(s), "event": spec[1], "talkgroup": tg or "", "tg_name": name,
                "source": e.get("source") or "", "target": e.get("target") or "",
                "frequency": "" if freq is None else round(freq / 1e6, 5), "channel": e.get("channel") or "",
                "ran": "" if s.ran is None else s.ran, "system": "" if not s.loc else s.loc["system"],
                "details": details, "alert": any(in_ranges(v, self._ranges) for v in ids)})
            if changed:
                self._write_event_csv(s, spec[1], e, freq, name, now)

    def _event_fields(self, s: _Site, m: dict) -> list[dict]:
        k = m["kind"]
        if k in ("site", "services", "control"):
            text = M.location_text(m) + f" (location ID {m['location']:06X})"
            if m.get("channels"):
                text += ", control channels " + ", ".join(str(c) for c in m["channels"])
            if "service" in m:
                text += f", services 0x{m['service']:04X}"
            return [{"key": (), "details": text}]
        if k == "adjacent":
            return [{"key": (a["location"],), "channel": a["channel"] or None,
                     "details": f"{M.location_text(a)}: channel {a['channel']}"} for a in m["sites"]]
        if k == "group_registration":
            return [{"key": (m["source"], m["group"]), "source": m["source"], "talkgroup": m["group"],
                     "details": f"joined talkgroup {m['group']}" + (f" (result {m['result']})" if m["result"] else "")}]
        if k == "registration":
            return [{"key": (m["source"],), "source": m["source"], "talkgroup": m.get("group") or None,
                     "details": f"registered at {M.location_text(m)}"
                                + (f" (result {m['result']})" if m["result"] else "")}]
        if k == "disconnect":
            return [{"key": (m["source"], m["destination"]), "source": m["source"],
                     "target": None if m["group"] else m["destination"],
                     "talkgroup": m["destination"] if m["group"] else None, "details": "call disconnected"}]
        if k == "other":
            return [{"key": (m["raw"],), "details": f"message type 0x{m['type']:02X}: {m['raw']}"}]
        return []

    # ------------------------------------------------------------ CSV
    def _csv_path(self, when: float, what: str = "calls") -> Path:
        folder = str(self.host.setting("csv_folder")).strip().strip('"')
        if self._default_dir is None and not folder:
            self._default_dir = Path(self.host.data_dir())
        base = Path(folder).expanduser() if folder else self._default_dir
        return base / f"nxdn-{what}-{datetime.fromtimestamp(when).strftime('%Y-%m-%d')}.csv"

    def _append_csv(self, path: Path, header: tuple, row: tuple, what: str) -> None:
        try:
            if path.parent not in self._made_dirs:
                path.parent.mkdir(parents=True, exist_ok=True)
                self._made_dirs.add(path.parent)
            with open(path, "a", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh)
                if fh.tell() == 0:
                    w.writerow(header)
                w.writerow([csv_safe(v) for v in row])
            if self._csv_failed:
                self._csv_failed = False
                self._status("csv", "")
        except (OSError, ValueError) as e:
            self._made_dirs.clear()
            if not self._csv_failed:
                self._csv_failed = True
                self._problem("csv", f"CSV log: cannot write the CSV {what} ({path}): {e}. Check 'CSV log folder' "
                                     "in the Settings tab")

    def _write_csv(self, s: _Site, call: _Call) -> None:
        if not self.host.setting("csv"):
            return
        row = (datetime.fromtimestamp(call.start).isoformat(timespec="seconds"),
               datetime.fromtimestamp(call.last).isoformat(timespec="seconds"),
               round(max(0.0, call.last - call.start), 1), self._site_text(s),
               ("group" if call.group else "individual") + (" conventional" if call.conventional else ""),
               call.dest, call.name, call.source or "", "" if call.channel is None else call.channel,
               "" if call.freq is None else f"{call.freq / 1e6:.5f}", "" if call.ran is None else call.ran,
               call.encryption_text(), "yes" if call.emergency else "no", call.status)
        self._append_csv(self._csv_path(call.start), CSV_FIELDS, row, "call log")

    def _write_event_csv(self, s: _Site, event: str, e: dict, freq: Optional[float], name: str, now: float) -> None:
        if not self.host.setting("csv"):
            return
        row = (datetime.fromtimestamp(now).isoformat(timespec="seconds"), self._site_text(s), event,
               e.get("talkgroup") or "", name, e.get("source") or "", e.get("target") or "",
               e.get("channel") or "", "" if freq is None else f"{freq / 1e6:.5f}",
               "" if s.ran is None else s.ran, e["details"])
        self._append_csv(self._csv_path(now, "events"), EVENT_CSV_FIELDS, row, "event log")

    # ------------------------------------------------------------ voice decoders
    def _decoder_key(self, baud: int) -> Optional[tuple]:
        exe = str(self.host.setting("decoder")).strip().strip('"')
        if not exe:
            return None
        return exe, str(self.host.setting("decoder_args")), baud

    def _new_decoder(self, key: Optional[tuple], on_audio) -> Optional[VoiceDecoder]:
        if key is None or time.monotonic() - self._decoder_failed < DECODER_RETRY_S:
            return None
        for i, (k, _t, idle) in enumerate(self._idle):
            if k == key and idle.alive:
                del self._idle[i]
                idle.on_audio = on_audio
                return idle
        running = sum(1 for x in self._follows.values() if x.decoder is not None) + \
            sum(1 for x in self._sites.values() if x.decoder is not None)
        if running >= MAX_DECODERS:
            return None
        exe, args, baud = key
        if not os.path.isfile(exe):
            self._decoder_failed = time.monotonic()
            self._problem("voice", f"Voice: the DSD-FME program was not found: {exe}. Check 'DSD-FME program' in "
                                   "the Settings tab")
            return None
        try:
            dec = VoiceDecoder(exe, args, baud, on_audio, self.host.message)
        except (OSError, ValueError) as e:
            self._decoder_failed = time.monotonic()
            self._problem("voice", f"Voice: cannot start DSD-FME ({exe}): {e}")
            return None
        dec.key = key
        self._status("voice", "")
        return dec

    def _decoder_for(self, f: _Follow, baud: int) -> Optional[VoiceDecoder]:
        dec, key = f.decoder, self._decoder_key(baud)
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
        f.decoder = self._new_decoder(key, lambda a, fid=f.fid: self._decoded(fid, a))
        return f.decoder

    def _decoded(self, fid: str, a: np.ndarray) -> None:
        f = self._follows.get(fid)
        if f is None:
            return
        with self._lock:
            if f.muted:
                return
        self.host.play(f.channel_id, np.clip(np.asarray(a, np.float32).reshape(-1), -1.0, 1.0), OUT_RATE)

    def _play(self, cid: str, a: np.ndarray) -> None:
        s = self._sites.get(cid)
        if s is None or s.muted:
            return
        self.host.play(cid, np.clip(np.asarray(a, np.float32).reshape(-1), -1.0, 1.0), OUT_RATE)

    def _drop_follow(self, f: _Follow, ended: bool) -> None:
        self._follows.pop(f.fid, None)
        dec, f.decoder = f.decoder, None
        if dec is not None:
            dec.on_audio = lambda a: None
            if ended and dec.alive and getattr(dec, "key", None) is not None and len(self._idle) < MAX_IDLE_DECODERS:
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
            st = s.link.stats()
            first = False
            if st["syncs"] >= DIAGNOSE_FRAMES and not sum(st["decoded"].values()):
                first = not s.undecoded
                if first:
                    self._say_once(f"undecoded:{s.cid}", (
                        f"{s.name}: {st['syncs']} NXDN frames received, but none of their contents decoded. This "
                        "decoder hasn't been checked against every system yet: please record the channel (Radio > "
                        "Record IQ) for a minute and report it (Help > Report a bug)"))
                s.undecoded = st["syncs"]
            elif s.undecoded and sum(st["decoded"].values()):
                s.undecoded = 0
            if first or now - s.status_at >= STATUS_REFRESH_S:
                self._site_status(s, now)
            if s.decoder is not None and now - s.last_traffic > 30.0:
                _close_later(s.decoder)
                s.decoder = None
        if self._idle:
            keep = []
            for item in self._idle:
                if item[2].alive and now - item[1] < IDLE_DECODER_S:
                    keep.append(item)
                else:
                    _close_later(item[2])
            self._idle = keep
        for f in list(self._follows.values()):
            never = not f.last_block and time.time() - f.created > 5.0
            if never or (f.last_block and now - f.last_block > 30):
                self.host.end_follow(f.fid)
                site = self._sites.get(f.site_cid)
                if never and site is not None:
                    for key in f.calls:
                        call = site.calls.get(key)
                        if call is not None and call.status in FOLLOWING:
                            call.status = "not followed (no receiver free, or locked out)"
                            self._show(site, call, now, force=True)
                self._drop_follow(f, ended=True)

    # ------------------------------------------------------------ self-test
    @classmethod
    def self_test(cls, run) -> str:
        from .demod import modulate
        loc = (0 << 22) | (123 << 12) | 45                    # global: system 123, site 45
        site = M.build_site(loc, (7,))
        grant = M.build_grant(2001, 1000, 5)
        dib: list[int] = []
        for i in range(10):
            msg = site if i % 2 == 0 else grant
            info = F.bits_of(3, 2) + F.bits_of(9, 6) + F.bits_of(int.from_bytes(msg.ljust(18, b"\0"), "big"), 144)
            dib += F.cac_frame(info)
        x = modulate(np.array(dib), baud=2400, snr_db=25.0, offset_hz=150.0, timing=0.3)
        # The user's channel plan: site 45's control channel at 451 MHz, its channel 5 at 451.5 MHz.
        plans = {"site_lists": [{"id": "plans", "name": "Self-test", "plugin": "nxdn", "sites": [
                     {"site": 45, "name": "Self-test", "control": [451e6], "freqs": [451e6, 451.5e6],
                      "plan": [[1, 451e6], [5, 451.5e6]]}]}],
                 "systems": [{"id": "test", "name": "Self-test", "plugin": "nxdn", "sites": "plans"}]}
        rows = run(x, settings={"follow": False, "csv": False}, frequency=451e6, trunk_systems=plans)
        hit = [r for r in rows if r.get("talkgroup") == 1000]
        if not hit:
            raise RuntimeError(f"no call decoded: {rows[:3]}")
        r = hit[-1]
        if r.get("source") != 2001 or r.get("frequency") != 451.5 or r.get("site") != "123-45":
            raise RuntimeError(f"wrong call: {r}")
        return f"NXDN48 control channel: TG 1000 from unit {r['source']} at {r['frequency']} MHz (site {r['site']})"
