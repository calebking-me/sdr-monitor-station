# Plugins folder

The plugins that come with SDR Scanner live here, **one folder each**
(`p25/`, `pocsag/`, `dmr/`, …). Each folder is a self-contained project:

- the plugin itself, a Python package (`__init__.py` and its modules) that
  imports nothing of the program but the public plugin API
  (`sdrscanner.plugins`);
- its own `README.md` (what it does, its settings, how to develop it);
- its own `tests/` (`python -m pytest plugins/<name>` runs them).

So each plugin can be **its own git repository**: keep (or clone) the repository
as a folder here, and the program loads it:

```bash
cd plugins
git clone https://example.com/you/sdrscanner-p25.git p25
```

The folder name has no meaning to the program; the plugin's `id` (inside the
code) is what must be unique.

## What gets loaded

- Sub-folders that contain an `__init__.py` (a Python package). Folders whose
  name starts with `.` or `_` are skipped, and so is each plugin's `tests/`.
- `*.py` files directly in this folder.
- This `README.md` and any other non-Python files are ignored.

Plugins in this folder are part of the program: they are on by default. Your
own plugins can also go in the per-user plugin folder (*Plugins → Open plugin
folder*) or any folder listed in the `SDRSCANNER_PLUGIN_PATH` environment
variable; those start turned off. After editing a plugin, *Plugins → Plugins…
→ Reload* runs the new version without restarting.

The Windows download ships these plugins in `_internal\plugins\` inside the
program's folder.

See the **Writing plugins** section of the main `README.md`.

> Plugins run with the same privileges as the program itself. Only add plugins
> you trust.
