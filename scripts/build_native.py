"""Build the optional Rust native accelerator into `src/dracula/core/_native/`.

Usage:
    uv run python scripts/build_native.py              # fail if cargo fails
    uv run python scripts/build_native.py --optional   # warn & continue if cargo is absent
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CRATE_DIR = ROOT / "native" / "dracula_accel"
DEST_DIR = ROOT / "src" / "dracula" / "core" / "_native"


def native_filename() -> str:
    if sys.platform == "win32":
        return "dracula_accel.dll"
    if sys.platform == "darwin":
        return "libdracula_accel.dylib"
    return "libdracula_accel.so"


def build_native(*, optional: bool = False) -> Path | None:
    cargo = shutil.which("cargo")
    if not cargo:
        msg = "cargo not found; skipping Rust accelerator build (pure-Python fallback stays active)"
        if optional:
            print(msg)
            return None
        raise SystemExit(msg)

    subprocess.run([cargo, "build", "--release"], cwd=CRATE_DIR, check=True)
    lib_name = native_filename()
    built = CRATE_DIR / "target" / "release" / lib_name
    if not built.is_file():
        raise FileNotFoundError(f"Expected built library at {built}")
    DEST_DIR.mkdir(parents=True, exist_ok=True)
    dest = DEST_DIR / lib_name
    shutil.copy2(built, dest)
    print(f"Built native accelerator: {dest}")
    return dest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build Dracula Rust native accelerator")
    parser.add_argument("--optional", action="store_true", help="Exit 0 cleanly if Cargo is not installed")
    args = parser.parse_args(argv)
    build_native(optional=args.optional)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
