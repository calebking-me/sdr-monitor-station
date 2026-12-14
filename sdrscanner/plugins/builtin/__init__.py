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
from .digivoice import DigitalVoicePlugin
from .dmr import DmrPlugin
from .dsc import DscPlugin
from .flex import FlexPlugin
from .ism import IsmPlugin
from .p25 import P25Plugin
from .pocsag import PocsagPlugin
from .psk_id import PskIdPlugin
from .rds import RdsPlugin
from .sigavg import SignalAveragePlugin
from .snr import SnrPlugin
from .tones import TonesPlugin
from .transcribe import TranscribePlugin

BUILTIN_PLUGINS = [PocsagPlugin, CwPlugin, DmrPlugin, AcarsPlugin, AtisPlugin, SnrPlugin, TranscribePlugin,
                   SignalAveragePlugin, AprsPlugin, AisPlugin, AdsbPlugin, DscPlugin, TonesPlugin, RdsPlugin,
                   DigitalVoicePlugin, PskIdPlugin, FlexPlugin, IsmPlugin, P25Plugin]

__all__ = ["BUILTIN_PLUGINS", "AcarsPlugin", "AtisPlugin", "CwPlugin", "DmrPlugin", "PocsagPlugin", "SnrPlugin", "TranscribePlugin",
           "SignalAveragePlugin", "AprsPlugin", "AisPlugin", "AdsbPlugin", "DscPlugin",
           "TonesPlugin", "RdsPlugin",
           "DigitalVoicePlugin", "PskIdPlugin", "FlexPlugin",
           "IsmPlugin", "P25Plugin"]
