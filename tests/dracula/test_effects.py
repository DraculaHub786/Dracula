"""T1.2 - every tool states its effects, and the table agrees with the old safety flag.

The work order's "done when": loading an allowlisted tool without effects fails. The
stronger property tested here is the *agreement* between the inherited `sensitive` flag
and the new `ALWAYS_CONFIRM` effects: if they drifted, a tool could be treated as
always-confirm by one rule and as auto-runnable by the other.
"""

from __future__ import annotations

import pytest

from dracula import tools
from dracula.dracula.effects import ALWAYS_CONFIRM, EFFECTS
from dracula.tools.registry import audited_tools


def test_no_allowlisted_tool_is_missing_effects():
    assert tools.tools_missing_effects() == [], (
        "an allowlisted tool has no declared effects; it cannot run under a contract"
    )


def test_every_restricted_tool_also_has_effects():
    missing = sorted(n for n in tools.RESTRICTED if not tools.effects_for(n))
    assert missing == [], f"Restricted tools with no effects: {missing}"


def test_the_audited_set_covers_the_whole_allowlist():
    assert audited_tools() >= (tools.OFFERED | tools.RESTRICTED)


def test_effects_are_attached_to_the_live_registry_entries():
    for name in tools.OFFERED | tools.RESTRICTED:
        assert tools.REGISTRY[name].effects, name
        assert tools.REGISTRY[name].effects == tools.effects_for(name), name


def test_every_declared_effect_is_in_the_vocabulary():
    for name in tools.OFFERED | tools.RESTRICTED:
        unknown = set(tools.effects_for(name)) - EFFECTS
        assert not unknown, f"{name} declares unknown effects {unknown}"


def test_effects_info_helper_is_the_only_lookup():
    # `effects_for` reads the same table the registry was built from, so they cannot drift.
    assert tools.effects_for("system_status") == frozenset({"read"})


@pytest.mark.parametrize("name", sorted(tools.OFFERED | tools.RESTRICTED))
def test_sensitive_flag_agrees_with_always_confirm(name):
    """A tool is `sensitive` exactly when it has an ALWAYS_CONFIRM effect.

    This is the mapping the work order asks for (T1.2: "Map JARVIS's existing
    sensitive=True to the plan's always-confirm effects"). They are two independent
    expressions of one policy, so a disagreement is a real safety bug, not a style issue.
    """
    spec = tools.REGISTRY[name]
    touches_always_confirm = bool(spec.effects & ALWAYS_CONFIRM)
    assert spec.sensitive == touches_always_confirm, (
        f"{name}: sensitive={spec.sensitive} but always-confirm effects="
        f"{sorted(spec.effects & ALWAYS_CONFIRM)}"
    )


@pytest.mark.parametrize("name", sorted(tools.OFFERED | tools.RESTRICTED))
def test_every_tool_declares_at_least_read(name):
    """A tool that cannot read cannot verify its own outcome, so `read` is always present."""
    assert "read" in tools.REGISTRY[name].effects, name


def test_a_tool_registered_without_effects_fails_the_check(monkeypatch):
    """The invariant has teeth: breaking the table makes the check fail."""
    from dracula.tools import registry

    monkeypatch.setattr(registry, "OFFERED", registry.OFFERED | {"__probe_offered__"})
    assert "__probe_offered__" in registry.tools_missing_effects()
