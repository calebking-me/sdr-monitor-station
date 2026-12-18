"""Plugin API: add decoders and other features without changing the program.

A plugin is a class derived from `Plugin`. It is attached to channels (in the
channel dialog, "Decoders"), receives each attached channel's signal in blocks
of about 55 ms on its own thread, and reports what it finds through its
`host`: records for its tab, alerts, messages, or audio to play instead of the
channel's own.

    from sdrscanner.plugins import Plugin, Setting

    class Tone1750(Plugin):
        id = "tone1750"
        name = "1750 Hz tone"
        description = "Logs 1750 Hz repeater access tone bursts."
        columns = (("time", "Time"), ("channel", "Channel"), ("length", "Length (s)"))

        def process(self, block):
            ...                                   # look at block.samples
            self.host.publish({"time": "...", "channel": block.channel_name, "length": 0.4})

Put the file in the user plugin folder (Plugins -> Open plugin folder) and
restart. A plugin made of several modules is a folder (a Python package) in the
plugin folder; plugins can also be installed as Python packages that declare an
"sdrscanner.plugins" entry point. Plugins run with the same rights as the program
itself: only install plugins you trust.

Everything a plugin needs from the program is in this module (and re-exported by
sdrscanner.plugins): a plugin that imports nothing else from sdrscanner can be
packaged and distributed on its own. The built-in plugins are written that way.

API versions: 1 (SDR Scanner 0.4.0); 2 (0.5.0) adds ChannelBlock.deviation_hz,
uncertainty marks in records, the word_wrap setting, csv_safe / parse_ranges / spans
and Plugin.self_test; 3 (0.8.0) adds IQ input (INPUT_IQ, Plugin.iq_rate,
ChannelBlock.iq_center), host.position() for the map, host.follow() /
host.end_follow() for trunking (and, from 0.9.0, host.lookup() for
the user's talkgroup and site lists), Plugin.events + on_event() for receiving the
program's events (activity, decodes, alerts...), and Plugin.permissions; 4 (0.9.5)
adds the "folder" setting kind (a folder, with a Browse... button) and
Setting.button (a button beside a setting that runs the plugin's own code, e.g. to
download something, and may fill in the setting); 5 (0.9.6) adds
Plugin.visible_columns() (which columns of its table to show with the current
settings; users can also hide columns themselves, right-click the column titles),
Plugin.trunking (the program's talkgroup, site and system-configuration tabs in
the plugin's settings), host.follow(system=...), the "system" lookup and
host.status() (status lines at the top of the plugin's tab).
A plugin sets `api_version` to the version it needs; newer than this program's
API_VERSION and it isn't loaded.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional, Sequence

import numpy as np

from ..activity import csv_safe as _csv_safe

API_VERSION = 5
AUDIO_RATE = 48_000

# What a plugin is given for each block (Plugin.input):
INPUT_AUDIO = "audio"                  # demodulated audio before the squelch, float32 -1..1
INPUT_DISCRIMINATOR = "discriminator"  # FM discriminator output, 1.0 = the channel's nominal deviation
#                                        (2.5 kHz for a 12.5 kHz channel, 5 kHz for 25 kHz); no
#                                        de-emphasis or audio filtering - for data modes
INPUT_IQ = "iq"                        # complex IQ around the channel (API 3): samples are complex64 at
#                                        block.rate, centred on block.iq_center. Plugin.iq_rate sets the
#                                        rate wanted (the nearest the capture allows is given); 0 = the
#                                        whole capture, unfiltered (e.g. ADS-B needs 2 MS/s)
INPUTS = (INPUT_AUDIO, INPUT_DISCRIMINATOR, INPUT_IQ)

# Plugin.trunking (API 5): tabs the program adds to the plugin's settings.
TRUNKING_PAGES = (
    "talkgroups",       # talkgroup lists: names, priority, recording, lock-out...
    "sites",            # site lists (RadioReference sites, control channels): P25
    "channel_plans",    # sites with numbered channels, for control channels that send channel numbers: NXDN
    "following",        # how followed calls are received (shared by every trunking plugin)
)

# Bus topics a plugin may subscribe to with Plugin.events (see sdrscanner.events).
EVENT_TOPICS = ("activity", "open", "decode", "alert", "position", "message", "status")
# What a plugin may declare it does, shown to the user before it is turned on (Plugin.permissions).
PERMISSIONS = {
    "network": "connects to other computers or the internet",
    "files": "reads or writes files outside its data folder",
    "process": "starts other programs",
    "listen": "accepts network connections",
}

ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,31}$")
MAX_TEXT_SETTING = 500
SETTING_KINDS = ("text", "bool", "int", "float", "choice", "folder")

# A record field (dict: column key -> [(start, end), ...]) marking characters of that column's
# text as uncertain: the program underlines them with a wavy line, like a spelling checker.
MARKS = "_marks"

# The setting key the program reads to wrap long text in a plugin's table (see word_wrap_setting).
WORD_WRAP = "word_wrap"


@dataclass(frozen=True)
class Setting:
    """One user setting of a plugin; the settings dialog is built from these."""

    key: str
    label: str
    kind: str = "text"             # text | bool | int | float | choice | folder (API 4)
    default: Any = ""
    help: str = ""
    choices: tuple = ()            # choice: ((value, label), ...)
    minimum: float = -1e12
    maximum: float = 1e12
    # API 4: (label, function) - a button beside the setting in the settings dialog. function(parent, value)
    # runs on the GUI thread when it is pressed (parent: the dialog, for any window it opens; value: what
    # the setting holds in the dialog now) and returns a new value for the setting, or None to keep it.
    button: tuple = ()

    def clean(self, value: Any) -> Any:
        """The value converted to this setting's type; raises ValueError if it can't be."""
        if self.kind == "bool":
            if isinstance(value, bool):
                return value
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                return value != 0
            s = str(value).strip().lower()
            if s in ("1", "true", "yes", "on"):
                return True
            if s in ("0", "false", "no", "off", ""):
                return False
            raise ValueError(f"{self.label}: not a yes/no value")
        if self.kind in ("int", "float"):
            if isinstance(value, bool):
                raise ValueError(f"{self.label}: expected a number")
            v = float(value)
            if not math.isfinite(v):
                raise ValueError(f"{self.label}: expected a finite number")
            v = min(self.maximum, max(self.minimum, v))
            return int(round(v)) if self.kind == "int" else v
        if self.kind == "choice":
            values = [c[0] for c in self.choices]
            if value not in values:
                raise ValueError(f"{self.label}: {value!r} is not one of {values}")
            return value
        s = str(value if value is not None else "")
        s = "".join(ch for ch in s if ch.isprintable() or ch == " ")
        if self.kind == "folder":                # a pasted path may come with spaces or quotes around it
            s = s.strip().strip('"').strip()
        return s[:MAX_TEXT_SETTING]


@dataclass
class ChannelBlock:
    """A block of one channel's signal (48 000 samples/s, mono)."""

    channel_id: str
    channel_name: str
    frequency: float               # Hz
    mode: str                      # FM, AM, USB or LSB
    rate: int
    samples: np.ndarray            # float32; see Plugin.input for what it contains
    time: float                    # unix time of the first sample
    rssi_db: float                 # channel power at the end of the block, dBFS
    squelch_open: bool             # the channel's squelch was open at the end of the block
    start: int = 0                 # position of samples[0] in the channel's stream: when it isn't the
    #                                previous block's start + length, samples were lost in between
    #                                (the plugin fell behind, the radio retuned, or scanning moved on)
    carrier: bool = False          # a signal above the squelch level at the end of the block (unlike
    #                                squelch_open: without the hang time and the tone squelch)
    deviation_hz: float = 2_500.0  # FM channels: the frequency deviation that 1.0 stands for in
    #                                discriminator samples (2.5 kHz on 12.5 kHz channels, 5 kHz on 25 kHz)
    iq_center: float = 0.0         # INPUT_IQ: the RF frequency at 0 Hz in the IQ samples


