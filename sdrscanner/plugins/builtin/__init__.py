"""The plugins that come with the program.

Each is a self-contained package that uses only the public plugin API
(sdrscanner.plugins.api), so it can also be distributed on its own: copied as a
folder into the user plugin folder, or installed as a Python package.
"""

from .acars import AcarsPlugin
from .atis import AtisPlugin
from .cw import CwPlugin
from .dmr import DmrPlugin
from .pocsag import PocsagPlugin
from .snr import SnrPlugin
from .transcribe import TranscribePlugin

BUILTIN_PLUGINS = [PocsagPlugin, CwPlugin, DmrPlugin, AcarsPlugin, AtisPlugin, SnrPlugin, TranscribePlugin]

__all__ = ["BUILTIN_PLUGINS", "AcarsPlugin", "AtisPlugin", "CwPlugin", "DmrPlugin", "PocsagPlugin", "SnrPlugin", "TranscribePlugin"]
