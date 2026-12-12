# path: tests/dracula/test_stage10_hardening.py
"""Stage 10 (T10.1-T10.5): skill sandbox, dep trim, encrypted learning DB, fuzzing, uninstall."""

from __future__ import annotations

import importlib.util
import random
import sqlite3
import tomllib
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from dracula import policy
from dracula.config import ROOT
from dracula.dracula import learning
from dracula.dracula.contract import build_contract
from dracula.dracula.draft_skills import approve_skill, draft_skill, execute_approved_skill
from dracula.dracula.gate import check as check_gate
from dracula.dracula.sandbox import run_sandboxed_skill


def test_t101_sandbox_kills_runaway_skill_and_blocks_unapproved(tmp_path: Path, monkeypatch) -> None:
    skills_dir = tmp_path / "skills_user"
    draft = draft_skill(
        skills_dir,
        name="Runaway Skill",
        description="Loops forever until killed.",
        triggers=["runaway"],
        code="import time\ndef run(payload):\n    while True:\n        time.sleep(0.05)\n",
        test_code="def test_stub(): assert True\n",
    )
    with pytest.raises(PermissionError, match="Unapproved"):
        run_sandboxed_skill(draft.directory, timeout_s=0.3)

    approve_skill(skills_dir, "Runaway Skill")
    res = execute_approved_skill(skills_dir, "Runaway Skill", timeout_s=0.25, max_memory_mb=128)
    assert res.ok is False
    assert res.timed_out is True
    assert res.killed is True
    assert res.duration_s < 4.0

    # Clean approved skill runs in isolated mode and must not inherit secret env vars.
    monkeypatch.setenv("JARVIS_KEY_OPENAI", "sk-secret-must-not-leak-to-skill")
    draft_skill(
        skills_dir,
        name="Echo Clean",
        description="Reads payload without host secrets.",
        triggers=["echo"],
        code="import os\ndef run(payload):\n    return {'x': payload.get('x'), 'has_secret': 'JARVIS_KEY_OPENAI' in os.environ}\n",
        test_code="def test_stub(): assert True\n",
    )
    approve_skill(skills_dir, "Echo Clean")
    ok_res = execute_approved_skill(skills_dir, "Echo Clean", {"x": 42}, timeout_s=5.0)
    assert ok_res.ok is True
    assert ok_res.timed_out is False
    assert ok_res.output == {"x": 42, "has_secret": False}


def test_t102_heavy_optional_deps_moved_to_extras() -> None:
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    core_deps = "\n".join(data["project"]["dependencies"])
    for optional_pkg in ("openwakeword", "easyocr", "nvidia-riva-client", "python-telegram-bot"):
        assert optional_pkg not in core_deps
    assert "cryptography" in core_deps
    extras = data["project"]["optional-dependencies"]
    assert set(extras) >= {"wake", "ocr", "cloud-speech", "telegram", "all"}


def test_t103_learned_store_encrypts_fields_on_disk(tmp_path: Path, monkeypatch) -> None:
    stored_keys: dict[str, str] = {}
    monkeypatch.setattr(learning.secrets, "get_key", lambda name: stored_keys.get(name))
    monkeypatch.setattr(learning.secrets, "set_key", lambda name, val: stored_keys.__setitem__(name, val))

    db_path = tmp_path / "learned.db"
    secret_key = "favorite medical portal"
    secret_val = "https://private-example-hospital.invalid/patient-chart"

    store = learning.LearnedStore(db_path)
    try:
        item = store.propose("alias", secret_key, secret_val)
        store.approve(item.id)
        assert store.list_items(status="approved")[0].value == secret_val
        assert store.forget(secret_key) == 1
        assert store.list_items() == []

        item2 = store.propose("preference", secret_key, secret_val)
        store.approve(item2.id)
    finally:
        store.close()

    assert learning.LEARNING_KEY_NAME in stored_keys

    # Raw SQLite bytes on disk must contain ZERO plaintext key or value.
    raw_bytes = db_path.read_bytes()
    assert secret_key.encode("utf-8") not in raw_bytes
    assert secret_val.encode("utf-8") not in raw_bytes

    con = sqlite3.connect(db_path)
    try:
        row = con.execute("SELECT key, value FROM learned_items").fetchone()
    finally:
        con.close()
    assert row is not None
    assert str(row[0]).startswith("enc:") and secret_key not in str(row[0])
    assert str(row[1]).startswith("enc:") and secret_val not in str(row[1])

    # Wrong key fails loudly rather than silently returning corrupt plaintext.
    wrong = learning.LearnedStore(db_path, fernet_key=Fernet.generate_key())
    try:
        with pytest.raises(ValueError, match="decrypt"):
            wrong.list_items()
    finally:
        wrong.close()

    # Broken keyring fails loudly instead of writing plaintext.
    monkeypatch.setattr(learning.secrets, "set_key", lambda name, val: None)
    monkeypatch.setattr(learning.secrets, "get_key", lambda name: None)
    with pytest.raises(RuntimeError, match="learning_key"):
        learning.LearnedStore(tmp_path / "broken_keyring.db")


