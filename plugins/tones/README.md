# DTMF / 5-tone / SELCAL plugin for SDR Scanner

Decodes DTMF digits, sequential 5-tone calls (ZVEI1, CCIR or EEA) and aviation SELCAL codes, with
alerts on chosen codes.

- **Plugin id:** `tones` (version 1.0, by SDR Scanner; needs plugin API 3 or newer)
- **Works on:** FM, AM, USB, LSB channels; it reads the channel's demodulated audio (48 kHz).

## Settings

Change them in *Plugins → Plugins… → Settings…*. They are kept per user (never in a shared profile).

| Setting | Default | What it does |
|---|---|---|
| DTMF | on | — |
| 5-tone system | ZVEI1 | — |
| SELCAL | on | — |
| Alert on these codes | (empty) | Comma-separated, e.g. 12345, AB-CD, *911# |

## Files

- `__init__.py`, `plugin.py`, `tones.py` — the plugin (a Python package that imports only the public plugin API, `sdrscanner.plugins`).
- `tests/` — its tests (`conftest.py` makes the folder importable as `tones` whatever the folder is called).

## Developing it as a project of its own

This folder is self-contained, so it can be its own git repository. The program loads every folder in its `plugins/` folder (next to `run_scanner.bat`, or inside the Windows download), so the simplest set-up is to keep the repository there:

```bash
cd plugins
git clone <your repository URL> tones
```

Edit the code, then *Plugins → Plugins… → Reload* (or restart the program) to run the new version. Run its tests from the program's folder:

```bash
python -m pytest plugins/tones
```

or, from this folder, with the program installed in the environment (`pip install -e <path to the program>`):

```bash
python -m pytest tests
```

See *Writing plugins* in the program's README for the plugin API.
