"""The plugin loads into the program's plugin manager, starts, and passes its own end-to-end self-test."""

from snr import SnrPlugin
from sdrscanner.plugins.testing import run_self_test


def test_self_test(tmp_path):
    assert run_self_test(SnrPlugin, tmp_path)
