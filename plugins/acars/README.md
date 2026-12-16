# ACARS plugin for SDR Scanner

Decodes ACARS aircraft data-link messages (ARINC 618: 2400 bit/s MSK on AM, e.g. 131.550 and 131.725
MHz): aircraft registration, flight, label and text, checked with the block's CRC and corrected for
up to two bit errors.

- **Plugin id:** `acars` (version 1.0, by SDR Scanner; needs plugin API 2 or newer)
- **Works on:** AM channels; it reads the channel's demodulated audio (48 kHz).

## Settings

Change them in *Plugins → Plugins… → Settings…*. They are kept per user (never in a shared profile).

| Setting | Default | What it does |
|---|---|---|
| Blocks that fail the CRC | Hide | A block whose CRC is wrong even after correcting two bit errors |
| Hide blocks without text | off | Acknowledgements, link tests and other blocks that carry no message text |
| Hide these labels | (empty) | Comma-separated labels, e.g. SQ, _d (squitters and general responses) |
| Only these aircraft / flights | (empty) | Comma-separated registrations or flight ids, * as a wildcard (e.g. N123*, BA*); blank shows all |
| Collapse repeats within (s) | 30 | The same block heard again within this time (a retransmission) updates its row |
| Alert on aircraft / flights | (empty) | Comma-separated registrations or flight ids, * as a wildcard |
| Alert on words in the text | (empty) | Comma-separated words or phrases (not case-sensitive) |
| Log to CSV | off | — |
| CSV folder (blank: the plugin's data folder) | (empty) | — |
| Wrap long text in the table | on | Long messages wrap onto several lines instead of being cut off at the column edge |

## Files

- `__init__.py`, `code.py`, `framer.py`, `modem.py`, `plugin.py` — the plugin (a Python package that imports only the public plugin API, `sdrscanner.plugins`).
- `tests/` — its tests (`conftest.py` makes the folder importable as `acars` whatever the folder is called).

## Developing it as a project of its own

This folder is self-contained, so it can be its own git repository. The program loads every folder in its `plugins/` folder (next to `run_scanner.bat`, or inside the Windows download), so the simplest set-up is to keep the repository there:

```bash
cd plugins
git clone <your repository URL> acars
```

Edit the code, then *Plugins → Plugins… → Reload* (or restart the program) to run the new version. Run its tests from the program's folder:

```bash
python -m pytest plugins/acars
```

or, from this folder, with the program installed in the environment (`pip install -e <path to the program>`):

```bash
python -m pytest tests
```

See *Writing plugins* in the program's README for the plugin API.
