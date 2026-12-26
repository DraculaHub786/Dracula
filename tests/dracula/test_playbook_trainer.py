"""Tests for safe sandbox multi-step playbook training and Rust bridge TTS/playbook ops."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from dracula.core.playbook_trainer import (
    PlaybookStep,
    PlaybookStore,
    protected_file_hashes,
    run_sandbox_training,
)


def test_sandbox_training_promotes_verified_chains_without_touching_src(tmp_path: Path) -> None:
    before = protected_file_hashes()
    store_path = tmp_path / "playbooks.json"
    store = PlaybookStore(store_path)

    report = run_sandbox_training(store)

    assert report.total == 8
    assert report.failed == 0
    assert report.passed == 8
    assert report.retries_recovered >= 2
    assert report.promoted_playbooks == 8
    assert report.protected_unchanged is True
    assert protected_file_hashes() == before
    assert store_path.is_file()

    hints = store.format_prompt_hints("search lyrics and paste into notepad")
    assert "web_open -> web_fetch" in hints
    assert "apps_open" in hints


def test_playbook_store_refuses_writes_inside_src() -> None:
    src_target = Path(__file__).resolve().parents[2] / "src" / "dracula" / "evil_playbooks.json"
    with pytest.raises(PermissionError):
        PlaybookStore(src_target)


def test_playbook_store_redacts_secrets_and_demotes_failures(tmp_path: Path) -> None:
    store = PlaybookStore(tmp_path / "pb.json")
    pb = store.upsert(
        playbook_id="secret_check",
        title="Call API with nvapi-abcdefghijklmnopqrstuvwxyz012345",
        keywords=["api", "nvapi-abcdefghijklmnopqrstuvwxyz012345"],
        steps=[PlaybookStep(tool="system_status", note="token=sk-1234567890abcdefghijklmnop")],
        passed=True,
    )
    assert pb.promoted is True
    raw = (tmp_path / "pb.json").read_text(encoding="utf-8")
    assert "nvapi-abcdefghijklmnopqrstuvwxyz012345" not in raw
    assert "sk-1234567890abcdefghijklmnop" not in raw

    failed = store.upsert(
        playbook_id="secret_check",
        title="Call API",
        keywords=["api"],
        steps=[PlaybookStep(tool="system_status")],
        passed=False,
    )
    assert failed.promoted is False
    assert store.match_hints("api") == []


def test_record_verified_trace_requires_at_least_two_tools(tmp_path: Path) -> None:
    store = PlaybookStore(tmp_path / "pb.json")
    assert store.record_verified_trace("check status", ["system_status"]) is None
    pb = store.record_verified_trace("open notepad and write summary", ["apps_open", "ui_type", "files_write"])
    assert pb is not None and pb.promoted is True
    assert "apps_open -> ui_type -> files_write" in store.format_prompt_hints("notepad summary")


def test_rust_bridge_playbook_and_stop_speech_ops() -> None:
    reqs = [
        {"id": "1", "op": "playbook_hints", "query": "search notepad paste", "limit": 2},
        {"id": "2", "op": "stop_speech"},
        {"id": "3", "op": "speech_status"},
        {"id": "4", "op": "list_voices"},
        {"id": "5", "op": "shutdown"},
    ]
    payload = "\n".join(json.dumps(r) for r in reqs) + "\n"
    proc = subprocess.run(
        [sys.executable, "-m", "dracula.rust_bridge"],
        input=payload,
        text=True,
        capture_output=True,
        timeout=20,
        check=True,
    )
    lines = [json.loads(line) for line in proc.stdout.strip().splitlines() if line.strip()]
    by_id = {row["id"]: row for row in lines}
    assert by_id["1"]["ok"] is True
    assert by_id["2"]["ok"] is True
    assert by_id["3"]["ok"] is True and isinstance(by_id["3"]["active"], bool)
    assert by_id["4"]["ok"] is True and isinstance(by_id["4"]["voices"], list)
    assert by_id["5"]["ok"] is True
