"""Dracula's core safety and runtime subpackage (Task Contract, gates, NLU, orb, browser).

Keeping the safety core in its own tree makes the boundary between the runtime shell and
the contract/gate/policy layer explicit.
"""

from __future__ import annotations

from .contract import (
    ALWAYS_ALLOWED,
    CONTRACT_TTL,
    DEFAULT_MAX_STEPS,
    ParsedIntent,
    TaskContract,
    build_contract,
)
from .effects import (
    ALWAYS_CONFIRM,
    EFFECTS,
    RISK_ORDER,
    Effect,
    Risk,
    effects_from_utterance,
    risk_of,
    unknown_effects,
)

__all__ = [
    "ALWAYS_ALLOWED",
    "ALWAYS_CONFIRM",
    "CONTRACT_TTL",
    "DEFAULT_MAX_STEPS",
    "EFFECTS",
    "RISK_ORDER",
    "Effect",
    "ParsedIntent",
    "Risk",
    "TaskContract",
    "build_contract",
    "effects_from_utterance",
    "risk_of",
    "unknown_effects",
]
