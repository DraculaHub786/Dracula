# path: tmp_ins.py
"""Insert the T5.2 record into STATUS.md, verifying before and after.

Written as a file rather than an inline command because the anchor contains an em dash, and passing
that through this shell's quoting silently mangled it - the first attempt committed nothing while
appearing to succeed. This version asserts the result instead of trusting the exit code.
"""

from __future__ import annotations

from pathlib import Path

STATUS = Path("STATUS.md")
RECORD = Path("scripts/t52_record.md")

# Matched by prefix, not by the whole line: the parenthetical plan IDs are not the stable part.
ANCHOR_PREFIX = "## Stage 5"
MARKER = "### T5.2 — the native host"


def main() -> int:
    text = STATUS.read_text(encoding="utf-8")
    if MARKER in text:
        print("already recorded; nothing to do")
        return 0
    if not RECORD.is_file():
        print(f"missing {RECORD}")
        return 1

    lines = text.splitlines(keepends=True)
    index = next((i for i, line in enumerate(lines) if line.startswith(ANCHOR_PREFIX)), None)
    if index is None:
        print("no Stage 5 heading to insert before")
        return 1

    record = RECORD.read_text(encoding="utf-8").strip() + "\n\n"
    lines.insert(index, record)
    STATUS.write_text("".join(lines), encoding="utf-8")

    after = STATUS.read_text(encoding="utf-8")
    assert MARKER in after, "insertion did not take"
    print(f"inserted before line {index + 1}: {lines[index].strip()[:60]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
