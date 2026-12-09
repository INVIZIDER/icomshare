#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

PYTHON="${PYTHON:-$ROOT/.venv/bin/python}"
PYINSTALLER="${PYINSTALLER:-$ROOT/.venv/bin/pyinstaller}"
APPDIR="$ROOT/build/SoundShare.AppDir"
APPIMAGE_TOOL="$ROOT/build/appimagetool-x86_64.AppImage"
ARCH="x86_64"

"$PYINSTALLER" --clean --noconfirm soundshare.spec
rm -rf "$APPDIR"
mkdir -p "$APPDIR/usr/bin" "$APPDIR/usr/share/applications" "$APPDIR/usr/share/icons/hicolor/256x256/apps"
cp "$ROOT/dist/SoundShare" "$APPDIR/usr/bin/SoundShare"
cp "$ROOT/packaging/soundshare.desktop" "$APPDIR/usr/share/applications/soundshare.desktop"
cp "$ROOT/packaging/soundshare.desktop" "$APPDIR/soundshare.desktop"
cp "$ROOT/packaging/AppRun" "$APPDIR/AppRun"
chmod +x "$APPDIR/AppRun" "$APPDIR/usr/bin/SoundShare"

if [[ ! -f "$APPDIR/usr/share/icons/hicolor/256x256/apps/soundshare.png" ]]; then
  "$PYTHON" - "$APPDIR/usr/share/icons/hicolor/256x256/apps/soundshare.png" <<'PY'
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
cp "$APPDIR/usr/share/icons/hicolor/256x256/apps/soundshare.png" "$APPDIR/soundshare.png"

if [[ ! -x "$APPIMAGE_TOOL" ]]; then
  curl -fL --retry 3 -o "$APPIMAGE_TOOL" \
    "https://github.com/AppImage/AppImageKit/releases/download/continuous/appimagetool-${ARCH}.AppImage"
  chmod +x "$APPIMAGE_TOOL"
fi

mkdir -p "$ROOT/dist"
ARCH="$ARCH" "$APPIMAGE_TOOL" --appimage-extract-and-run "$APPDIR" "$ROOT/dist/SoundShare-${ARCH}.AppImage"
chmod +x "$ROOT/dist/SoundShare-${ARCH}.AppImage"