class PluginHost:
    """What the program offers a plugin. Every method may be called from any thread."""

    def setting(self, key: str) -> Any:
        raise NotImplementedError

    def publish(self, record: dict) -> None:
        """Show a record in the plugin's tab. A record with a "_key" replaces the row with that key."""
        raise NotImplementedError

    def alert(self, text: str) -> None:
        """Desktop notification and/or sound, following the user's alert settings."""
        raise NotImplementedError

    def message(self, text: str) -> None:
        """A line in the Messages tab."""
        raise NotImplementedError

    def play(self, channel_id: str, samples: np.ndarray, rate: int) -> None:
        """Audio to play for a channel instead of its demodulated audio (Plugin.replaces_audio)."""
        raise NotImplementedError

    def data_dir(self) -> Path:
        """A folder for the plugin's files (inside the recordings folder)."""
        raise NotImplementedError

    # API 3
    def position(self, report: dict) -> None:
        """A position for the map: {"id", "lat", "lon"} and optionally "label", "kind" (aircraft,
        vessel, station, balloon...), "alt_m", "heading", "speed_kn", "info"."""
        raise NotImplementedError

    def follow(self, frequency: float, mode: str = "FM", bandwidth: float = 12_500.0, label: str = "",
               record: bool = False, audio_device: str = "", hold: float = 2.0,
               decoders: Sequence[str] = (), talkgroup: Optional[int] = None,
               source: Optional[int] = None, system: Optional[str] = None) -> str:
        """Ask the program to receive a frequency for a while, as a temporary channel (trunking:
        follow a voice grant). Returns an id for end_follow ("" if refused). The channel is heard
        like any other and ends by itself `hold` seconds after its signal goes, or when end_follow
        is called. With `talkgroup`, the user's talkgroup list decides the name, priority, recording,
        output device and whether the call is followed at all (locked-out talkgroups are not).
        `system` (API 5): the id of the call's system configuration (lookup "system"), whose talkgroup
        list is used; without it, the plugin's first enabled configuration."""
        raise NotImplementedError

    def end_follow(self, follow_id: str) -> None:
        raise NotImplementedError

    # API 5, program 0.9.6 (check with getattr: older programs don't have it)
    def status(self, key: str, text: str) -> None:
        """A status line at the top of the plugin's tab, where the user looks: what a channel turned out
        to be, the system it found, what is missing. One line per `key` (e.g. a channel id), replaced by
        the next call with the same key; "" removes it. Not logged: message() is for events to keep."""
        return None

    # API 3, program 0.9.0 (check with getattr: older programs don't have it)
    def lookup(self, kind: str, key: Any) -> Optional[dict]:
        """The user's trunking data for this plugin (the system configurations, talkgroups and sites in
        its settings, Plugin.trunking). None when not known.

        kind "talkgroup", key = number -> {"name", "tag", "category", "priority", "lockout", "encrypted"};
        kind "site", key = (system id, RFSS, site) -> {"name", "county", "system", "site", "rfss",
        "control", "channels"} (control: control channels in Hz; channels: {channel number: Hz}).
        API 5: kind "system", key = {"frequency", "sysid", "rfss", "site"} (what is known of a control
        channel) -> {"id", "name"}: the enabled system configuration it belongs to. Then key
        {"tg": number, "system": id} looks a talkgroup up in that configuration only, and key
        {"system": id, "frequency": Hz} (or with "sysid", "rfss", "site") finds one of its sites."""
        return None


