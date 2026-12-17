# DMR plugin for SDR Scanner

Decodes DMR (Tier II) on FM channels, repeater and direct-mode (simplex): lists calls with
talkgroup, radio ID, time slot, colour code and talker alias, flags encrypted calls, alerts on
chosen talkgroups or IDs, and silences the digital noise. Voice audio needs a separate decoder
program (DMR voice uses the proprietary AMBE+2 codec); encrypted voice is not decrypted.

- **Plugin id:** `dmr` (version 1.0; needs plugin API 1 or newer)
- **Works on:** FM channels; it reads the channel's FM discriminator output (48 kHz, before de-emphasis).
- **Audio:** it may play its own audio for the channels it decodes.

## Settings

Change them in *Plugins → Plugins… → Settings…*. They are kept per user (never in a shared profile).

| Setting | Default | What it does |
|---|---|---|
| Alert on talkgroups / radio IDs | (empty) | Comma-separated numbers or ranges, e.g. 91, 3100, 3101000-3101999; a call to or from one of them alerts |
| Silence the digital noise | on | While a DMR signal is received, play silence (or the decoder program's audio) instead of the buzz |
| Voice decoder command (optional) | (empty) | A program that reads 48 kHz 16-bit mono FM discriminator audio on its standard input and writes 16-bit audio on its standard output, such as a DSD build that supports pipes; one runs for each DMR channel (up to 4). Only enter programs you trust. |
| Decoder output sample rate (Hz) | 8000 | — |
| Decoder output channels | Mono | — |
| Decode while the squelch is closed | off | Normally only blocks with the squelch open are decoded |
| Follow Tier III voice grants (trunking) | off | On a DMR Tier III control channel, receive each voice call on its traffic channel as a temporary channel (needs the channel plan below). The Talkgroups tab of the plugin's settings names talkgroups and locks them out; the Following tab sets how calls are received |
| Trunking channel plan | (empty) | Logical channel numbers and their frequencies in MHz, e.g. 1=451.0125, 2=451.5125 |
| Wrap long text in the table | off | Long messages wrap onto several lines instead of being cut off at the column edge |

## Files

- `__init__.py`, `codec.py`, `plugin.py` — the plugin (a Python package that imports only the public plugin API, `sdrscanner.plugins`).
- `tests/` — its tests (`conftest.py` makes the folder importable as `dmr` whatever the folder is called).

## Developing it as a project of its own

This folder is self-contained, so it can be its own git repository. The program loads every folder in its `plugins/` folder (next to `run_scanner.bat`, or inside the Windows download), so the simplest set-up is to keep the repository there:

```bash
cd plugins
git clone <your repository URL> dmr
```

Edit the code, then *Plugins → Plugins… → Reload* (or restart the program) to run the new version. Run its tests from the program's folder:

```bash
python -m pytest plugins/dmr
```

or, from this folder, with the program installed in the environment (`pip install -e <path to the program>`):

```bash
python -m pytest tests
```

See *Writing plugins* in the program's README for the plugin API.
