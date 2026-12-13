"""T8.2: macros with inherited highest risk and mandatory re-confirmation."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from ..policy import Tier
from ..tools import registry as tool_registry
from .contract import TaskContract
from .effects import ALWAYS_CONFIRM, RISK_ORDER, Risk, risk_of
from .gate import check as gate_check


@dataclass(frozen=True)
class MacroStep:
    tool_name: str
    args: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Macro:
    name: str
    steps: tuple[MacroStep, ...]
    approved: bool = False


def macro_effects(steps: tuple[MacroStep, ...] | list[MacroStep]) -> frozenset[str]:
    """Union of all declared effects across macro steps."""
    combined: set[str] = set()
    for step in steps:
        effects = tool_registry.effects_for(step.tool_name)
        if not effects:
            # Undeclared or non-allowlisted tools carry maximum risk.
            combined.add("delete")
        else:
            combined.update(effects)
    return frozenset(combined)


def macro_risk(steps: tuple[MacroStep, ...] | list[MacroStep]) -> tuple[Tier, Risk]:
    """Compute the highest Tier and highest Risk across every step in a macro."""
    max_tier = Tier.T0
    max_risk: Risk = "green"
    for step in steps:
        spec = tool_registry.REGISTRY.get(step.tool_name)
        step_tier = spec.tier if spec is not None else Tier.T3
        max_tier = max(max_tier, step_tier)
        effects = tool_registry.effects_for(step.tool_name)
        step_risk: str = risk_of(effects) if effects else "black"
        if RISK_ORDER[step_risk] > RISK_ORDER[max_risk]:
            max_risk = step_risk  # type: ignore[assignment]
    return max_tier, max_risk


ConfirmMacro = Callable[[str, Tier, Risk], Awaitable[bool]]
ExecuteStep = Callable[[MacroStep], Awaitable[Any]]


async def run_macro(
    macro: Macro,
    *,
    contract: TaskContract,
    confirm: ConfirmMacro,
    execute: ExecuteStep,
) -> list[dict[str, Any]]:
    """Run a macro only after checking approval, inherited risk re-ask, and step contracts."""
    if not macro.approved:
        raise PermissionError(f"Macro {macro.name!r} is not approved.")
    if not macro.steps:
        return []

    tier, risk = macro_risk(macro.steps)
    effects = macro_effects(macro.steps)
    needs_confirm = tier >= Tier.T2 or risk in ("yellow", "red", "black") or bool(effects & ALWAYS_CONFIRM)
    if needs_confirm:
        summary = f"Run macro '{macro.name}' ({len(macro.steps)} steps, max tier T{int(tier)}, risk {risk})"
        if not await confirm(summary, tier, risk):
            raise PermissionError(f"Macro {macro.name!r} was not confirmed by the user.")

    results: list[dict[str, Any]] = []
    for step in macro.steps:
        spec = tool_registry.resolve(step.tool_name, granted=contract.allowed_skills)
        if spec is None:
            raise PermissionError(f"Tool {step.tool_name!r} is not allowed in this macro.")
        if not (spec.effects & ALWAYS_CONFIRM):
            verdict = gate_check(contract, spec.name, spec.effects)
            if not verdict.allowed:
                raise PermissionError(verdict.reason)
        out = await execute(step)
        results.append({"tool": step.tool_name, "result": out})
    return results
