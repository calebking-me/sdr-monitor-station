# Signal / SNR plugin for SDR Scanner

Live signal-strength and signal-to-noise gauge for each decoded channel. The noise floor is learned
from the quiet periods between transmissions.

- **Plugin id:** `snr` (version 1.0, by SDR Scanner; needs plugin API 2 or newer)
- **Works on:** FM, AM, USB, LSB channels; it reads the channel's demodulated audio (48 kHz).

## Settings

Change them in *Plugins → Plugins… → Settings…*. They are kept per user (never in a shared profile).

| Setting | Default | What it does |
|---|---|---|
| Noise-floor adaptation | Normal | How quickly the learned noise floor follows a changing band |
| Gauge full scale | 40 | The SNR (dB) at the right-hand end of the bar |
| Show a peak-hold marker | on | — |

## Files

- `__init__.py`, `panel.py`, `plugin.py` — the plugin (a Python package that imports only the public plugin API, `sdrscanner.plugins`).
- `tests/` — its tests (`conftest.py` makes the folder importable as `snr` whatever the folder is called).

## Developing it as a project of its own

This folder is self-contained, so it can be its own git repository. The program loads every folder in its `plugins/` folder (next to `run_scanner.bat`, or inside the Windows download), so the simplest set-up is to keep the repository there:

```bash
cd plugins
git clone <your repository URL> snr
```

Edit the code, then *Plugins → Plugins… → Reload* (or restart the program) to run the new version. Run its tests from the program's folder:

```bash
python -m pytest plugins/snr
```

or, from this folder, with the program installed in the environment (`pip install -e <path to the program>`):

```bash
python -m pytest tests
```

See *Writing plugins* in the program's README for the plugin API.
