"""Audit remaining `jarvis` identifiers across code, UI, and scripts (C0.9 / C1)."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCAN_DIRS = ("src", "ui/src", "scripts", "android")
EXTENSIONS = {".py", ".ts", ".tsx", ".css", ".html", ".json", ".kt", ".kts", ".xml"}
PATTERN = re.compile(r"\bjarvis\b", re.IGNORECASE)
SHIM_MARKERS = ("legacy-migration-shim", "legacy-wake-compat")


def find_hits(root: Path = ROOT, *, include_shims: bool = False) -> list[tuple[str, int, str]]:
    hits: list[tuple[str, int, str]] = []
    for rel_dir in SCAN_DIRS:
        base = root / rel_dir
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*")):
            if not path.is_file() or path.suffix not in EXTENSIONS:
                continue
            if path.name == "check_no_jarvis.py":
                continue
            for idx, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                if PATTERN.search(line):
                    if not include_shims and any(marker in line for marker in SHIM_MARKERS):
                        continue
                    hits.append((path.relative_to(root).as_posix(), idx, line.strip()[:120]))
    return hits


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check remaining jarvis identifiers")
    parser.add_argument("--strict", action="store_true", help="Exit 1 if any non-shim matches remain")
    args = parser.parse_args(argv)
    all_hits = find_hits(include_shims=True)
    hits = find_hits(include_shims=False)
    shim_count = len(all_hits) - len(hits)
    print(f"check_no_jarvis: {len(hits)} non-shim occurrences across {len({h[0] for h in hits})} files ({shim_count} explicit migration shims)")
    for rel, line_no, text in hits[:25]:
        print(f"  {rel}:{line_no}: {text}")
    if len(hits) > 25:
        print(f"  ... ({len(hits) - 25} more)")
    return 1 if (args.strict and hits) else 0


if __name__ == "__main__":
    sys.exit(main())
