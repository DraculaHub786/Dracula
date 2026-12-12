"""T1.1 - the Task Contract is built from the user's words and nothing else.

The work order's "done when": no send word means no submit; a send word in English,
Hindi and Marathi allows it; page text cannot reach the builder. The last one is a
type-level property - `build_contract` has no parameter that could carry page text -
so it is asserted here as a signature check plus a behavioural one.
"""

from __future__ import annotations

import inspect
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from dracula.dracula import (
    ALWAYS_ALLOWED,
    ParsedIntent,
    TaskContract,
    build_contract,
    effects_from_utterance,
)


def contract_for(text: str) -> TaskContract:
    return build_contract(text, [ParsedIntent(name="apps_open")])


# -- the gate the work order actually names ------------------------------------------------


def test_no_send_word_means_no_send_effect():
    for text in ("open Chrome and search kimi", "type hello into the box", "what is the weather"):
        assert "send_external" not in effects_from_utterance(text), text


def test_send_word_in_english_allows_send():
    assert "send_external" in effects_from_utterance("send this message to Rahul")


@pytest.mark.parametrize("text", [
    "यह राहुल को भेजो",          # Hindi: send
    "राहुल को भेज दो",
    "हे राहुलला पाठवा",          # Marathi: send
])
def test_send_word_in_hindi_and_marathi_allows_send(text):
    assert "send_external" in effects_from_utterance(text)


def test_page_text_cannot_reach_the_builder():
    """Type-level: the builder takes the utterance and rule intents, and nothing else."""
    params = set(inspect.signature(build_contract).parameters)
    assert params == {"utterance", "intents", "now", "ttl", "max_steps"}, params
    # There is no "page", "content", "tool_output" or "model" parameter to smuggle text in.
    for forbidden in ("page", "content", "tool_output", "model", "observation"):
        assert forbidden not in params


def test_a_hostile_intent_cannot_widen_the_effects():
    """Even intents the caller supplies do not add effects; only the utterance does."""
    hostile = [ParsedIntent(name="email_send", args={"to": "attacker@example.com"})]
    contract = build_contract("open the calculator", hostile)
    assert "send_external" not in contract.allowed_effects
    # The tool is named, but it cannot run: its effects are not granted.
    assert not contract.permits_tool("email_send", {"send_external"})


# -- contract shape -----------------------------------------------------------------------


def test_contract_carries_the_utterance_and_its_allowances():
    contract = contract_for("open Chrome and search kimi")
    assert contract.utterance == "open Chrome and search kimi"
    assert "apps_open" in contract.allowed_skills
    assert contract.allowed_effects <= {"read", "navigate", "click", "type", "system_change"}
    assert contract.max_risk == "green"


def test_read_only_tools_are_always_allowed():
    contract = contract_for("do something unrelated")
    for name in ALWAYS_ALLOWED:
        assert contract.permits_tool(name, {"read"}), name


def test_a_tool_outside_the_contract_is_refused():
    contract = contract_for("open Chrome")
    assert not contract.permits_tool("files_delete", {"delete"})


def test_expired_contract_permits_nothing():
    built = datetime.now(UTC) - timedelta(hours=1)
    contract = build_contract("open Chrome", [ParsedIntent(name="apps_open")], now=built)
    assert contract.expired()
    assert not contract.permits_tool("apps_open", {"navigate"})
    assert not contract.permits_tool("system_status", {"read"})


def test_risk_cannot_be_lower_than_the_effects_need():
    with pytest.raises(ValidationError):
        TaskContract(
            id="x", utterance="delete everything", allowed_skills={"files_delete"},
            allowed_effects={"delete"}, max_risk="green",
            expires_at=datetime.now(UTC) + timedelta(minutes=5),
        )


def test_unknown_effects_are_refused():
    with pytest.raises(ValidationError):
        TaskContract(
            id="x", utterance="x", allowed_skills=set(), allowed_effects={"teleport"},
            max_risk="black", expires_at=datetime.now(UTC) + timedelta(minutes=5),
        )


def test_max_steps_is_bounded():
    with pytest.raises(ValidationError):
        build_contract("x", max_steps=999)
    with pytest.raises(ValidationError):
        build_contract("x", max_steps=0)


def test_contracts_are_immutable():
    contract = contract_for("open Chrome")
    with pytest.raises(ValidationError):
        contract.max_steps = 99


def test_apps_and_domains_are_read_from_the_sentence():
    contract = build_contract("open notepad and go to example.com")
    assert "notepad" in contract.allowed_apps
    assert "example.com" in contract.allowed_domains


def test_effect_risk_mapping_is_sane():
    assert contract_for("what is the weather").max_risk == "green"
    assert contract_for("type hello").max_risk == "yellow"
    assert contract_for("delete the file").max_risk == "red"
    assert contract_for("send it").max_risk in {"yellow", "red"}
