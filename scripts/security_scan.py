"""Repository secret, gitignore, and safety-default scanner (Phase C8.2 / C8.3)."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

REQUIRED_GITIGNORE = (".env", "*.db", "*.sqlite", "vault.enc")
FORBIDDEN_SUFFIXES = (".db", ".sqlite", ".sqlite3", ".pem", ".key", ".p12")
FORBIDDEN_NAMES = {".env", "vault.enc"}

# Deliberately constructed fake secret literals in redaction / detection tests.
ALLOWED_TEST_FILES = frozenset({
    "tests/dracula/test_phase_c0.py",
    "tests/test_policy.py",
    "ui/src/hud.test.ts",
})

SECRET_PATTERN = re.compile(
    r"(AIza[0-9A-Za-z_-]{35}|"
    r"sk-[A-Za-z0-9]{20,}|"
    r"sk-ant-[A-Za-z0-9_-]{20,}|"
    r"ghp_[A-Za-z0-9]{30,}|"
    r"AKIA[0-9A-Z]{16}|"
    r"-----BEGIN (?:RSA|EC|OPENSSH|PRIVATE) KEY-----)"
)

BINARY_SUFFIXES = frozenset({
    ".png", ".ico", ".svg", ".jpg", ".jpeg", ".webp",
    ".woff", ".woff2", ".wav", ".ogg", ".onnx", ".zip",
})


def scan_repo(root: Path = ROOT) -> list[str]:
    problems: list[str] = []

    gi_path = root / ".gitignore"
    gi_text = gi_path.read_text(encoding="utf-8") if gi_path.is_file() else ""
    for req in REQUIRED_GITIGNORE:
        if req not in gi_text:
            problems.append(f".gitignore missing required entry: {req}")

    tracked = subprocess.check_output(
        ["git", "ls-files"], cwd=root, text=True, encoding="utf-8", errors="replace"
    ).splitlines()

    for rel in tracked:
        norm = rel.replace("\\", "/")
        p = root / norm
        if p.name in FORBIDDEN_NAMES or p.suffix.lower() in FORBIDDEN_SUFFIXES:
            problems.append(f"Forbidden tracked file: {norm}")
            continue
        if norm in ALLOWED_TEST_FILES or p.suffix.lower() in BINARY_SUFFIXES or not p.is_file():
            continue
        text = p.read_text(encoding="utf-8", errors="ignore")
        for lineno, line in enumerate(text.splitlines(), 1):
            if "# secret-scan-ok" in line:
                continue
            if SECRET_PATTERN.search(line):
                problems.append(f"Potential secret literal in {norm}:{lineno}")

    history_env = subprocess.check_output(
        ["git", "log", "--all", "--oneline", "--", ".env"], cwd=root, text=True, encoding="utf-8"
    ).strip()
    if history_env:
        problems.append("Git history contains committed .env entries")

    from dracula.config import DEFAULT_SETTINGS

    if (DEFAULT_SETTINGS.get("advanced") or {}).get("self_repair") is not False:
        problems.append("DEC-017 violated: DEFAULT_SETTINGS['advanced']['self_repair'] must be False")

    return problems


def main() -> int:
    issues = scan_repo()
    if issues:
        for item in issues:
            print(f"SECURITY SCAN FAIL: {item}", file=sys.stderr)
        return 1
    print("security_scan: 0 secret leaks, gitignore ok, git history clean, DEC-017 enforced")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
