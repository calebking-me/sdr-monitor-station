# P25 / NXDN / dPMR plugin for SDR Scanner

Identifies P25 Phase 1, NXDN and dPMR transmissions by their frame sync; for P25 shows the network
access code (NAC) and frame types. Identification only: no voice, no decryption.

- **Plugin id:** `digivoice` (version 1.0, by SDR Scanner; needs plugin API 3 or newer)
- **Works on:** FM channels; it reads the channel's FM discriminator output (48 kHz, before de-emphasis).

## Files

- `__init__.py`, `fsk4.py`, `plugin.py` — the plugin (a Python package that imports only the public plugin API, `sdrscanner.plugins`).
- `tests/` — its tests (`conftest.py` makes the folder importable as `digivoice` whatever the folder is called).

## Developing it as a project of its own

This folder is self-contained, so it can be its own git repository. The program loads every folder in its `plugins/` folder (next to `run_scanner.bat`, or inside the Windows download), so the simplest set-up is to keep the repository there:

```bash
cd plugins
git clone <your repository URL> digivoice
```

Edit the code, then *Plugins → Plugins… → Reload* (or restart the program) to run the new version. Run its tests from the program's folder:

```bash
python -m pytest plugins/digivoice
```

or, from this folder, with the program installed in the environment (`pip install -e <path to the program>`):

```bash
python -m pytest tests
```

See *Writing plugins* in the program's README for the plugin API.
