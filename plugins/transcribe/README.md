# Transcription plugin for SDR Scanner

Speech-to-text of voice transmissions, searchable in its tab, with alerts on spoken keywords. It uses
**Vosk**, an offline speech recogniser that comes with the program. The only thing to fetch is a speech
model, with the **Download model…** button in the plugin's settings.

- **Plugin id:** `transcribe` (version 1.1, by SDR Scanner; needs plugin API 4 or newer, SDR Scanner 0.9.5)
- **Works on:** FM, AM, USB, LSB channels; it reads the channel's demodulated audio (48 kHz), one
  transmission (squelch open to closed) at a time.
- **Declares that it:** connects to the internet (only to download a model when you ask), and reads or
  writes files outside its data folder (the models).

Radio audio is narrowband and often noisy, so transcripts are a search aid, not a record: words are
missed and misheard, more so on weak signals.

## Getting a speech model

1. *Plugins → Plugins…*, select **Transcription**, press **Settings…**.
2. Press **Download model…** next to *Vosk model*. The list of models comes from
   [alphacephei.com](https://alphacephei.com/vosk/models), the makers of Vosk, opened on your computer's
   language. Small models (about 40–80 MB) are quick and work on any computer. Tick *Show large models*
   for the bigger, more accurate ones, which need several GB of memory.
3. Pick one and press **Download**. It is checked against the list's MD5 sum, unpacked, and filled in as
   the *Vosk model*. Press **OK**, then attach *Transcription* to the channels you want transcribed.

Already have a model? Unzip it anywhere and choose its folder with **Browse…** instead.

Where downloaded models go:

- the plugin's own folder, `models/` (in the Windows download: `_internal\plugins\transcribe\models\`);
- or, when that folder can't be written (the program installed somewhere read-only, or a one-file build),
  a per-user folder: `%LOCALAPPDATA%\SDRScanner\transcribe-models\` on Windows,
  `~/Library/Application Support/SDRScanner/transcribe-models/` on macOS and
  `~/.local/share/SDRScanner/transcribe-models/` on Linux.

A new copy of the program (a newer download in another folder) doesn't have the models of the old one.
While the old folder is still there, the plugin keeps using the model in it. Otherwise download the model
again, or choose its folder with *Browse…*.

Nothing is downloaded unless you press *Download*. Nothing is ever sent anywhere: transcription happens on
your computer.

## Settings

Change them in *Plugins → Plugins… → Settings…*. They are kept per user (never in a shared profile).

| Setting | Default | What it does |
|---|---|---|
| Recogniser | Automatic (faster-whisper if installed, else Vosk) | Vosk comes with the program; faster-whisper is used only if you installed it (running from source) |
| Vosk model | (empty) | The model folder. **Download model…** gets one; **Browse…** picks one you have. Empty: the model downloaded last |
| faster-whisper model | base.en | A model name (tiny.en, base.en, small.en...) or folder, if you installed faster-whisper |
| Language (faster-whisper) | (empty) | e.g. en; blank: detect. A Vosk model is for one language |
| Shortest transmission to transcribe (s) | 1.0 | Shorter ones are skipped |
| Alert on these words | (empty) | Comma-separated words or phrases (not case-sensitive), e.g. mayday, fire, Main Street |
| Wrap long text in the table | on | Long messages wrap onto several lines instead of being cut off at the column edge |

Without a model, the *Messages* tab says how to get one (once, until a setting changes).

## Running from source

Vosk is in the program's `requirements.txt` (`pip install -r requirements.txt`), with its `cffi`, `srt`,
`requests` and `tqdm`. faster-whisper is optional: `pip install faster-whisper`.

## Files

- `__init__.py`, `plugin.py` — the plugin (a Python package that imports only the public plugin API,
  `sdrscanner.plugins`).
- `models.py` — the model list, the download (checked and unpacked safely: nothing outside the models
  folder, no links, size limits) and finding the model to use. No Qt.
- `download.py` — the *Download a speech model* window.
- `tests/` — its tests (`conftest.py` makes the folder importable as `transcribe` whatever the folder is
  called, and has a small local web server for the download tests).
- `models/` — downloaded models (not in git, and left out of the program's build).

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
