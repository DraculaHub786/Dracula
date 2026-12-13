"""Generate `requirements.txt` from `pyproject.toml` (C0.2)."""

from __future__ import annotations

import argparse
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYPROJECT = ROOT / "pyproject.toml"
OUTPUT = ROOT / "requirements.txt"


def render_requirements(pyproject_path: Path = PYPROJECT) -> str:
    data = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
    project = data["project"]
    deps = list(project.get("dependencies") or [])
    extras = dict(project.get("optional-dependencies") or {})

    lines = [
        "# Generated from pyproject.toml by scripts/gen_requirements.py — DO NOT EDIT BY HAND.",
        "# Recommended install via uv: `uv sync --locked`",
        "# Or via pip: `pip install -r requirements.txt`",
        "",
        *deps,
        "",
        "# Optional extras (install via `uv sync --extra <name>` or `uv sync --extra all`):",
    ]
    for name, items in extras.items():
        if name == "all":
            continue
        lines.append(f"# [{name}]")
        for item in items:
            lines.append(f"# {item}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate or verify requirements.txt from pyproject.toml")
    parser.add_argument("--check", action="store_true", help="Exit non-zero if requirements.txt is out of date")
    args = parser.parse_args(argv)

    rendered = render_requirements()
    if args.check:
        current = OUTPUT.read_text(encoding="utf-8") if OUTPUT.is_file() else ""
        if current != rendered:
            print("requirements.txt is out of sync with pyproject.toml. Run: uv run python scripts/gen_requirements.py")
            return 1
        print("requirements.txt matches pyproject.toml.")
        return 0

    OUTPUT.write_text(rendered, encoding="utf-8", newline="\n")
    print(f"Wrote {OUTPUT.relative_to(ROOT)} from pyproject.toml ({len(rendered.splitlines())} lines).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
