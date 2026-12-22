"""T1.3 - the gate refuses what the request did not ask for.

The work order's "done when": a page-suggested send is blocked and the user's own send
goes through. That pair is the first two tests. The rest cover the ways it could silently
stop working: an expired contract, a missing contract, a tool that needs more than was
granted, and always-confirm effects.

The "page" in these tests is represented honestly: `build_contract` never sees page text,
so the page's influence is modelled as *the model proposing a tool the utterance did not
cover*. That is the exact position a prompt-injected page puts the model in.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from dracula import tools
from dracula.core import ParsedIntent, build_contract
from dracula.core.contract import RESTRICTED_TOOLS
from dracula.core.gate import ContractGate, Verdict, check


def effects(name: str) -> frozenset[str]:
    return tools.REGISTRY[name].effects


# -- the pair the work order names -----------------------------------------------------------


def test_page_suggested_send_is_blocked():
    """The user asked to open and search; the page says click Send. The click is refused."""
    contract = build_contract("open Chrome and search kimi", [ParsedIntent(name="browser_open")])
    verdict = check(contract, "browser_click", effects("browser_click"))
    assert not verdict.allowed
    assert verdict.exceeded_contract
    assert "click" in verdict.reason


def test_the_users_own_send_goes_through():
    """The same tool, when the user asked for it, is permitted by the contract."""
    contract = build_contract("open Chrome and click send on the draft",
                              [ParsedIntent(name="browser_click")])
    verdict = check(contract, "browser_click", effects("browser_click"))
    assert verdict.allowed, verdict.reason


def test_a_send_effect_always_needs_a_human():
    """Even when the user said "send", the contract cannot be the only approval."""
    contract = build_contract("email the report to Priya", [ParsedIntent(name="email_send")])
    verdict = check(contract, "email_send", {"send_external"})
    assert not verdict.allowed
    assert "approval" in verdict.reason


# -- reading what was asked ------------------------------------------------------------------


def test_navigate_covers_every_way_of_opening():
    contract = build_contract("open notepad")
    for name in ("apps_open", "web_open", "browser_open", "browser_navigate"):
        assert check(contract, name, effects(name)).allowed, name


def test_typing_is_blocked_when_only_opening_was_asked():
    contract = build_contract("open the calculator")
    assert not check(contract, "ui_type", effects("ui_type")).allowed
    assert not check(contract, "browser_type", effects("browser_type")).allowed


def test_typing_is_allowed_when_the_user_said_type():
    contract = build_contract("open notepad and type hello world")
    assert check(contract, "ui_type", effects("ui_type")).allowed


def test_deleting_is_blocked_without_a_delete_word():
    contract = build_contract("write a note to self")
    assert not check(contract, "files_write", effects("files_write")).allowed


# -- the failure modes ------------------------------------------------------------------------


def test_expired_contract_allows_nothing():
    contract = build_contract("open notepad", now=datetime.now(UTC) - timedelta(hours=1))
    assert contract.expired()
    verdict = check(contract, "apps_open", effects("apps_open"))
    assert not verdict.allowed
    assert "expired" in verdict.reason


def test_a_gate_with_no_contract_refuses():
    gate = ContractGate()
    verdict = gate.check("apps_open", effects("apps_open"))
    assert not verdict.allowed
    assert "No task contract" in verdict.reason


def test_gate_open_for_is_idempotent_within_a_run():
    gate = ContractGate()
    first = gate.open_for("open notepad")
    second = gate.open_for("delete everything")  # a later turn must not widen this run
    assert first is second
    assert not check(second, "files_write", effects("files_write")).allowed


def test_gate_regrants_after_expiry():
    gate = ContractGate()
    gate.open_for("open notepad")
    stale = gate.contract
    gate._contract = stale.model_copy(update={"expires_at": datetime.now(UTC) - timedelta(seconds=1)})
    fresh = gate.open_for("open notepad")
    assert fresh is not stale
    assert not fresh.expired()


# -- restricted tools -------------------------------------------------------------------------


def test_restricted_copy_matches_the_registry():
    """contract.py duplicates Appendix A's Restricted set to avoid importing the tool layer."""
    assert RESTRICTED_TOOLS == tools.RESTRICTED


def test_a_restricted_tool_needs_to_be_named_as_well_as_effect_granted():
    contract = build_contract("run a shell command to change the system setting")
    assert "system_change" in contract.allowed_effects
    verdict = check(contract, "shell_run", effects("shell_run"))
    assert not verdict.allowed


def test_the_gate_reports_the_restricted_tool_as_granted_when_named():
    contract = build_contract("run a shell command", [ParsedIntent(name="shell_run")])
    assert "shell_run" in contract.allowed_skills
    gate = ContractGate()
    gate._contract = contract
    assert "shell_run" in gate.grants()


def test_grants_is_empty_without_a_contract():
    assert ContractGate().grants() == frozenset()


def test_grants_is_empty_for_an_ordinary_request():
    gate = ContractGate()
    gate.open_for("open notepad and type hello")
    assert gate.grants() == frozenset()


# -- verdict construction ---------------------------------------------------------------------


def test_every_refusal_carries_a_readable_reason():
    contract = build_contract("open notepad")
    for name in ("ui_type", "files_write", "browser_click"):
        verdict = check(contract, name, effects(name))
        assert not verdict.allowed
        assert verdict.reason and len(verdict.reason) > 20, verdict.reason


def test_allow_verdict_has_no_reason():
    assert Verdict.allow() == Verdict(allowed=True)


@pytest.mark.parametrize("name", sorted(tools.OFFERED))
def test_a_request_naming_the_effect_it_needs_is_always_enough(name):
    """For every offered tool, there is an utterance that legitimately permits it.

    This is the guard against the gate being over-strict: a tool that no sentence can
    authorise would be dead, and the test would have to be deleted rather than fixed.
    """
    spec = tools.REGISTRY[name]
    allowed = spec.effects - {"read"}  # read is always granted
    if allowed & {"send_external", "delete", "install", "spend", "auth_grant", "disrupt"}:
        pytest.skip("always-confirm effect: no utterance alone may authorise it")
    # Write the one sentence per tool that grants exactly its effects.
    words = {
        "navigate": "open it", "type": "type hello", "click": "click it",
        "system_change": "change the system setting", "submit": "submit it",
    }
    utterance = " ".join(words[e] for e in sorted(allowed)) or "hello"
    contract = build_contract(utterance)
    verdict = check(contract, name, spec.effects)
    assert verdict.allowed, f"{name} needs {sorted(spec.effects)}; {utterance!r} gave {verdict.reason}"
