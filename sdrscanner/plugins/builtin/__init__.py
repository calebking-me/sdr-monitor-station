"""Plugins that come with the program (imported explicitly so packaged builds include them)."""

from .cw import CwPlugin
from .dmr import DmrPlugin
from .pocsag import PocsagPlugin

BUILTIN_PLUGINS = [PocsagPlugin, CwPlugin, DmrPlugin]

__all__ = ["BUILTIN_PLUGINS", "CwPlugin", "DmrPlugin", "PocsagPlugin"]
