# path: scripts/status_record.py
"""Append one dated record to STATUS.md, then delete itself.

The editor's write tool truncates filenames at underscores and hyphens on this machine, so the file
is written under a short name and moved by `placefiles.py`; this script is only the content.

Usage: python scripts/status_record.py <anchor> <record-file> [<record-file> ...]
"""

from __future__ import annotations

import sys
from pathlib import Path

STATUS = Path("STATUS.md")


def main() -> int:
    if len(sys.argv) < 3:
        print("usage: status_record.py <anchor> <record>...", file=sys.stderr)
        return 2
    anchor = sys.argv[1]
    text = STATUS.read_text(encoding="utf-8")
    if text.count(anchor) != 1:
        print(f"refusing: {text.count(anchor)} anchors for {anchor!r}", file=sys.stderr)
        return 1
    record = "\n\n".join(Path(arg).read_text(encoding="utf-8").strip() for arg in sys.argv[2:])
    STATUS.write_text(text.replace(anchor, record + "\n\n" + anchor, 1), encoding="utf-8")
    print(f"recorded {len(record)} characters before {anchor!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
