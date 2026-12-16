# Morse (CW) plugin for SDR Scanner

Decodes Morse code: CW on SSB channels, AM beacons and the morse IDs of FM repeaters. Finds the tone
pitch and the sending speed by itself.

- **Plugin id:** `cw` (version 1.0; needs plugin API 1 or newer)
- **Works on:** FM, AM, USB, LSB channels; it reads the channel's demodulated audio (48 kHz).

## Settings

Change them in *Plugins → Plugins… → Settings…*. They are kept per user (never in a shared profile).

| Setting | Default | What it does |
|---|---|---|
| Tone pitch (Hz) | 0 | 0 = find it automatically (300-1500 Hz) |
| Starting speed (WPM) | 20 | The speed is followed automatically from here. Set it near the expected speed for messages made only of dots or only of dashes (EEE, 555, TTT, 000) |
| Decode while there is no signal above the squelch | off | Normally only audio with a signal above the channel's squelch level is decoded (the noise after an FM carrier drops would otherwise look like elements). Turn on for weak CW on SSB channels whose squelch is set above it. |
| Wrap long text in the table | on | Long messages wrap onto several lines instead of being cut off at the column edge |

## Files

- `__init__.py`, `plugin.py` — the plugin (a Python package that imports only the public plugin API, `sdrscanner.plugins`).
- `tests/` — its tests (`conftest.py` makes the folder importable as `cw` whatever the folder is called).

## Developing it as a project of its own

This folder is self-contained, so it can be its own git repository. The program loads every folder in its `plugins/` folder (next to `run_scanner.bat`, or inside the Windows download), so the simplest set-up is to keep the repository there:

```bash
cd plugins
git clone <your repository URL> cw
```

Edit the code, then *Plugins → Plugins… → Reload* (or restart the program) to run the new version. Run its tests from the program's folder:

```bash
python -m pytest plugins/cw
```

or, from this folder, with the program installed in the environment (`pip install -e <path to the program>`):

```bash
python -m pytest tests
```

See *Writing plugins* in the program's README for the plugin API.