class Plugin:
    """Base class of every plugin. Override what you need."""

    id: str = ""                   # unique: lower case letters, digits, _ (e.g. "pocsag")
    name: str = ""                 # shown in menus, the channel dialog and its tab
    description: str = ""
    version: str = "1.0"
    author: str = ""
    api_version: int = 1           # the plugin API version (API_VERSION) the plugin needs
    input: str = INPUT_AUDIO
    modes: tuple = ("FM", "AM", "USB", "LSB")      # channel modes it works on
    settings: tuple = ()           # Setting(...) entries
    columns: tuple = ()            # ((key, title), ...): a table tab showing published records
    replaces_audio: bool = False   # it may play audio for its channels (host.play) instead of theirs
    iq_rate: float = 48_000.0      # INPUT_IQ: sample rate wanted (0 = the whole capture)
    events: tuple = ()             # bus topics delivered to on_event() (see EVENT_TOPICS); API 3
    permissions: tuple = ()        # what it does beyond decoding (see PERMISSIONS); shown to the user
    # API 5: the program's trunking tabs in the plugin's settings (see TRUNKING_PAGES): talkgroups,
    # sites (or channel plans) and how followed calls are received; with talkgroups or sites the user
    # also groups them into system configurations. The plugin reads them with host.lookup().
    trunking: tuple = ()

    def __init__(self, host: PluginHost):
        self.host = host

    # Called on the plugin's own thread:
    def start(self) -> None:
        """Before the first block."""

    def process(self, block: ChannelBlock) -> None:
        """One block of an attached channel. Keep up: about 18 blocks a second per channel at 2.4 MS/s."""

    def channel_removed(self, channel_id: str) -> None:
        """The channel is no longer decoded (detached, deleted or not received any more)."""

    def settings_changed(self) -> None:
        """The user changed the plugin's settings (read them with self.host.setting)."""

    def stop(self) -> None:
        """When the plugin is turned off or the program closes."""

    def on_event(self, topic: str, payload: dict) -> None:
        """An event from the program, for each topic in `events` (API 3)."""

    # Called on the GUI thread:
    def create_panel(self, parent=None) -> Optional[Any]:
        """A Qt widget for the plugin's tab, with an add_records(list[dict]) method.

        The default (None) gives a table of `columns`, if any.
        """
        return None

    def wants_audio_for(self, channel_id: str) -> bool:
        """For replaces_audio plugins: whether it supplies a channel's audio right now (any thread)."""
        return False

    @classmethod
    def visible_columns(cls, setting: Callable[[str], Any]) -> Optional[Sequence[str]]:
        """API 5, GUI thread: the keys of the `columns` to show with the current settings (setting(key) gives
        a setting's value), e.g. extra columns only in an advanced mode; None shows them all. Called when
        the tab is made and each time the user changes the plugin's settings. Programs before 0.9.6 show
        every column."""
        return None

    # Called by `sdrscanner --self-test`:
    @classmethod
    def self_test(cls, run: Callable[..., list]) -> Optional[str]:
        """Check the plugin end to end, or return None to be skipped.

        Make a test signal and decode it with `run(samples, mode="FM", settings=None)`, which
        feeds the samples (the plugin's `input`, 48 kHz) to a fresh instance of the plugin
        attached to a test channel and returns the records it published (the last version
        of each "_key"). Raise an exception if the result is wrong; return a short summary.
        """
        return None


