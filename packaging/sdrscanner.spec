# PyInstaller spec for SDR Scanner.
#
#   pyinstaller packaging/sdrscanner.spec --noconfirm
#
# Produces dist/SDRScanner/SDRScanner.exe (one-folder build). Set
# SDRSCANNER_ONEFILE=1 for a single self-extracting .exe instead (slower to
# start, more often flagged by antivirus). Works on Linux too (for testing).

import ast
import importlib.util
import os
import sys

from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
ONEFILE = os.environ.get("SDRSCANNER_ONEFILE") == "1"
IS_WIN = sys.platform.startswith("win")
IS_MAC = sys.platform == "darwin"

datas = [(os.path.join(ROOT, "sdrscanner", "gui", "icon.png"), "sdrscanner/gui"),
         (os.path.join(ROOT, "sdrscanner", "i18n"), "sdrscanner/i18n"),
         # Fonts of the appearances (View > Appearance), with their licences.
         (os.path.join(ROOT, "sdrscanner", "gui", "fonts"), "sdrscanner/gui/fonts")]
binaries = []

# librtlsdr shipped by pyrtlsdrlib (statically linked against libusb on Windows).
# It is located at runtime via importlib.resources, so keep the package layout.
try:
    datas += collect_data_files("pyrtlsdrlib", include_py_files=False)
    datas += copy_metadata("pyrtlsdr")
except Exception as e:  # pyrtlsdrlib is optional: users can drop in their own DLL
    print(f"WARNING: pyrtlsdrlib not bundled ({e})")

# libsndfile (FLAC / Ogg / Opus recordings and Icecast streams) ships inside the soundfile wheel.
try:
    datas += collect_data_files("_soundfile_data")
except Exception as e:  # without it recordings fall back to WAV
    print(f"WARNING: libsndfile not bundled ({e})")

# Vosk, the speech recogniser of the transcription plugin, with cffi (which loads its library) and what vosk
# imports: built in, so the plugin only has to download a model (its Download model button). vosk loads
# libvosk from its own folder (on Windows with the MinGW runtime DLLs beside it), so they keep that layout.
VOSK_MODULES = ["vosk", "cffi", "_cffi_backend", "srt", "requests", "tqdm"]
_vosk = importlib.util.find_spec("vosk")
if _vosk is not None and _vosk.submodule_search_locations:
    # Listed one by one: collect_data_files() leaves out .so files (it takes them for Python extensions).
    _vosk_dir = list(_vosk.submodule_search_locations)[0]
    _vosk_libs = [f for f in sorted(os.listdir(_vosk_dir)) if f.lower().endswith((".dll", ".so", ".dylib", ".dyld"))]
    if not _vosk_libs:
        raise SystemExit(f"vosk is installed but its library isn't in {_vosk_dir}")
    binaries += [(os.path.join(_vosk_dir, f), "vosk") for f in _vosk_libs]
    datas += copy_metadata("vosk")
elif IS_WIN:
    raise SystemExit("vosk is not installed: pip install -r requirements.txt (the Windows program includes it)")
else:
    print("WARNING: vosk not bundled (not installed): transcription needs it")
    VOSK_MODULES = []

# The plugins that come with the program: each folder of plugins/ ships as files (the program loads them
# from there at run time, like plugins a user adds: see bundled_plugin_dir()), without their tests or the
# speech models a user downloaded into the transcription plugin's folder (plugins/<name>/models).
PLUGINS = os.path.join(ROOT, "plugins")


def _plugin_dirs():
    for dirpath, dirnames, filenames in os.walk(PLUGINS):
        rel = os.path.relpath(dirpath, PLUGINS)
        skip = {"__pycache__", "tests"} | ({"models"} if rel != "." and os.sep not in rel else set())
        dirnames[:] = sorted(d for d in dirnames if d not in skip and not d.startswith("."))
        yield dirpath, filenames


def _plugin_files():
    return [(os.path.join(dirpath, f), os.path.relpath(dirpath, ROOT))
            for dirpath, filenames in _plugin_dirs()
            for f in sorted(filenames) if not f.endswith((".pyc", ".pyo")) and not f.startswith(".")]


