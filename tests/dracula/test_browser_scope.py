# path: tests/dracula/test_browser_scope.py
"""T5.3: every command the core sends through the extension carries a scope derived from the contract.

The extension refuses out-of-scope work in `scope.js`, but it can only refuse a scope it is sent.
These tests pin the other half: the scope is built from the user's contract and the site, it cannot
include an effect the contract did not grant, and every command envelope on the wire carries it.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from dracula.dracula.browser.aliases import Site
from dracula.dracula.browser.scope import Extension, ScopeError, scope_for
from dracula.dracula.contract import TaskContract


def contract(*, effects: set[str], domains: set[str] | None = None) -> TaskContract:
    return TaskContract(
        id="c1",
        utterance="test",
        allowed_skills={"browser_launch_profile"},
        allowed_domains=domains or set(),
        allowed_effects=effects,
        max_risk="red",
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )


SITE = Site(name="kimi", url="https://www.kimi.com/")


def test_scope_names_the_site_and_the_effect_the_command_needs() -> None:
    grant = contract(effects={"read", "navigate"})
    scope = scope_for(grant, SITE, ["snapshot"])
    assert scope["domains"] == ["www.kimi.com"]
    assert scope["effects"] == ["snapshot"]
    assert scope["authDomains"] == []


def test_an_effect_the_contract_does_not_grant_cannot_be_put_in_the_scope() -> None:
    """The contract is the ceiling. A page cannot widen it by asking the core for a click."""
    grant = contract(effects={"read", "navigate"})
    with pytest.raises(ScopeError, match="click"):
        scope_for(grant, SITE, ["click"])


def test_a_send_word_free_contract_cannot_scope_a_submit() -> None:
    grant = contract(effects={"read", "navigate", "type"})
    with pytest.raises(ScopeError, match="submit"):
        scope_for(grant, SITE, ["type", "submit"])


def test_a_site_outside_the_contract_domains_is_refused() -> None:
    grant = contract(effects={"read"}, domains={"example.com"})
    with pytest.raises(ScopeError, match="domain"):
        scope_for(grant, SITE, ["snapshot"])


def test_auth_domains_are_carried_for_login_redirects() -> None:
    grant = contract(effects={"read", "click", "auth_grant"})
    scope = scope_for(grant, SITE, ["click"], auth_domains=["accounts.google.com"])
    assert scope["authDomains"] == ["accounts.google.com"]


class FakeBridge:
    def __init__(self) -> None:
        self.sent: list[dict] = []

    async def request(self, command, *, tab_id=None, timeout=30.0) -> dict:
        self.sent.append(command)
        return {"ok": True, "reply": {"ok": True}}


@pytest.mark.asyncio
async def test_every_command_on_the_wire_carries_the_scope() -> None:
    grant = contract(effects={"read", "navigate", "type"})
    bridge = FakeBridge()
    extension = Extension(bridge, grant, SITE)

    await extension.snapshot()
    await extension.type(3, "hello")

    assert [entry["command"] for entry in bridge.sent] == ["snapshot", "type"]
    for entry in bridge.sent:
        assert entry["scope"]["domains"] == ["www.kimi.com"]
        assert entry["scope"]["effects"], "a command was sent without effects"
    assert bridge.sent[1]["ref"] == 3
    assert bridge.sent[1]["text"] == "hello"


@pytest.mark.asyncio
async def test_a_command_the_contract_cannot_cover_is_refused_before_the_bridge() -> None:
    grant = contract(effects={"read", "navigate"})
    bridge = FakeBridge()
    extension = Extension(bridge, grant, SITE)

    with pytest.raises(ScopeError):
        await extension.click(1)
    assert bridge.sent == [], "an out-of-contract command reached the wire"
