"""Generate and verify cross-OS tool/provider counts in README.md and docs/TOOLS.md (R4.1).

Usage:
    uv run python scripts/gen_readme_counts.py          # update generated blocks
    uv run python scripts/gen_readme_counts.py --check  # exit 1 if out of sync
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dracula import tools
from dracula.config import PROVIDERS
from dracula.tools import registry

README_PATH = ROOT / "README.md"
TOOLS_DOC_PATH = ROOT / "docs" / "TOOLS.md"

_WINDOWS_ONLY_TOOLS = 1  # `night_light_toggle` is Win32-only in `src/dracula/tools/__init__.py`
_EXCLUDED_CDP_TOOLS = 7  # Legacy CDP Chrome tools explicitly documented in `docs/TOOLS.md`


def compute_counts() -> dict[str, int]:
    """Compute cross-OS tool & module counts from live registry state."""
    offered = len(registry.OFFERED)
    restricted = len(registry.RESTRICTED)
    registered_here = len(tools.REGISTRY)
    if sys.platform == "win32":
        registered_win = registered_here
        registered_posix = registered_here - _WINDOWS_ONLY_TOOLS
    else:
        registered_posix = registered_here
        registered_win = registered_here + _WINDOWS_ONLY_TOOLS
    modules = len([p for p in (ROOT / "src" / "dracula" / "tools").glob("*.py") if not p.name.startswith("__")])
    return {
        "offered": offered,
        "restricted": restricted,
        "excluded_cdp": _EXCLUDED_CDP_TOOLS,
        "registered_win": registered_win,
        "registered_posix": registered_posix,
        "dormant_win": registered_win - offered - restricted - _EXCLUDED_CDP_TOOLS,
        "dormant_posix": registered_posix - offered - restricted - _EXCLUDED_CDP_TOOLS,
        "modules": modules,
        "providers": len(PROVIDERS),
    }


def _replace_block(text: str, name: str, body: str) -> str:
    pattern = re.compile(
        rf"(<!-- BEGIN GENERATED:{re.escape(name)} -->\n).*?(<!-- END GENERATED:{re.escape(name)} -->)",
        re.DOTALL,
    )
    if not pattern.search(text):
        raise ValueError(f"missing generated block marker {name!r}")
    return pattern.sub(rf"\g<1>{body}\n\g<2>", text, count=1)


def render_readme(text: str, c: dict[str, int]) -> str:
    tagline = (
        f"  English &amp; Hindi (+ Marathi/Bhojpuri beta) · {c['offered']} allowlisted tools "
        f"({c['registered_win']} Windows / {c['registered_posix']} Linux &amp; macOS registered) · Task-Contract Gated"
    )
    badge = (
        f'  <img src="https://img.shields.io/badge/allowlisted_tools-{c["offered"]}-green" '
        f'alt="{c["offered"]} Allowlisted Tools"/>'
    )
    section_hdr = (
        f"### Computer Control ({c['offered']} Allowlisted / "
        f"{c['registered_win']} Windows, {c['registered_posix']} Linux Registered Tools across {c['modules']} modules)"
    )
    arch_lines = (
        f"|   |-- Provider Router ({c['providers']} providers, health tracking, fallback)\n"
        "|   |-- Policy Engine (tier enforcement, taint tracking)\n"
        "|   |-- Fast-Path Intent Matcher (instant commands)\n"
        f"|   |-- Tool Registry ({c['offered']} allowlisted / {c['registered_win']} Windows, "
        f"{c['registered_posix']} Linux registered across {c['modules']} modules, pydantic validation)"
    )
    struct_line = (
        f"|   |-- tools/            # {c['offered']} allowlisted tools "
        f"({c['registered_win']} Windows / {c['registered_posix']} Linux registered across {c['modules']} modules)"
    )
    out = _replace_block(text, "README_TAGLINE", tagline)
    out = _replace_block(out, "README_BADGE", badge)
    out = _replace_block(out, "README_TOOLS_HEADER", section_hdr)
    out = _replace_block(out, "README_ARCH_COUNTS", arch_lines)
    out = _replace_block(out, "README_STRUCT_COUNTS", struct_line)
    return out


def render_tools_doc(text: str, c: dict[str, int]) -> str:
    summary = "\n".join(
        [
            f"- **Total registered tools in `REGISTRY`:** {c['registered_win']} on Windows / {c['registered_posix']} on Linux & macOS (`night_light_toggle` is Windows-only)",
            f"- **Default offered tools (`OFFERED`):** {c['offered']}",
            f"- **Restricted tools (`RESTRICTED`, contract skill grant required):** {c['restricted']}",
            f"- **Explicitly excluded legacy Chrome CDP tools:** {c['excluded_cdp']}",
            f"- **Dormant / unoffered tools in `REGISTRY` (unresolvable at runtime):** {c['dormant_win']} on Windows / {c['dormant_posix']} on Linux & macOS",
        ]
    )
    return _replace_block(text, "TOOLS_SUMMARY", summary)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate/check README.md and docs/TOOLS.md tool counts")
    parser.add_argument("--check", action="store_true", help="Exit 1 if generated blocks drift")
    args = parser.parse_args(argv)

    counts = compute_counts()
    readme_orig = README_PATH.read_text(encoding="utf-8")
    tools_orig = TOOLS_DOC_PATH.read_text(encoding="utf-8")
    readme_new = render_readme(readme_orig, counts)
    tools_new = render_tools_doc(tools_orig, counts)

    if args.check:
        diffs: list[str] = []
        if readme_new != readme_orig:
            diffs.append("README.md")
        if tools_new != tools_orig:
            diffs.append("docs/TOOLS.md")
        if diffs:
            print(f"gen_readme_counts --check FAILED: stale counts in {', '.join(diffs)}", file=sys.stderr)
            return 1
        print(
            f"gen_readme_counts OK: {counts['offered']} offered / "
            f"{counts['registered_win']} Win, {counts['registered_posix']} POSIX registered"
        )
        return 0

    if readme_new != readme_orig:
        README_PATH.write_text(readme_new, encoding="utf-8")
    if tools_new != tools_orig:
        TOOLS_DOC_PATH.write_text(tools_new, encoding="utf-8")
    print(f"Updated generated counts ({counts})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
