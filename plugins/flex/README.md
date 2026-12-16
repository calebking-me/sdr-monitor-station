# FLEX paging plugin for SDR Scanner

Finds FLEX pager transmissions: frame sync, speed (1600/3200/6400 bps) and the frame information
word. Page contents are not decoded yet.

- **Plugin id:** `flex` (version 0.9, by SDR Scanner; needs plugin API 3 or newer)
- **Works on:** FM channels; it reads the channel's FM discriminator output (48 kHz, before de-emphasis).

## Files

- `__init__.py`, `plugin.py` — the plugin (a Python package that imports only the public plugin API, `sdrscanner.plugins`).
- `tests/` — its tests (`conftest.py` makes the folder importable as `flex` whatever the folder is called).

## Developing it as a project of its own

This folder is self-contained, so it can be its own git repository. The program loads every folder in its `plugins/` folder (next to `run_scanner.bat`, or inside the Windows download), so the simplest set-up is to keep the repository there:

```bash
cd plugins
git clone <your repository URL> flex
```

Edit the code, then *Plugins → Plugins… → Reload* (or restart the program) to run the new version. Run its tests from the program's folder:

```bash
python -m pytest plugins/flex
```

or, from this folder, with the program installed in the environment (`pip install -e <path to the program>`):

```bash
python -m pytest tests
```

See *Writing plugins* in the program's README for the plugin API.
