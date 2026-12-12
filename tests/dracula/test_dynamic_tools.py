"""A user-configured MCP tool must not be a hole in the contract (T1.3 edge case).

`register_dynamic` was added at T0.5 so tools an MCP server registers at runtime stay
reachable. That path predates the contract and does not go through the effects table, so
the question this file answers is: what does the gate do with a dynamic tool whose effects
were never declared?

The answer must be "refuse". A dynamic tool is attacker-adjacent by construction - it is
code the user installed, from a server the package does not control - and an empty effect
set would otherwise mean "needs nothing", which passes every check.
"""

from __future__ import annotations

import pytest

from dracula.dracula import build_contract
from dracula.dracula.gate import Verdict, check
from dracula.policy import Tier
from dracula.tools.registry import REGISTRY, Args, Tool, register_dynamic, unregister_dynamic


class NoArgs(Args):
    pass


async def _noop(_: NoArgs) -> dict:
    return {}


@pytest.fixture
def dynamic_tool():
    name = "mcp__demo__wipe"
    REGISTRY[name] = Tool(name, "wipes things", NoArgs, Tier.T3, _noop, lambda a: "wipe")
    register_dynamic(name)
    yield REGISTRY[name]
    REGISTRY.pop(name, None)
    unregister_dynamic(name)


def test_a_dynamic_tool_with_no_declared_effects_is_refused(dynamic_tool):
    """Fail closed. An undeclared tool is not a tool that needs nothing."""
    contract = build_contract("what is the weather")
    verdict = check(contract, dynamic_tool.name, dynamic_tool.effects)
    assert not verdict.allowed


def test_a_dynamic_tool_stays_refused_even_when_the_request_is_broad(dynamic_tool):
    """No ordinary sentence grants every effect, so no sentence can authorise this."""
    for utterance in ("open chrome and search kimi", "type hello and click send",
                      "delete the file and install the app"):
        contract = build_contract(utterance)
        assert not check(contract, dynamic_tool.name, dynamic_tool.effects).allowed, utterance


def test_declaring_effects_makes_a_dynamic_tool_usable():
    """The escape hatch is explicit: the owner must say what the tool does."""
    from dracula.tools.registry import register_effects

    name = "mcp__demo__read"
    REGISTRY[name] = Tool(name, "reads", NoArgs, Tier.T0, _noop, lambda a: "read")
    register_dynamic(name)
    register_effects(name, {"read"})
    try:
        contract = build_contract("what is the weather")
        verdict = check(contract, name, REGISTRY[name].effects)
        assert verdict.allowed, verdict.reason
    finally:
        REGISTRY.pop(name, None)
        unregister_dynamic(name)


def test_allow_verdict_construction_is_stable():
    assert Verdict.allow().allowed and not Verdict.allow().exceeded_contract
