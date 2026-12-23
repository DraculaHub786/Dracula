"""Tests for the persistent Rust <-> Python JSON-lines tool bridge (`dracula.rust_bridge`)."""

from __future__ import annotations

import json
import subprocess
import sys

from dracula.tools import OFFERED


def _run_bridge(commands: list[dict]) -> list[dict]:
    payload = "\n".join(json.dumps(c) for c in commands) + "\n"
    proc = subprocess.run(
        [sys.executable, "-m", "dracula.rust_bridge"],
        input=payload,
        text=True,
        capture_output=True,
        timeout=30,
        encoding="utf-8",
        check=True,
    )
    return [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]


def test_bridge_ping_list_allowlist_and_shutdown() -> None:
    responses = _run_bridge([
        {"id": "1", "op": "ping"},
        {"id": "2", "op": "list_tools"},
        {"id": "3", "op": "call", "tool": "chrome_run_js", "args": {"js": "alert(1)"}},
        {"id": "4", "op": "call", "tool": "shell_run", "args": {"command": "echo hi"}},
        {"id": "5", "op": "call", "tool": "system_status", "args": {}},
        {"id": "6", "op": "shutdown"},
    ])
    by_id = {r["id"]: r for r in responses}
    assert by_id["1"]["ok"] is True
    assert by_id["1"]["runtime"] == "python"
    assert by_id["1"]["offered"] == len(OFFERED)

    assert by_id["2"]["ok"] is True
    names = {t["name"] for t in by_id["2"]["tools"]}
    assert names == OFFERED

    # Excluded CDP tool and ungranted restricted tool MUST be refused.
    assert by_id["3"]["ok"] is False
    assert "allowlist" in by_id["3"]["error"]
    assert by_id["4"]["ok"] is False
    assert "allowlist" in by_id["4"]["error"]

    # Real offered read tool succeeds with structured data.
    assert by_id["5"]["ok"] is True
    assert isinstance(by_id["5"]["result"], dict)
    assert by_id["6"]["ok"] is True
