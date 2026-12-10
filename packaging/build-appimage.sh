#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

mkdir -p "$ROOT/node-runtime/bin"
if [[ ! -x "$ROOT/node-runtime/bin/node" ]] && command -v node >/dev/null 2>&1; then
  cp "$(command -v node)" "$ROOT/node-runtime/bin/node"
fi

PYTHON="${PYTHON:-$ROOT/.venv/bin/python}"
PYINSTALLER="${PYINSTALLER:-$ROOT/.venv/bin/pyinstaller}"
APPDIR="$ROOT/build/IcomShare.AppDir"
APPIMAGE_TOOL="$ROOT/build/appimagetool-x86_64.AppImage"
ARCH="x86_64"

"$PYINSTALLER" --clean --noconfirm icomshare.spec
rm -rf "$APPDIR"
mkdir -p "$APPDIR/usr/bin" "$APPDIR/usr/share/applications" "$APPDIR/usr/share/icons/hicolor/256x256/apps"
cp "$ROOT/dist/IcomShare" "$APPDIR/usr/bin/IcomShare"
cp "$ROOT/packaging/icomshare.desktop" "$APPDIR/usr/share/applications/icomshare.desktop"
cp "$ROOT/packaging/icomshare.desktop" "$APPDIR/icomshare.desktop"
cp "$ROOT/packaging/AppRun" "$APPDIR/AppRun"
chmod +x "$APPDIR/AppRun" "$APPDIR/usr/bin/IcomShare"

if [[ ! -f "$APPDIR/usr/share/icons/hicolor/256x256/apps/icomshare.png" ]]; then
  "$PYTHON" - "$APPDIR/usr/share/icons/hicolor/256x256/apps/icomshare.png" <<'PY'
import struct
import zlib
import sys

path = sys.argv[1]
width = height = 256
raw = b''.join(b'\0' + bytes((8, 11, 18, 255)) * width for _ in range(height))
# Minimal valid PNG placeholder; no external artwork is required by the application.
def chunk(kind, data):
    return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data) & 0xffffffff)
png = b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 6, 0, 0, 0)) + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b'')
open(path, 'wb').write(png)
PY
fi
cp "$APPDIR/usr/share/icons/hicolor/256x256/apps/icomshare.png" "$APPDIR/icomshare.png"

if [[ ! -x "$APPIMAGE_TOOL" ]]; then
  curl -fL --retry 3 -o "$APPIMAGE_TOOL" \
    "https://github.com/AppImage/AppImageKit/releases/download/continuous/appimagetool-${ARCH}.AppImage"
  chmod +x "$APPIMAGE_TOOL"
fi

mkdir -p "$ROOT/dist"
ARCH="$ARCH" "$APPIMAGE_TOOL" --appimage-extract-and-run "$APPDIR" "$ROOT/dist/IcomShare-${ARCH}.AppImage"
chmod +x "$ROOT/dist/IcomShare-${ARCH}.AppImage"
