# ADS-B (aircraft) plugin for SDR Scanner

Decodes ADS-B on 1090 MHz: aircraft address, flight number, altitude, position, speed, heading and
climb rate. Needs a sample rate of 2 MS/s or more; add a channel at 1090 MHz. Aircraft appear on the
map.

- **Plugin id:** `adsb` (version 1.0, by SDR Scanner; needs plugin API 3 or newer)
- **Works on:** AM, FM channels; it reads the channel's IQ samples.

## Settings

Change them in *Plugins → Plugins… → Settings…*. They are kept per user (never in a shared profile).

| Setting | Default | What it does |
|---|---|---|
| Detection threshold (preamble ratio) | 2.5 | — |

## Files

- `__init__.py`, `modes.py`, `plugin.py` — the plugin (a Python package that imports only the public plugin API, `sdrscanner.plugins`).
- `tests/` — its tests (`conftest.py` makes the folder importable as `adsb` whatever the folder is called).

## Developing it as a project of its own

This folder is self-contained, so it can be its own git repository. The program loads every folder in its `plugins/` folder (next to `run_scanner.bat`, or inside the Windows download), so the simplest set-up is to keep the repository there:

```bash
cd plugins
git clone <your repository URL> adsb
```

Edit the code, then *Plugins → Plugins… → Reload* (or restart the program) to run the new version. Run its tests from the program's folder:

```bash
python -m pytest plugins/adsb
```

or, from this folder, with the program installed in the environment (`pip install -e <path to the program>`):

```bash
python -m pytest tests
```

See *Writing plugins* in the program's README for the plugin API.
