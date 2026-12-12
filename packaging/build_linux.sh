#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

npm --prefix ui run build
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

echo "Built archive: $TARBALL"