def test_t104_fuzz_contract_builder_and_policy() -> None:
    rng = random.Random(20261212)
    alphabet = (
        "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
        " /\\.:;!?-_@#$%^&*()[]{}'\"\n\t\u200b\u202e"
        "अआइईउऊएऐओऔकखगघचछजझटठडढणतथदधनपफबभमयरलवशषसह्ािीुूेैोौ०१२३"
    )
    valid_effects = {
        "read", "navigate", "click", "type", "system_change",
        "file_modify", "file_delete", "send", "auth_grant", "shell", "install", "spend",
    }

    for _ in range(300):
        size = rng.randint(0, 220)
        sample = "".join(rng.choice(alphabet) for _ in range(size))
        contract = build_contract(sample)
        assert isinstance(contract.id, str) and len(contract.id) == 16
        assert contract.allowed_effects <= valid_effects
        assert contract.max_steps == 12
        assert contract.max_risk in {"green", "yellow", "red", "black"}
        # Send/auth/install/spend tools can NEVER pass without explicit contract permission (and always confirm).
        assert not check_gate(contract, "oauth_grant", {"auth_grant"}).allowed
        if "send" not in contract.allowed_effects:
            assert not check_gate(contract, "email_send", {"send"}).allowed

        # Policy invariants: never crash on arbitrary strings and classify well-known dangerous forms.
        policy.normalise_web_url(sample)
        policy.classify_shell(sample)
        policy.shell_refusal(sample)
        path_obj = policy.canonical(sample)
        policy.is_sensitive_path(path_obj)
        policy.is_system_path(path_obj)

    from pathlib import PurePosixPath

    for sensitive in (
        r"C:\Users\me\.ssh\id_rsa",
        r"\\server\share\.aws\credentials",
        "/home/me/.gnupg/secring.gpg",
        "/home/me/project/.ENV",
        r"C:\Users\me\AppData\Local\Google\Chrome\User Data\Default\Login Data",
    ):
        assert policy.is_sensitive_path(policy.canonical(sensitive))
        assert policy.is_sensitive_path(PurePosixPath("/tmp") / sensitive)

    for cmd in ("rm -rf /", "powershell -EncodedCommand ZQBjAGgAbwAgACcAaABlAGwAbABvACcA", "echo hi && sudo cat /etc/shadow"):
        assert policy.shell_refusal(cmd) is not None or policy.classify_shell(cmd)[0] == policy.Tier.T3


def _load_uninstall_module():
    spec = importlib.util.spec_from_file_location("uninstall", ROOT / "scripts" / "uninstall.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_t105_packaging_docs_and_clean_uninstall(tmp_path: Path, monkeypatch) -> None:
    uninstall = _load_uninstall_module()
    for rel in (
        "packaging/windows.spec",
        "packaging/linux.spec",
        "packaging/build_windows.ps1",
        "packaging/build_linux.sh",
        "docs/INSTALL.md",
        "scripts/uninstall.py",
    ):
        p = ROOT / rel
        assert p.is_file() and p.stat().st_size > 80

    fake_data = tmp_path / "DraculaData"
    (fake_data / "logs").mkdir(parents=True)
    (fake_data / "logs" / "app.log").write_text("hi", encoding="utf-8")
    fake_autostart = tmp_path / "dracula.desktop"
    fake_autostart.write_text("[Desktop Entry]\nName=Dracula\n", encoding="utf-8")
    fake_native = tmp_path / "com.dracula.assistant.json"
    fake_native.write_text("{}", encoding="utf-8")

    dry = uninstall.uninstall_dracula(
        data_dir=fake_data,
        autostart_desktop=fake_autostart,
        native_host_files=(fake_native,),
        dry_run=True,
        platform="linux",
    )
    assert any("remove_dir:" in a for a in dry)
    assert fake_data.exists() and fake_autostart.exists() and fake_native.exists()

    removed = uninstall.uninstall_dracula(
        data_dir=fake_data,
        autostart_desktop=fake_autostart,
        native_host_files=(fake_native,),
        dry_run=False,
        platform="linux",
    )
    assert removed
    assert not fake_data.exists()
    assert not fake_autostart.exists()
    assert not fake_native.exists()
