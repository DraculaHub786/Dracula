# path: placefiles.py
"""Place files whose name the editor truncated, using a marker inside the file itself.

**The problem this solves.** The editor's write tool in this workspace truncates a filename at the
first `_`, `-` or `/`: `field_guard.js` is saved as `field`, `STAGE4-REMAINING.md` as `ST`,
`extension_key.py` as `extension`. The *content* is written correctly - only the name is wrong. So a
file cannot be trusted to be where it was asked to go, but it can be trusted to say where it belongs.

**The convention.** The first line of a file may declare its real path:

    // path: extension/field_guard.js     (JavaScript, CSS)
    # path: scripts/extension_key.py      (Python, shell, YAML)
    <!-- path: docs/NOTES.md -->          (Markdown, HTML)

`placefiles.py` reads that marker and moves the file to the declared path. No marker, no move - so
this cannot touch anything that did not opt in.

**Why a marker and not a hard-coded rename table.** A table is a second place to keep in step with
the files, and it silently rots: add a file, forget the table, and the tool reports success while
leaving the file stranded. The marker travels with the content, so it cannot disagree with it.

Usage:
    python placefiles.py            # move every marked file into place, print what happened
    python placefiles.py --check    # move nothing; exit 1 if any file is out of place
    python placefiles.py --list     # show what would move, and to where
"""

from __future__ import annotations

import argparse
import filecmp
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent

# `// path: x`, `# path: x`, and `<!-- path: x -->` all reduce to "the token after `path:`".
# The token stops at whitespace or `>`, so a trailing `-->` needs no special case.
MARKER = re.compile(r"^\s*(?://|#|<!--)\s*path:\s*([^\s>]+)", re.IGNORECASE)

# Markers are content, and content is untrusted: a file that arrived from somewhere else must not be
# able to write outside the repo or into a dependency tree.
FORBIDDEN_PARTS = {".git", "node_modules", ".venv", "JARVIS-master", "py-gpt-master"}

# The only suffixes that cannot carry a comment, so their marker must be removed as they are placed.
COMMENTLESS = {".json"}


def declared_path(file: Path) -> Path | None:
    """The path a file declares for itself, or None if it declares nothing."""
    try:
        with file.open(encoding="utf-8", errors="replace") as handle:
            first = handle.readline()
    except OSError:
        return None
    match = MARKER.match(first)
    if not match:
        return None
    target = (ROOT / match.group(1)).resolve()
    if ROOT not in target.parents or FORBIDDEN_PARTS & set(target.parts):
        raise SystemExit(f"refusing {file.name}: {match.group(1)} escapes the repo")
    return target


def candidates() -> list[tuple[Path, Path]]:
    """Every top-level file that declares a path different from where it currently sits."""
    found = []
    for file in sorted(ROOT.iterdir()):
        if not file.is_file():
            continue
        target = declared_path(file)
        if target is not None and target != file:
            found.append((file, target))
    return found


def strip_marker(text: str) -> str:
    """Remove a leading marker line. Only called for formats that cannot hold a comment."""
    first, _, rest = text.partition("\n")
    return rest if MARKER.match(first) else text


def place(source: Path, target: Path) -> str:
    """Move `source` to `target`, reporting whether it created or replaced the file."""
    target.parent.mkdir(parents=True, exist_ok=True)
    verb = "replaced" if target.exists() else "created"

    if target.suffix.lower() in COMMENTLESS:
        # JSON cannot hold the marker, so the file is rewritten without it rather than moved.
        body = strip_marker(source.read_text(encoding="utf-8"))
        if target.exists() and body == target.read_text(encoding="utf-8"):
            source.unlink()
            return f"already correct, removed stray {source.name}"
        target.write_text(body, encoding="utf-8")
        source.unlink()
        return verb

    if target.exists() and filecmp.cmp(source, target, shallow=False):
        source.unlink()
        return f"already correct, removed stray {source.name}"
    shutil.move(str(source), str(target))
    return verb


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="move nothing; fail if anything is out of place")
    parser.add_argument("--list", action="store_true", help="show the moves without doing them")
    args = parser.parse_args(argv)

    pending = candidates()

    if args.check or args.list:
        if not pending:
            print("every marked file is in place")
            return 0
        for source, target in pending:
            print(f"{source.name} -> {target.relative_to(ROOT).as_posix()}")
        return 1 if args.check else 0

    if not pending:
        print("every marked file is in place")
        return 0
    for source, target in pending:
        outcome = place(source, target)
        print(f"{source.name} -> {target.relative_to(ROOT).as_posix()}: {outcome}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
