# APRS plugin for SDR Scanner

Decodes APRS packets (AX.25, 1200 baud AFSK, e.g. 144.390 / 144.800 MHz): positions (also compressed
and Mic-E), status, messages and objects. Stations with positions appear on the map.

- **Plugin id:** `aprs` (version 1.0, by SDR Scanner; needs plugin API 3 or newer)
- **Works on:** FM channels; it reads the channel's demodulated audio (48 kHz).

## Settings

Change them in *Plugins → Plugins… → Settings…*. They are kept per user (never in a shared profile).

| Setting | Default | What it does |
|---|---|---|
| Alert on these call signs | (empty) | Comma-separated, e.g. N0CALL-9, a message to or from one of them alerts |
| Decode while the squelch is closed | on | — |

## Files

- `__init__.py`, `ax25.py`, `plugin.py` — the plugin (a Python package that imports only the public plugin API, `sdrscanner.plugins`).
- `tests/` — its tests (`conftest.py` makes the folder importable as `aprs` whatever the folder is called).

## Developing it as a project of its own

This folder is self-contained, so it can be its own git repository. The program loads every folder in its `plugins/` folder (next to `run_scanner.bat`, or inside the Windows download), so the simplest set-up is to keep the repository there:

```bash
cd plugins
git clone <your repository URL> aprs
```

Edit the code, then *Plugins → Plugins… → Reload* (or restart the program) to run the new version. Run its tests from the program's folder:

```bash
python -m pytest plugins/aprs
```

or, from this folder, with the program installed in the environment (`pip install -e <path to the program>`):

```bash
python -m pytest tests
```

See *Writing plugins* in the program's README for the plugin API.