def _module_exists(name):
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError, AttributeError):
        return False


def _plugin_imports():
    """What the bundled plugins import (PyInstaller can't see it: they are loaded from files). Modules that
    aren't installed here are optional ones the plugins cope without."""
    names = set()
    for dirpath, filenames in _plugin_dirs():
        for f in filenames:
            if not f.endswith(".py"):
                continue
            try:
                with open(os.path.join(dirpath, f), encoding="utf-8") as fh:
                    tree = ast.parse(fh.read())
            except (OSError, SyntaxError, UnicodeDecodeError):
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names.update(a.name for a in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                    names.add(node.module)
                    names.update(f"{node.module}.{a.name}" for a in node.names)
    return sorted(n for n in names if _module_exists(n))


datas += _plugin_files()

hiddenimports = [
    "rtlsdr", "rtlsdr.librtlsdr",
    "pyrtlsdrlib", "pyrtlsdrlib.lib", "pyrtlsdrlib.lib.custom_build", "pyrtlsdrlib.platform",
    "scipy.signal", "scipy.fft", "scipy.io.wavfile",
    "sdrscanner.tools.gen_iq", "sdrscanner.tools.sim_source",     # used by --self-test
    "sdrscanner.update",                                          # loaded lazily by the update check
    "soundfile", "_soundfile_data",
    # Every module of the program, including the parts imported lazily (web API, alerts, sources,
    # trunking...), and everything the bundled plugins use.
    *[m for m in collect_submodules("sdrscanner") if ".tests" not in m],
    *_plugin_imports(),
    *VOSK_MODULES,
    # Standard library modules the program itself doesn't use but users' plugins (.py files in the
    # plugin folder) may want: saving, databases, network alerts, e-mail.
    "json", "csv", "sqlite3", "wave", "statistics", "zipfile", "xml.etree.ElementTree", "logging",
    "socket", "ssl", "urllib.request", "urllib.parse", "http.client", "smtplib", "email.message",
    "email.mime.text",
]

excludes = [
    # Other Qt bindings pyqtgraph can use; we only ship PySide6.
    "PyQt5", "PyQt6", "PySide2",
    # Optional pyqtgraph extras and heavy packages we never import.
    "pyqtgraph.opengl", "OpenGL", "matplotlib", "pandas", "h5py", "cupy", "numba",
    "IPython", "jupyter", "notebook", "tkinter", "pytest",
    # PySide6 modules not used by the app.
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick",
    "PySide6.QtWebChannel", "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtQuickWidgets",
    "PySide6.Qt3DCore", "PySide6.Qt3DRender", "PySide6.QtMultimedia", "PySide6.QtPdf",
    "PySide6.QtCharts", "PySide6.QtDataVisualization", "PySide6.QtBluetooth",
    "PySide6.QtSql", "PySide6.QtTest", "PySide6.QtDesigner",
    "PySide6.QtSvgWidgets",
]

a = Analysis(
    [os.path.join(SPECPATH, "launcher.py")],
    pathex=[ROOT],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=excludes,
    noarchive=False,
)
pyz = PYZ(a.pure)

icon = os.path.join(SPECPATH, "sdrscanner.ico") if IS_WIN else None
exe_kwargs = dict(
    name="SDRScanner",
    icon=icon,
    console=False,          # GUI app: no console window. Use --self-test REPORT for diagnostics.
    upx=False,              # UPX-packed Qt DLLs trigger antivirus false positives
    version=os.path.join(SPECPATH, "version_info.txt") if IS_WIN else None,
)

if ONEFILE:
    exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], runtime_tmpdir=None, **exe_kwargs)
else:
    exe = EXE(pyz, a.scripts, [], exclude_binaries=True, **exe_kwargs)
    coll = COLLECT(exe, a.binaries, a.datas, upx=False, name="SDRScanner")
    if IS_MAC:
        app = BUNDLE(coll, name="SDRScanner.app", icon=None, bundle_identifier="io.github.sdrscanner",
                     info_plist={"NSHighResolutionCapable": True,
                                 "NSMicrophoneUsageDescription": "Not used; required by the audio library."})
