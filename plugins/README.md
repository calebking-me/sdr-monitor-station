# Plugins folder

SDR Scanner loads decoder/feature plugins from here, in addition to the
per-user plugin folder (*Plugins → Open plugin folder*) and any folders listed
in the `SDRSCANNER_PLUGIN_PATH` environment variable.

Because this folder sits next to the program, it is the convenient place to keep
third-party plugins that you track as **separate git repositories**: each plugin
is either a single `.py` file or a folder (a Python package with an
`__init__.py`), so you can simply

```bash
cd plugins
git clone https://example.com/you/sdrscanner-myplugin.git myplugin
```

and restart the scanner. The folder name has no meaning to the program; the
plugin's `id` (inside the code) is what must be unique.

## What gets loaded

- `*.py` files directly in a plugin folder.
- Sub-folders that contain an `__init__.py` (a Python package). Folders whose
  name starts with `.` or `_` are skipped.
- This `README.md` and any other non-Python files are ignored.

A plugin should import only from `sdrscanner.plugins` (the stable plugin API),
which lets it be developed and distributed on its own. See the **Writing
plugins** section of the main `README.md`, and the built-in plugins under
`sdrscanner/plugins/builtin/` for complete examples.

> Plugins run with the same privileges as the program itself. Only add plugins
> you trust.
