# Transcription plugin for SDR Scanner

Speech-to-text of voice transmissions, searchable in its tab, with alerts on spoken keywords. Needs
a speech recogniser installed on this computer (faster-whisper or Vosk).

- **Plugin id:** `transcribe` (version 1.0, by SDR Scanner; needs plugin API 3 or newer)
- **Works on:** FM, AM, USB, LSB channels; it reads the channel's demodulated audio (48 kHz).
- **Declares that it:** connects to other computers or the internet (shown before you turn it on).

## Settings

Change them in *Plugins → Plugins… → Settings…*. They are kept per user (never in a shared profile).

| Setting | Default | What it does |
|---|---|---|
| Recogniser | Automatic (faster-whisper, else Vosk) | — |
| Model | base.en | faster-whisper: a model name (tiny.en, base.en, small.en...) or folder; Vosk: a model folder |
| Language | (empty) | e.g. en; blank: detect |
| Shortest transmission to transcribe (s) | 1.0 | — |
| Alert on these words | (empty) | Comma-separated words or phrases (not case-sensitive), e.g. mayday, fire, Main Street |
| Wrap long text in the table | on | Long messages wrap onto several lines instead of being cut off at the column edge |

## Files

- `__init__.py`, `plugin.py` — the plugin (a Python package that imports only the public plugin API, `sdrscanner.plugins`).
- `tests/` — its tests (`conftest.py` makes the folder importable as `transcribe` whatever the folder is called).

## Developing it as a project of its own

This folder is self-contained, so it can be its own git repository. The program loads every folder in its `plugins/` folder (next to `run_scanner.bat`, or inside the Windows download), so the simplest set-up is to keep the repository there:

```bash
cd plugins
git clone <your repository URL> transcribe
```

Edit the code, then *Plugins → Plugins… → Reload* (or restart the program) to run the new version. Run its tests from the program's folder:

```bash
python -m pytest plugins/transcribe
```

or, from this folder, with the program installed in the environment (`pip install -e <path to the program>`):

```bash
python -m pytest tests
```

See *Writing plugins* in the program's README for the plugin API.