def word_wrap_setting(default: bool = False) -> Setting:
    """The setting that makes the program wrap long text in the plugin's table."""
    return Setting(WORD_WRAP, "Wrap long text in the table", "bool", default,
                   "Long messages wrap onto several lines instead of being cut off at the column edge")


def csv_safe(value: Any) -> str:
    """Text for a CSV cell that a spreadsheet won't run as a formula (=, +, -, @ ... get a quote)."""
    return _csv_safe(value)


_RANGE_RE = re.compile(r"^\s*(\d{1,10})\s*(?:-\s*(\d{1,10})\s*)?$")


def parse_ranges(text: Any) -> list[tuple[int, int]]:
    """'1234567, 2000000-2000999' -> [(1234567, 1234567), (2000000, 2000999)]; junk is ignored."""
    out = []
    for part in str(text or "").replace(";", ",").split(","):
        m = _RANGE_RE.match(part)
        if m:
            lo = int(m.group(1))
            hi = int(m.group(2)) if m.group(2) else lo
            out.append((min(lo, hi), max(lo, hi)))
    return out


def in_ranges(value: int, ranges: Sequence[tuple[int, int]]) -> bool:
    return any(lo <= value <= hi for lo, hi in ranges)


def spans(flags: Sequence[bool]) -> list[tuple[int, int]]:
    """[(start, end), ...] of the runs of True in per-character flags (for MARKS)."""
    out: list[tuple[int, int]] = []
    start = None
    for i, f in enumerate(flags):
        if f and start is None:
            start = i
        elif not f and start is not None:
            out.append((start, i))
            start = None
    if start is not None:
        out.append((start, len(flags)))
    return out


def valid_plugin_class(cls: type) -> Optional[str]:
    """None if `cls` looks like a usable plugin class, else what is wrong with it."""
    if not (isinstance(cls, type) and issubclass(cls, Plugin)) or cls is Plugin:
        return "not a Plugin subclass"
    if not isinstance(cls.id, str) or not ID_RE.match(cls.id):
        return f"invalid id {cls.id!r} (lower case letters, digits and _, 2-32 characters)"
    if not isinstance(cls.name, str) or not cls.name.strip():
        return "no name"
    api = getattr(cls, "api_version", 1)
    if not isinstance(api, int) or isinstance(api, bool) or api < 1:
        return f"invalid api_version {api!r}"
    if cls.input not in INPUTS:
        return f"unknown input {cls.input!r}"
    if cls.input == INPUT_IQ and api < 3:
        return "INPUT_IQ needs api_version 3"
    rate = getattr(cls, "iq_rate", 48_000.0)
    if not isinstance(rate, (int, float)) or isinstance(rate, bool) or not 0 <= rate <= 100e6:
        return f"invalid iq_rate {rate!r}"
    for t in getattr(cls, "events", ()) or ():
        if t not in EVENT_TOPICS:
            return f"unknown event topic {t!r}"
    for perm in getattr(cls, "permissions", ()) or ():
        if perm not in PERMISSIONS:
            return f"unknown permission {perm!r}"
    if api > API_VERSION:
        return f"needs plugin API version {api}; this version of SDR Scanner has {API_VERSION} (update it)"
    for s in cls.settings:
        if not isinstance(s, Setting) or s.kind not in SETTING_KINDS:
            return f"invalid setting {s!r}"
        button = s.button
        if button and not (isinstance(button, tuple) and len(button) == 2 and isinstance(button[0], str)
                           and button[0].strip() and callable(button[1])):
            return f"setting {s.key!r}: button must be (label, function)"
        if (s.kind == "folder" or button) and api < 4:
            return f"setting {s.key!r}: folder settings and buttons need api_version 4"
    return None
