# ATIS plugin for SDR Scanner

Decodes ATIS transmitter-identification bursts (10-digit identity, ITU-R M.493 / ETSI EN 300 698-1)
on inland-waterway and marine VHF channels.

- **Plugin id:** `atis` (version 1.0, by SDR Scanner; needs plugin API 2 or newer)
- **Works on:** FM channels; it reads the channel's FM discriminator output (48 kHz, before de-emphasis).

## Settings

Change them in *Plugins → Plugins… → Settings…*. They are kept per user (never in a shared profile).

| Setting | Default | What it does |
|---|---|---|
| Uncertain telegrams | Show (digits underlined) | A telegram whose error check did not match is shown with its doubtful digits underlined |
| Collapse repeats within (s) | 30 | The same identity heard again within this time updates its row instead of adding one |
| Only these MIDs | (empty) | Comma-separated 3-digit MIDs or ranges (e.g. 211, 244-246); blank shows all |
| Log to CSV | off | — |
| CSV folder (blank: the plugin's data folder) | (empty) | — |

## Files

- `__init__.py`, `code.py`, `framer.py`, `plugin.py`, `receiver.py`, `signal.py` — the plugin (a Python package that imports only the public plugin API, `sdrscanner.plugins`).
- `tests/` — its tests (`conftest.py` makes the folder importable as `atis` whatever the folder is called).

## Developing it as a project of its own

This folder is self-contained, so it can be its own git repository. The program loads every folder in its `plugins/` folder (next to `run_scanner.bat`, or inside the Windows download), so the simplest set-up is to keep the repository there:

```bash
cd plugins
git clone <your repository URL> atis
```

Edit the code, then *Plugins → Plugins… → Reload* (or restart the program) to run the new version. Run its tests from the program's folder:

```bash
python -m pytest plugins/atis
```

or, from this folder, with the program installed in the environment (`pip install -e <path to the program>`):

```bash
python -m pytest tests
```

See *Writing plugins* in the program's README for the plugin API.
