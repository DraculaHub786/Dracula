#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

pnpm --dir ui run build
uv run python scripts/build_native.py --optional
uv run pyinstaller --noconfirm --clean packaging/linux.spec

mkdir -p dist/releases
TARBALL="dist/releases/dracula-linux-x86_64.tar.gz"
tar -C dist -czf "$TARBALL" dracula

if [[ -n "${DRACULA_GPG_KEY:-}" ]]; then
    gpg --batch --yes --armor --detach-sign --local-user "$DRACULA_GPG_KEY" "$TARBALL"
    echo "Signed tarball: ${TARBALL}.asc"
else
    echo "Skipping GPG signature (set DRACULA_GPG_KEY to sign)."
fi

if command -v appimagetool >/dev/null 2>&1; then
    APPDIR="dist/Dracula.AppDir"
    rm -rf "$APPDIR"
    mkdir -p "$APPDIR/usr/bin" "$APPDIR/usr/share/applications" "$APPDIR/usr/share/icons/hicolor/256x256/apps"
    cp -a dist/dracula/* "$APPDIR/usr/bin/"
    cp packaging/dracula.desktop "$APPDIR/dracula.desktop"
    cp packaging/icons/dracula_icon_256.png "$APPDIR/dracula.png"
    cp packaging/icons/dracula_icon_256.png "$APPDIR/usr/share/icons/hicolor/256x256/apps/dracula.png"
    printf '#!/bin/sh\nexec "$(dirname "$0")/usr/bin/dracula" "$@"\n' > "$APPDIR/AppRun"
    chmod +x "$APPDIR/AppRun"
    APPIMAGE="dist/releases/Dracula-x86_64.AppImage"
    ARCH=x86_64 appimagetool "$APPDIR" "$APPIMAGE"
    echo "Built AppImage: $APPIMAGE"
else
    echo "appimagetool not found; produced tarball only (install appimagetool for AppImage output per DEC-020)."
fi

echo "Built archive: $TARBALL"
