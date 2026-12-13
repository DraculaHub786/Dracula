"""Dracula's own layer, kept apart from the inherited `jarvis` package.

Why a subpackage rather than editing `jarvis/policy.py`: T10.6 renames the whole package
to `dracula`, and everything here is meant to survive that rename unchanged. Keeping the
new safety core in its own tree also makes it obvious which code is inherited and which
is ours from the start.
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
