# TETRA / VDL2 identifier plugin for SDR Scanner

Recognises TETRA and VDL Mode 2 (aircraft data) carriers by their symbol rate and modulation.
Identification only.

- **Plugin id:** `psk_id` (version 1.0, by SDR Scanner; needs plugin API 3 or newer)
- **Works on:** FM, AM channels; it reads the channel's IQ samples at 72 kHz.

## Files

- `__init__.py`, `detect.py`, `plugin.py` — the plugin (a Python package that imports only the public plugin API, `sdrscanner.plugins`).
- `tests/` — its tests (`conftest.py` makes the folder importable as `psk_id` whatever the folder is called).

## Developing it as a project of its own

This folder is self-contained, so it can be its own git repository. The program loads every folder in its `plugins/` folder (next to `run_scanner.bat`, or inside the Windows download), so the simplest set-up is to keep the repository there:

```bash
cd plugins
git clone <your repository URL> psk_id
```

Edit the code, then *Plugins → Plugins… → Reload* (or restart the program) to run the new version. Run its tests from the program's folder:

```bash
python -m pytest plugins/psk_id
```

or, from this folder, with the program installed in the environment (`pip install -e <path to the program>`):

```bash
python -m pytest tests
```

See *Writing plugins* in the program's README for the plugin API.
