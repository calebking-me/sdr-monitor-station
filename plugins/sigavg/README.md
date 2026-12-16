# Signal average plugin for SDR Scanner

Average signal level of a channel over a period you choose (1 s to 10 min), with peak, minimum,
spread, change and best-so-far. For aiming antennas and comparing setups; an optional tone rises in
pitch as the signal gets stronger.

- **Plugin id:** `sigavg` (version 1.0, by SDR Scanner; needs plugin API 3 or newer)
- **Works on:** FM, AM, USB, LSB channels; it reads the channel's IQ samples at 16 kHz.
- **Audio:** it may play its own audio for the channels it decodes.

## Settings

Change them in *Plugins → Plugins… → Settings…*. They are kept per user (never in a shared profile).

| Setting | Default | What it does |
|---|---|---|
| Averaging period (seconds) | 10.0 | How long each average covers |
| Averaging | Sliding window | Sliding: always the last period. Fixed: one complete period after another (the change column then compares with the previous period) |
| Measured bandwidth (kHz) | 12.5 | The width around the channel frequency whose power is measured |
| Aiming tone | off | Replace the channel's audio with a tone whose pitch follows the signal level |
| Tone: level at the lowest pitch (dBFS) | -100.0 | — |
| Tone: level at the highest pitch (dBFS) | -40.0 | — |

## Files

- `__init__.py`, `panel.py`, `plugin.py` — the plugin (a Python package that imports only the public plugin API, `sdrscanner.plugins`).
- `tests/` — its tests (`conftest.py` makes the folder importable as `sigavg` whatever the folder is called).

## Developing it as a project of its own

This folder is self-contained, so it can be its own git repository. The program loads every folder in its `plugins/` folder (next to `run_scanner.bat`, or inside the Windows download), so the simplest set-up is to keep the repository there:

```bash
cd plugins
git clone <your repository URL> sigavg
```

Edit the code, then *Plugins → Plugins… → Reload* (or restart the program) to run the new version. Run its tests from the program's folder:

```bash
python -m pytest plugins/sigavg
```

or, from this folder, with the program installed in the environment (`pip install -e <path to the program>`):

```bash
python -m pytest tests
```

See *Writing plugins* in the program's README for the plugin API.
