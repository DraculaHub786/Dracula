"""The gate: one place where a call is checked against the in-force contract (T1.3).

It is a pure function over (contract, tool name, tool effects) plus a thin `ContractGate`
that owns the live contract for one run. Keeping it free of tool handlers and of the
orchestrator is what lets the tests drive every rejection path without a model, a store or
a screen.

The reason this exists at all: legacy policy tiers ask *is this tool dangerous*,
a question about the tool. A prompt-injected page exploits a different question - *was this
asked for* - and the answer depends on the utterance, not the tool. A `browser_click` is
tame in the abstract and dangerous when the user only asked to open and read.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .contract import TaskContract, build_contract
from .effects import ALWAYS_CONFIRM


@dataclass(frozen=True)
class Verdict:
    """The gate's answer. `allowed` false always carries a `reason` a user could read."""

    allowed: bool
    reason: str = ""
    # True when the tool was stopped only because the sentence granted no effect it needs.
    # The orchestrator turns this into a refusal the model can recover from (it may try the
    # read-only path instead), which is why it is not a hard stop.
    exceeded_contract: bool = False
    # True when the only thing stopping the call is that a HUMAN has not said yes yet. The
    # orchestrator turns this into an approval card instead of a dead-end refusal
    # (AGENTS.md 3.1: "Out-of-contract requests become a question to the user").
    askable: bool = False
    # True when the missing grant is an ALWAYS_CONFIRM effect (send, delete, install, spend,
    # auth). Those are asked in every autonomy mode, never auto-allowed.
    always_confirm: bool = False

    @classmethod
    def allow(cls) -> Verdict:
        return cls(True)


def check(contract: TaskContract, tool_name: str, tool_effects: frozenset[str] | set[str]) -> Verdict:
    """Whether `tool_name` may run under `contract`.

    Order matters, and it is deliberate:

    1. An expired contract allows nothing. A long model turn must not outlive its grant.
    2. An always-confirm effect is never allowed by the contract alone, even if the
       sentence asked for it and the effect was granted. Those need a human, and the
       orchestrator's approval path is the only route to one.
    3. Every effect the tool needs must be granted. This is the real check.
    """
    if contract.expired():
        return Verdict(False, "The task contract expired. Ask the user again.", exceeded_contract=True)

    # Fail closed on an undeclared tool. Every statically registered allowlisted tool has its
    # effects declared (a test enforces it), so an empty set here means a tool registered at
    # runtime - an MCP server the user installed. Treating "declares nothing" as "needs
    # nothing" let such a tool pass every check, which is a hole rather than a shortcut: the
    # point of the contract is that a tool cannot run unless its effects were requested.
    if not tool_effects:
        return Verdict(
            False,
            f"{tool_name} did not declare what it does, so it cannot be checked against the "
            "request. Refusing is the only safe answer for a tool with unknown effects.",
            exceeded_contract=True,
        )

    needed_always_confirm = frozenset(tool_effects) & ALWAYS_CONFIRM
    if needed_always_confirm:
        return Verdict(
            False,
            f"{tool_name} needs {', '.join(sorted(needed_always_confirm))}, which always "
            "needs the user's approval - it cannot be granted by the request alone.",
            exceeded_contract=True, askable=True, always_confirm=True,
        )

    missing = frozenset(tool_effects) - contract.allowed_effects
    if missing:
        return Verdict(
            False,
            f"{tool_name} needs {', '.join(sorted(missing))}, but the request did not ask "
            f"for that (allowed: {', '.join(sorted(contract.allowed_effects)) or 'nothing yet'}).",
            exceeded_contract=True, askable=True,
        )

    if not contract.permits_tool(tool_name, tool_effects):
        # Only a restricted tool the sentence did not name reaches here (expiry and missing effects
        # returned above). Restricted tools are all sensitive=True, so a person approves each call.
        return Verdict(False, f"{tool_name} is restricted and needs the user's approval for each use.",
                       exceeded_contract=True, askable=True, always_confirm=True)

    return Verdict.allow()


@dataclass
class ContractGate:
    """The live contract for one run, built once from the utterance and then consulted.

    One instance per run. `open_for` is idempotent so the orchestrator can call it on every
    entry point (fast path, headless, interactive) without caring which ran first.
    """

    _contract: TaskContract | None = field(default=None, init=False, repr=False)

    def open_for(self, utterance: str) -> TaskContract:
        if self._contract is None or self._contract.expired():
            self._contract = build_contract(utterance)
        return self._contract

    @property
    def contract(self) -> TaskContract:
        if self._contract is None:
            raise RuntimeError("ContractGate used before open_for(utterance)")
        return self._contract

    @property
    def is_open(self) -> bool:
        return self._contract is not None and not self._contract.expired()

    def check(self, tool_name: str, tool_effects: frozenset[str] | set[str]) -> Verdict:
        if self._contract is None:
            # Fail closed: a call before the contract was built is not permitted. This is
            # reachable only if a caller forgets open_for, which is a bug - but a bug that
            # must refuse rather than allow.
            return Verdict(False, "No task contract is open for this run.", exceeded_contract=True)
        return check(self._contract, tool_name, tool_effects)

    def grants(self) -> frozenset[str]:
        """The restricted tools this contract names, for tools.resolve(granted=...)."""
        from .contract import RESTRICTED_TOOLS

        if self._contract is None:
            return frozenset()
        return frozenset(self._contract.allowed_skills & RESTRICTED_TOOLS)
