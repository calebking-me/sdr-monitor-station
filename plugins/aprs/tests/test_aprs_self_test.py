"""The plugin loads into the program's plugin manager, starts, and passes its own end-to-end self-test."""

from aprs import AprsPlugin
from sdrscanner.plugins.testing import run_self_test


def test_self_test(tmp_path):
    assert run_self_test(AprsPlugin, tmp_path)
