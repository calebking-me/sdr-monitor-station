"""The plugins that come with the program.

Each is a self-contained package that uses only the public plugin API
(sdrscanner.plugins.api), so it can also be distributed on its own: copied as a
folder into the user plugin folder, or installed as a Python package.
"""

from .acars import AcarsPlugin
from .adsb import AdsbPlugin
from .ais import AisPlugin
from .aprs import AprsPlugin
from .atis import AtisPlugin
from .cw import CwPlugin
from .dmr import DmrPlugin
from .dsc import DscPlugin
from .pocsag import PocsagPlugin
from .sigavg import SignalAveragePlugin
from .snr import SnrPlugin
from .tones import TonesPlugin
from .transcribe import TranscribePlugin

BUILTIN_PLUGINS = [PocsagPlugin, CwPlugin, DmrPlugin, AcarsPlugin, AtisPlugin, SnrPlugin, TranscribePlugin,
                   SignalAveragePlugin, AprsPlugin, AisPlugin, AdsbPlugin, DscPlugin, TonesPlugin]

__all__ = ["BUILTIN_PLUGINS", "AcarsPlugin", "AtisPlugin", "CwPlugin", "DmrPlugin", "PocsagPlugin", "SnrPlugin", "TranscribePlugin",
           "SignalAveragePlugin", "AprsPlugin", "AisPlugin", "AdsbPlugin", "DscPlugin",
           "TonesPlugin"]
