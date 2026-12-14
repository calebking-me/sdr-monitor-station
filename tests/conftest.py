import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("PYQTGRAPH_QT_LIB", "PySide6")

import tempfile  # noqa: E402

# Keep the GUI's autosaved profile out of the real user config directory.
_cfg_dir = tempfile.mkdtemp(prefix="sdrscanner-test-")
os.environ["XDG_CONFIG_HOME"] = _cfg_dir
os.environ["APPDATA"] = _cfg_dir


def pytest_unconfigure(config):
    """End the process once pytest has reported, without Python's interpreter teardown.

    Destroying the remaining Qt / pyqtgraph objects during interpreter shutdown crashes now and then
    (an access violation after every test has passed), which fails CI runs for nothing. All results
    are written by now; flush and leave with pytest's own exit status.
    """
    if "PySide6.QtCore" not in sys.modules or os.environ.get("SDRSCANNER_TEST_TEARDOWN"):
        return
    status = int(getattr(config, "_sdr_exitstatus", 0))
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(status)


def pytest_sessionfinish(session, exitstatus):
    session.config._sdr_exitstatus = int(exitstatus)
