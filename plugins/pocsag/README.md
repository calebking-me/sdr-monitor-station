# POCSAG plugin for SDR Scanner

Decodes POCSAG pager messages (512, 1200 and 2400 baud) on FM channels, with strong error
correction; doubtful characters are underlined. Can save messages to a CSV file and alert on
capcodes or keywords.

- **Plugin id:** `pocsag` (version 2.0; needs plugin API 2 or newer)
- **Works on:** FM channels; it reads the channel's FM discriminator output (48 kHz, before de-emphasis).

## Settings

Change them in *Plugins → Plugins… → Settings…*. They are kept per user (never in a shared profile).

| Setting | Default | What it does |
|---|---|---|
| Decode | All the time | Pager signals are found reliably in noise, so decoding all the time catches weak pagers that never open the squelch |
| Decode 512 baud | on | Turn off speeds not used where you listen: saves processing |
| Decode 1200 baud | on | — |
| Decode 2400 baud | on | — |
| Error correction | Best (doubtful characters underlined) | Best: uses how clearly each bit was received, fills in erased bits and picks the reading that makes sense; anything it isn't sure of is underlined. Strict: only the standard correction of up to 2 bits per code word; damaged code words are shown as ? |
| Messages with damaged parts | Show them, damaged parts underlined | — |
| Message format | Automatic | Auto: function 0 is numeric, the others alphanumeric (the usual convention). |
| Character set | ASCII (English) | Pagers in some countries send national letters in place of [ \ ] { \| } ~ |
| Show tone-only pages | on | Pages without a message |
| Only show capcodes | (empty) | Comma-separated capcodes or ranges, e.g. 1234567, 2000000-2000999 (empty = all) |
| Hide capcodes | (empty) | Capcodes or ranges never shown |
| Hide repeats within (seconds) | 0 | The same message to the same capcode again within this time is shown once; a clean repeat replaces a damaged first copy. 0 = show every one |
| Alert on capcodes | (empty) | Comma-separated capcodes or ranges, e.g. 1234567, 2000000-2000999 |
| Alert on keywords | (empty) | Comma-separated words or phrases; a message containing any of them (any case) alerts |
| Keywords match whole words only | off | FIRE then doesn't match FIREWORKS |
| Save messages to CSV | off | One file per day, pocsag_YYYY-MM-DD.csv, in the folder below |
| CSV folder | (empty) | Empty = the 'pocsag' folder in the recordings folder |
| Wrap long text in the table | on | Long messages wrap onto several lines instead of being cut off at the column edge |

## Files

- `__init__.py`, `code.py`, `framer.py`, `plugin.py`, `receiver.py`, `signals.py`, `text.py` — the plugin (a Python package that imports only the public plugin API, `sdrscanner.plugins`).
- `tests/` — its tests (`conftest.py` makes the folder importable as `pocsag` whatever the folder is called).

## Developing it as a project of its own

This folder is self-contained, so it can be its own git repository. The program loads every folder in its `plugins/` folder (next to `run_scanner.bat`, or inside the Windows download), so the simplest set-up is to keep the repository there:

```bash
cd plugins
git clone <your repository URL> pocsag
```

Edit the code, then *Plugins → Plugins… → Reload* (or restart the program) to run the new version. Run its tests from the program's folder:

```bash
python -m pytest plugins/pocsag
```

or, from this folder, with the program installed in the environment (`pip install -e <path to the program>`):

```bash
python -m pytest tests
```

See *Writing plugins* in the program's README for the plugin API.
