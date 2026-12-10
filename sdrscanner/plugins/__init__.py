"""Plugins: decoders and other features added without changing the program.

See api.py for how to write one, manager.py for how they are loaded and run.
"""

from .api import (
    API_VERSION, AUDIO_RATE, INPUT_AUDIO, INPUT_DISCRIMINATOR, ChannelBlock, Plugin, PluginHost, Setting,
)

__all__ = ["API_VERSION", "AUDIO_RATE", "INPUT_AUDIO", "INPUT_DISCRIMINATOR", "ChannelBlock", "Plugin",
           "PluginHost", "Setting"]
