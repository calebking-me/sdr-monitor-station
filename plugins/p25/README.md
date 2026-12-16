# P25 trunking plugin for SDR Scanner

Decodes P25 control channels (Phase 1 and Phase 2 systems; C4FM, CQPSK and simulcast): the system
and site, every voice grant, Motorola patches. Lists calls with talkgroup, radio ID, encryption and
emergency flags, writes a CSV call log, and follows calls on a spare receiver. Voice is played
through your own DSD-FME program (P25 voice uses proprietary codecs this program doesn't include).
Encrypted calls are muted or ignored, never decrypted.

- **Plugin id:** `p25` (version 2.0, by SDR Scanner; needs plugin API 3 or newer)
- **Works on:** FM channels; it reads the channel's IQ samples at 48 kHz.
- **Declares that it:** starts other programs, accepts network connections, reads or writes files outside its data folder (shown before you turn it on).
- **Audio:** it may play its own audio for the channels it decodes.

## Settings

Change them in *Plugins → Plugins… → Settings…*. They are kept per user (never in a shared profile).

| Setting | Default | What it does |
|---|---|---|
| Follow voice calls | on | Receive each call on its voice channel (on a receiver that covers it, or on an extra receiver set to follow trunked voice calls). Talkgroups locked out in Radio > Talkgroups are not followed. |
| DSD-FME program | (empty) | Full path of your dsd-fme executable (e.g. C:\dsd-fme\dsd-fme.exe). It decodes the voice; without it calls are logged and followed but not heard. Only enter programs you trust. |
| Extra DSD-FME options | (empty) | Added to the command line, e.g. -N for its text interface. Leave empty normally. |
| Encrypted calls | Mute (follow and log, no audio) | Encrypted calls can't be heard. Mute: follow and log them, play nothing. Ignore: log them but don't follow them (keeps receivers free for calls you can hear). |
| Follow private (radio-to-radio) calls | off | — |
| End a call after no updates for (s) | 3.0 | — |
| Control channel modulation | Auto | Auto tries both. Simulcast (LSM) and CQPSK systems are 'linear'; single-site systems are usually C4FM. |
| Write a CSV call log | on | One file a day, p25-calls-YYYY-MM-DD.csv, a row per call when it ends |
| CSV log folder | (empty) | Empty: the p25 folder in the recordings folder |
| Alert on talkgroups / radio IDs | (empty) | Comma-separated numbers or ranges, e.g. 17500, 17400-17499 |
| Alert on emergency calls | on | — |
| Wrap long text in the table | off | Long messages wrap onto several lines instead of being cut off at the column edge |

## Files

- `__init__.py`, `demod.py`, `messages.py`, `phase1.py`, `plugin.py`, `voice.py` — the plugin (a Python package that imports only the public plugin API, `sdrscanner.plugins`).
- `tests/` — its tests (`conftest.py` makes the folder importable as `p25` whatever the folder is called).

## Developing it as a project of its own

This folder is self-contained, so it can be its own git repository. The program loads every folder in its `plugins/` folder (next to `run_scanner.bat`, or inside the Windows download), so the simplest set-up is to keep the repository there:

```bash
cd plugins
git clone <your repository URL> p25
```

Edit the code, then *Plugins → Plugins… → Reload* (or restart the program) to run the new version. Run its tests from the program's folder:

```bash
python -m pytest plugins/p25
```

or, from this folder, with the program installed in the environment (`pip install -e <path to the program>`):

```bash
python -m pytest tests
```

See *Writing plugins* in the program's README for the plugin API.
