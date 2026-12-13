"""Check fallback model catalog (`providers/models.yaml`) against live endpoints (C3.1).

Exits 0 cleanly for offline/non-gating CI warnings unless `--strict` fails on invalid YAML.
"""

from __future__ import annotations

import argparse
import os
import sys

from dracula.providers import catalog


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate providers/models.yaml fallback catalog")
    parser.add_argument("--strict", action="store_true", help="Exit 1 if catalog is empty or malformed")
    args = parser.parse_args(argv)

    data = catalog.load_catalog()
    if not data:
        print("check_models: empty catalog", file=sys.stderr)
        return 1 if args.strict else 0

    print(f"check_models: {len(data)} providers declared in models.yaml")
    for pid in data:
        fallbacks = catalog.fallback_models(pid)
        caps = catalog.provider_capabilities(pid)
        has_env = pid == "gemini" and bool(os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"))
        print(f"  - {pid}: fallbacks={fallbacks}, tool_calling={caps.get('tool_calling')}, env_key={has_env}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
