# AIS (ships) plugin for SDR Scanner

Decodes AIS from ships, base stations and navigation aids (161.975 and 162.025 MHz, use 25 kHz FM
channels): positions, speed, course, names, call signs and destinations. Ships appear on the map.

- **Plugin id:** `ais` (version 1.0, by SDR Scanner; needs plugin API 3 or newer)
- **Works on:** FM channels; it reads the channel's FM discriminator output (48 kHz, before de-emphasis).

## Settings

Change them in *Plugins → Plugins… → Settings…*. They are kept per user (never in a shared profile).

| Setting | Default | What it does |
|---|---|---|
| Decode while the squelch is closed | on | — |

## Files

- `__init__.py`, `messages.py`, `plugin.py` — the plugin (a Python package that imports only the public plugin API, `sdrscanner.plugins`).
- `tests/` — its tests (`conftest.py` makes the folder importable as `ais` whatever the folder is called).

## Developing it as a project of its own

This folder is self-contained, so it can be its own git repository. The program loads every folder in its `plugins/` folder (next to `run_scanner.bat`, or inside the Windows download), so the simplest set-up is to keep the repository there:

```bash
cd plugins
git clone <your repository URL> ais
```

Edit the code, then *Plugins → Plugins… → Reload* (or restart the program) to run the new version. Run its tests from the program's folder:

```bash
python -m pytest plugins/ais
```

or, from this folder, with the program installed in the environment (`pip install -e <path to the program>`):

```bash
python -m pytest tests
```

See *Writing plugins* in the program's README for the plugin API.
