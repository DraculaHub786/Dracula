# path: tests/dracula/test_stage8_learning_accessibility.py
"""Stage 8 (T8.1-T8.5): learned items, macros, numbered overlay, dictation/read-aloud, drafted skills."""

from __future__ import annotations

from pathlib import Path

import pytest

from dracula.core.accessibility.dictation_read import (
    SystemDictation,
    extract_readable_text,
    read_aloud,
)
from dracula.core.accessibility.overlay import NumberedOverlay, parse_overlay_command
from dracula.core.contract import build_contract
from dracula.core.draft_skills import approve_skill, draft_skill, load_approved_skills
from dracula.core.learning import SRC_ROOT, LearnedStore, protected_hashes
from dracula.core.macros import Macro, MacroStep, macro_risk, run_macro
from dracula.policy import Tier


def test_t81_learned_items_approval_and_policy_hash_integrity(tmp_path: Path) -> None:
    from cryptography.fernet import Fernet

    before = protected_hashes()
    assert before  # policy.py, contract.py, etc. hashed

    key = Fernet.generate_key()
    with pytest.raises(PermissionError, match="src/"):
        LearnedStore(SRC_ROOT / "dracula" / "bad_learned.db", fernet_key=key)

    store = LearnedStore(tmp_path / "learned.db", fernet_key=key)
    try:
        item = store.propose("alias", "browser", "Chrome")
        assert item.status == "proposed"
        assert store.approve(item.id) is True
        approved = store.list_items(status="approved")
        assert len(approved) == 1 and approved[0].value == "Chrome"

        rejected = store.propose("correction", "foo", "bar")
        assert store.reject(rejected.id) is True
        assert '"value": "Chrome"' in store.export_json()
        assert store.forget("browser") == 1
        assert store.forget_all() == 1
    finally:
        store.close()

    after = protected_hashes()
    assert before == after, "learning modified policy or contract files"


@pytest.mark.asyncio
async def test_t82_macros_inherit_highest_risk_and_reask() -> None:
    steps = (
        MacroStep("system_status", {}),
        MacroStep("ui_click", {"ref": "e1"}),  # T2; effect `click` only, so green
    )
    tier, risk = macro_risk(steps)
    assert tier == Tier.T2 and risk == "green"  # still re-asks: run_macro confirms on tier >= T2

    unapproved = Macro(name="cleanup", steps=steps, approved=False)
    with pytest.raises(PermissionError, match="not approved"):
        await run_macro(
            unapproved,
            contract=build_contract("open and click"),
            confirm=lambda *_a: None,  # type: ignore[arg-type]
            execute=lambda _s: None,  # type: ignore[arg-type]
        )

    asked: list[tuple[str, Tier, str]] = []

    async def confirm(summary: str, t: Tier, r: str) -> bool:
        asked.append((summary, t, r))
        return True

    async def execute(step: MacroStep) -> dict:
        return {"ran": step.tool_name}

    approved = Macro(name="quick-check", steps=steps, approved=True)
    out = await run_macro(approved, contract=build_contract("check status, click and type"), confirm=confirm, execute=execute)
    assert len(asked) == 1 and asked[0][1] == Tier.T2 and asked[0][2] == "green"
    assert [r["tool"] for r in out] == ["system_status", "ui_click"]


def test_t83_numbered_overlay_across_5_apps_and_browser() -> None:
    overlay = NumberedOverlay()
    assert parse_overlay_command("show numbers").kind == "show"
    assert parse_overlay_command("click 7").number == 7
    assert parse_overlay_command("7 दबाओ").number == 7
    assert parse_overlay_command("hide numbers").kind == "hide"

    for app in ("Notepad", "Explorer", "Calculator", "Terminal", "Settings"):
        items = overlay.build_from_ui({
            "window": app,
            "elements": [
                {"ref": "e1", "type": "button", "name": f"{app} Action"},
                {"ref": "e2", "type": "edit", "name": "Password", "password_field": True},
                {"ref": "e3", "type": "button", "name": "Cancel"},
            ],
        })
        assert [i.number for i in items] == [1, 2]
        assert overlay.resolve(1).ref == "e1"
        assert overlay.resolve(2).ref == "e3"

    b_items = overlay.build_from_browser({
        "nodes": [
            {"ref": 12, "role": "button", "name": "Send", "forbidden": False},
            {"ref": 13, "role": "textbox", "name": "OTP", "forbidden": True},
        ],
    })
    assert len(b_items) == 1 and overlay.resolve(1).ref == 12


def test_t84_dictation_in_3_apps_and_read_aloud_skips_passwords() -> None:
    clipboard = {"text": "user-preserved-clipboard"}
    for _app in ("Notepad", "WordPad", "Browser"):
        emitted: list[str] = []
        pasted: list[str] = []
        deleted: list[int] = []
        selected: list[int] = []

        dictation = SystemDictation(
            type_ascii=emitted.append,
            paste_text=pasted.append,
            get_clipboard=lambda: clipboard["text"],
            set_clipboard=lambda v: clipboard.__setitem__("text", v),
            select_last=selected.append,
            backspace=deleted.append,
        )
        r1 = dictation.handle("Hello world period")
        assert r1["text"] == "Hello world." and emitted == ["Hello world."]

        r2 = dictation.handle("नमस्ते दुनिया पूर्ण विराम")
        assert r2["used_clipboard"] is True
        assert pasted == ["नमस्ते दुनिया।"]
        assert clipboard["text"] == "user-preserved-clipboard"

        r3 = dictation.handle("select that")
        assert r3["action"] == "select_that" and selected == [len("नमस्ते दुनिया।")]

        r4 = dictation.handle("delete last sentence")
        assert r4["action"] == "delete_last_sentence" and deleted == [len("नमस्ते दुनिया।")]

    spoken: list[str] = []
    snapshot = {
        "window": "Sign in",
        "visible_text": ["Welcome"],
        "elements": [
            {"ref": "e1", "type": "edit", "name": "Username", "value": "alice"},
            {"ref": "e2", "type": "edit", "name": "Password", "value": "secret-pw", "password_field": True},
        ],
    }
    out = read_aloud(snapshot, spoken.append)
    assert "alice" in out
    assert "secret-pw" not in extract_readable_text(snapshot)
    assert spoken == [out]


def test_t85_drafted_skills_require_explicit_approval(tmp_path: Path) -> None:
    drafted = draft_skill(
        tmp_path,
        name="Daily Digest",
        description="Summarise notes",
        triggers=["daily digest"],
        code="def run(): return 'ok'\n",
        test_code="def test_ok(): assert True\n",
    )
    assert drafted.approved is False
    assert drafted.signed == "unsigned"
    assert load_approved_skills(tmp_path) == []

    approved = approve_skill(tmp_path, "Daily Digest")
    assert approved.approved is True and approved.signed == "unsigned"
    loaded = load_approved_skills(tmp_path)
    assert [s.name for s in loaded] == ["Daily Digest"]
