"""POCSAG pager decoder plugin.

receiver.py  bits and reliabilities from the FM discriminator (bit clock, integrate and dump)
framer.py    sync words, batches and pages (flywheel, bit slips, damaged words)
code.py      BCH(31,21) + parity code words: errors-and-erasures decoding
text.py      numeric and alphanumeric text; doubtful characters
signals.py   a test transmitter
plugin.py    the plugin: settings, filters, alerts, CSV
"""

from .plugin import BAUDS, PocsagPlugin
from .signals import encode, fsk

__all__ = ["BAUDS", "PocsagPlugin", "encode", "fsk"]
