"""The plugin loads into the program's plugin manager, starts, and passes its own end-to-end self-test."""

from nxdn import NXDNPlugin
from sdrscanner.plugins.testing import run_self_test


def test_self_test(tmp_path):
    assert "TG 1000 from unit 2001 at 451.5 MHz" in run_self_test(NXDNPlugin, tmp_path)
