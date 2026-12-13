#!/usr/bin/env bash
# Build dist/SDRScanner-<version>-x86_64.AppImage from the PyInstaller one-folder build.
#   packaging/build_appimage.sh [python]
set -euo pipefail
PY="${1:-python3}"
cd "$(dirname "$0")/.."
VERSION="$("$PY" -c 'import sdrscanner; print(sdrscanner.__version__)')"
"$PY" -m PyInstaller packaging/sdrscanner.spec --noconfirm
APPDIR=dist/AppDir
rm -rf "$APPDIR"
mkdir -p "$APPDIR/usr/bin"
cp -a dist/SDRScanner/. "$APPDIR/usr/bin/"
cp packaging/linux/sdrscanner.desktop "$APPDIR/sdrscanner.desktop"
cp sdrscanner/gui/icon.png "$APPDIR/sdrscanner.png"
cat > "$APPDIR/AppRun" <<'RUN'
#!/bin/sh
HERE="$(dirname "$(readlink -f "$0")")"
exec "$HERE/usr/bin/SDRScanner" "$@"
RUN
chmod +x "$APPDIR/AppRun"
TOOL="${APPIMAGETOOL:-appimagetool}"
ARCH=x86_64 "$TOOL" --appimage-extract-and-run "$APPDIR" "dist/SDRScanner-$VERSION-x86_64.AppImage"
"dist/SDRScanner/SDRScanner" --self-test dist/selftest-linux.txt || { cat dist/selftest-linux.txt; exit 1; }
