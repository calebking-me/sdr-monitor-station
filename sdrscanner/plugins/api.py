"""Plugin API: add decoders and other features without changing the program.

A plugin is a class derived from `Plugin`. It is attached to channels (in the
channel dialog, "Decoders"), receives each attached channel's signal in blocks
of about 55 ms on its own thread, and reports what it finds through its
`host`: records for its tab, alerts, messages, or audio to play instead of the
channel's own.

    from sdrscanner.plugins.api import Plugin, Setting

    class Tone1750(Plugin):
        id = "tone1750"
        name = "1750 Hz tone"
        description = "Logs 1750 Hz repeater access tone bursts."
        columns = (("time", "Time"), ("channel", "Channel"), ("length", "Length (s)"))

        def process(self, block):
            ...                                   # look at block.samples
            self.host.publish({"time": "...", "channel": block.channel_name, "length": 0.4})

Put the file in the user plugin folder (Plugins -> Open plugin folder) and
restart. Plugins run with the same rights as the program itself: only install
plugins you trust.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import numpy as np

API_VERSION = 1
AUDIO_RATE = 48_000

# What a plugin is given for each block (Plugin.input):
INPUT_AUDIO = "audio"                  # demodulated audio before the squelch, float32 -1..1
INPUT_DISCRIMINATOR = "discriminator"  # FM discriminator output, 1.0 = the channel's nominal deviation
#                                        (2.5 kHz for a 12.5 kHz channel, 5 kHz for 25 kHz); no
#                                        de-emphasis or audio filtering - for data modes

ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,31}$")
MAX_TEXT_SETTING = 500


@dataclass(frozen=True)
class Setting:
    """One user setting of a plugin; the settings dialog is built from these."""

    key: str
    label: str
    kind: str = "text"             # text | bool | int | float | choice
    default: Any = ""
    help: str = ""
    choices: tuple = ()            # choice: ((value, label), ...)
    minimum: float = -1e12
    maximum: float = 1e12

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


class Plugin:
    """Base class of every plugin. Override what you need."""

    id: str = ""                   # unique: lower case letters, digits, _ (e.g. "pocsag")
    name: str = ""                 # shown in menus, the channel dialog and its tab
    description: str = ""
    version: str = "1.0"
    author: str = ""
    input: str = INPUT_AUDIO
    modes: tuple = ("FM", "AM", "USB", "LSB")      # channel modes it works on
    settings: tuple = ()           # Setting(...) entries
    columns: tuple = ()            # ((key, title), ...): a table tab showing published records
    replaces_audio: bool = False   # it may play audio for its channels (host.play) instead of theirs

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

    # Called on the GUI thread:
    def create_panel(self, parent=None) -> Optional[Any]:
        """A Qt widget for the plugin's tab, with an add_records(list[dict]) method.

        The default (None) gives a table of `columns`, if any.
        """
        return None

    def wants_audio_for(self, channel_id: str) -> bool:
        """For replaces_audio plugins: whether it supplies a channel's audio right now (any thread)."""
        return False


def valid_plugin_class(cls: type) -> Optional[str]:
    """None if `cls` looks like a usable plugin class, else what is wrong with it."""
    if not (isinstance(cls, type) and issubclass(cls, Plugin)) or cls is Plugin:
        return "not a Plugin subclass"
    if not isinstance(cls.id, str) or not ID_RE.match(cls.id):
        return f"invalid id {cls.id!r} (lower case letters, digits and _, 2-32 characters)"
    if not isinstance(cls.name, str) or not cls.name.strip():
        return "no name"
    if cls.input not in (INPUT_AUDIO, INPUT_DISCRIMINATOR):
        return f"unknown input {cls.input!r}"
    for s in cls.settings:
        if not isinstance(s, Setting) or s.kind not in ("text", "bool", "int", "float", "choice"):
            return f"invalid setting {s!r}"
    return None
