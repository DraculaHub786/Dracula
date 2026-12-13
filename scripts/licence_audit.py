"""Dependency licence audit (T0.3 & C8.1).

Reads direct runtime dependencies from `pyproject.toml`, resolves their installed
`importlib.metadata` license fields cleanly, and with `--check` fails if any
runtime dependency declares an AGPL or incompatible non-LGPL GPL license.
"""

from __future__ import annotations

import importlib.metadata as md
import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

_DISALLOWED_RE = re.compile(r"\b(agpl|gplv?[23]?(?!.*lesser))\b", re.IGNORECASE)


def _dep_names() -> list[str]:
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    deps = list(data.get("project", {}).get("dependencies", []))
    out: list[str] = []
    for raw in deps:
        name = re.split(r"[><=!; \[]", raw, maxsplit=1)[0].strip()
        if name and name not in out:
            out.append(name)
    return out


def _read_licence(meta: md.PackageMetadata) -> str:
    expr = (meta.get("License-Expression") or "").strip()
    if expr:
        return expr
    raw_lic = (meta.get("License") or "").strip()
    if raw_lic:
        first = raw_lic.splitlines()[0].strip()
        if first and first.upper() != "UNKNOWN":
            return first[:60]
    classifiers = [c.split("::")[-1].strip() for c in (meta.get_all("Classifier") or []) if c.startswith("License")]
    if classifiers:
        return ", ".join(classifiers)
    return "(undeclared)"


def audit(check: bool = False) -> int:
    failures: list[str] = []
    for name in _dep_names():
        try:
            meta = md.metadata(name)
        except md.PackageNotFoundError:
            print(f"{name:22} | NOT INSTALLED")
            continue
        ver = meta.get("Version", "?")
        lic = _read_licence(meta)
        print(f"{name:22} | {ver:12} | {lic}")
        if "lgpl" not in lic.lower() and _DISALLOWED_RE.search(lic):
            failures.append(f"{name} ({lic})")
    if check and failures:
        print(f"DISALLOWED LICENCE(S): {', '.join(failures)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(audit(check="--check" in sys.argv[1:]))
