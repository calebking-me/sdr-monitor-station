"""Test set-up for the whole repository: the program's tests (tests/) and each plugin's own (plugins/*/tests)."""

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("PYQTGRAPH_QT_LIB", "PySide6")

# Keep the GUI's autosaved profile out of the real user config directory (the plugins' test set-up,
# sdrscanner.plugins.testing.setup_test_environment, keeps using this folder).
_cfg_dir = tempfile.mkdtemp(prefix="sdrscanner-test-")
os.environ["SDRSCANNER_TEST_CONFIG"] = _cfg_dir
os.environ["XDG_CONFIG_HOME"] = _cfg_dir
os.environ["APPDATA"] = _cfg_dir


def pytest_collection_modifyitems(config, items):
    """Run the theme tests (tests/test_themes.py) first.

    Changing the theme restyles every widget that exists, and the other GUI tests close their windows
    without deleting them: tens of thousands of widgets by the end of the run, which made each theme
    change take minutes. The order of everything else is kept.
    """
    items.sort(key=lambda item: item.path.name != "test_themes.py")


def pytest_unconfigure(config):
    """End the process once pytest has reported, without Python's interpreter teardown.

    Destroying the remaining Qt / pyqtgraph objects during interpreter shutdown, or unloading Qt's DLLs on
    Windows, crashes now and then (an access violation after every test has passed), which fails CI runs
    for nothing. All results
    are written by now; flush and leave with pytest's own exit status.
    """
    if "PySide6.QtCore" not in sys.modules or os.environ.get("SDRSCANNER_TEST_TEARDOWN"):
        return
    status = int(getattr(config, "_sdr_exitstatus", 0))
    sys.stdout.flush()
    sys.stderr.flush()
    if os.name == "nt":
        # os._exit still runs the DLLs' unload code on Windows (ExitProcess), which is where Qt crashes;
        # TerminateProcess doesn't.
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.windll.kernel32
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        k32.TerminateProcess.argtypes = (wintypes.HANDLE, wintypes.UINT)
        k32.TerminateProcess(k32.GetCurrentProcess(), status)
    os._exit(status)


def pytest_sessionfinish(session, exitstatus):
    session.config._sdr_exitstatus = int(exitstatus)
