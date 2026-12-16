"""Test set-up for this plugin: it is importable as `transcribe` whatever its folder is called.

The program (sdrscanner) must be importable: run the tests from the program's folder (with this plugin in its
plugins/ folder), or install the program into the environment you test in.
"""

from pathlib import Path

from sdrscanner.plugins.testing import import_plugin_folder, setup_test_environment

setup_test_environment()
import_plugin_folder(Path(__file__).resolve().parents[1], "transcribe")
