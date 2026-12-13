"""Audit remaining `jarvis` identifiers across code, UI, and scripts (C0.9 / C1)."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCAN_DIRS = ("src", "ui/src", "scripts")
EXTENSIONS = {".py", ".ts", ".tsx", ".css", ".html", ".json"}
PATTERN = re.compile(r"\bjarvis\b", re.IGNORECASE)


def find_hits(root: Path = ROOT) -> list[tuple[str, int, str]]:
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
                    hits.append((path.relative_to(root).as_posix(), idx, line.strip()[:120]))
    return hits


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check remaining jarvis identifiers")
    parser.add_argument("--strict", action="store_true", help="Exit 1 if any matches remain")
    args = parser.parse_args(argv)
    hits = find_hits()
    print(f"check_no_jarvis: {len(hits)} occurrences across {len({h[0] for h in hits})} files")
    for rel, line_no, text in hits[:25]:
        print(f"  {rel}:{line_no}: {text}")
    if len(hits) > 25:
        print(f"  ... ({len(hits) - 25} more)")
    return 1 if (args.strict and hits) else 0


if __name__ == "__main__":
    sys.exit(main())
