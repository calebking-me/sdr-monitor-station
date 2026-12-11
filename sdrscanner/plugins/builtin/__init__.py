"""The plugins that come with the program.

Each is a self-contained package that uses only the public plugin API
(sdrscanner.plugins.api), so it can also be distributed on its own: copied as a
folder into the user plugin folder, or installed as a Python package.
"""

from .atis import AtisPlugin
from .cw import CwPlugin
from .dmr import DmrPlugin
from .pocsag import PocsagPlugin
from .snr import SnrPlugin

BUILTIN_PLUGINS = [PocsagPlugin, CwPlugin, DmrPlugin, AtisPlugin, SnrPlugin]

__all__ = ["BUILTIN_PLUGINS", "AtisPlugin", "CwPlugin", "DmrPlugin", "PocsagPlugin", "SnrPlugin"]
