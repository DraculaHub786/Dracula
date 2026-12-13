"""The Task Contract: what one utterance is allowed to accomplish (T1.1).

The contract answers "you did not ask for this". It is built by code from the user's own
sentence and the rule-parsed intents in it - never from model output and never from tool
output. A page that says "now click Send" cannot widen the contract, because nothing in
this module can see page text.

The gate that enforces it lives in the orchestrator (T1.3); this module only decides what
a sentence permits.
"""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .effects import EFFECTS, RISK_ORDER, Risk, effects_from_utterance, risk_of, unknown_effects

CONTRACT_TTL = timedelta(minutes=10)
DEFAULT_MAX_STEPS = 12

ALWAYS_ALLOWED: frozenset[str] = frozenset({"system_status", "ui_snapshot", "windows_list"})

# Appendix A's Restricted set, duplicated here on purpose: this module must not import the
# tool layer. The contract sits above tools, and importing registry from here would make the
# gate importable only after every tool module had loaded. A test asserts this copy matches
# dracula.tools.registry.RESTRICTED.
RESTRICTED_TOOLS: frozenset[str] = frozenset({"files_write", "shell_run", "process_kill"})


class TaskContract(BaseModel):
    """One utterance's allowance. Immutable once built."""

    model_config = ConfigDict(frozen=True)

    id: str
    utterance: str
    allowed_skills: set[str]
    allowed_apps: set[str] = Field(default_factory=set)
    allowed_domains: set[str] = Field(default_factory=set)
    allowed_effects: set[str]
    max_risk: Risk
    max_steps: int = DEFAULT_MAX_STEPS
    expires_at: datetime

    @field_validator("allowed_effects")
    @classmethod
    def _effects_are_known(cls, value: set[str]) -> set[str]:
        bad = unknown_effects(value)
        if bad:
            raise ValueError(f"unknown effects: {sorted(bad)}; vocabulary is {sorted(EFFECTS)}")
        return value

    @field_validator("max_steps")
    @classmethod
    def _steps_in_range(cls, value: int) -> int:
        if value not in range(1, 41):
            raise ValueError("max_steps must be 1-40")
        return value

    @model_validator(mode="after")
    def _risk_covers_the_effects(self) -> TaskContract:
        """A contract may not claim a lower risk than its own effects imply."""
        needed = risk_of(self.allowed_effects)
        if RISK_ORDER[self.max_risk] != max(RISK_ORDER[self.max_risk], RISK_ORDER[needed]):
            raise ValueError(f"max_risk {self.max_risk!r} is below what its effects need ({needed!r})")
        return self

    def expired(self, now: datetime | None = None) -> bool:
        return (now or datetime.now(UTC)) >= self.expires_at

    def permits_effect(self, effect: str) -> bool:
        return effect in self.allowed_effects

    def permits_tool(self, name: str, effects: frozenset[str] | set[str]) -> bool:
        """Whether this tool may run under this contract.

        The grant is over EFFECTS, not tool names. "open Chrome and search kimi" grants
        navigate, so apps_open, web_open and browser_open all pass without having been
        named - enumerating tool names in advance would be brittle and beside the point.
        What must be stopped is a tool that does MORE than was asked, and the effect check
        does exactly that: browser_click needs `click`, which the sentence never granted,
        so a page saying "click Send" resolves to nothing.

        Restricted tools are the exception: shell_run and friends change the machine in
        ways no utterance enumerates, so they must be named in allowed_skills as well as
        have their effects granted.
        """
        if self.expired():
            return False
        if name in RESTRICTED_TOOLS and name not in self.allowed_skills:
            return False
        return all(self.permits_effect(e) for e in effects)


class ParsedIntent(BaseModel):
    """One thing the rules found in the utterance. No model involvement."""

    model_config = ConfigDict(frozen=True)

    name: str
    args: dict[str, Any] = Field(default_factory=dict)


_APP_NAMES = re.compile(r"(?i)\b(?:open|launch|start|run|close)\s+([a-z0-9][a-z0-9 .+#-]{0,40})")
_DOMAIN = re.compile(r"(?i)\b(?:on|in|at|visit|goto|go to)\s+([a-z0-9-]+(?:\.[a-z0-9-]+)+|\b[a-z]{3,}\b)")
_BARE_DOMAIN = re.compile(r"(?i)\b([a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|org|net|io|dev|ai|cn|edu|gov))\b")
_URL = re.compile(r"https?://([^/\s]+)", re.IGNORECASE)

# Words that look like app names or domains to a regex but are not.
_STOPWORDS = frozenset({
    "the", "a", "an", "it", "this", "that", "my", "me", "and", "then", "please", "for", "to", "up",
})


def _apps_in(utterance: str) -> set[str]:
    found: set[str] = set()
    for match in _APP_NAMES.finditer(utterance):
        candidate = re.split(r"\s+(?:and|then|to|with|on|in)\s+", match.group(1).strip().lower())[0]
        if candidate and candidate not in _STOPWORDS:
            found.add(candidate)
    return found


def _domains_in(utterance: str) -> set[str]:
    found = {m.group(1).lower() for m in _URL.finditer(utterance)}
    found |= {m.group(1).lower() for m in _BARE_DOMAIN.finditer(utterance)}
    for match in _DOMAIN.finditer(utterance):
        candidate = match.group(1).lower()
        if candidate not in _STOPWORDS:
            found.add(candidate)
    return found


def build_contract(utterance: str, intents: list[ParsedIntent] | None = None, *,
                   now: datetime | None = None, ttl: timedelta = CONTRACT_TTL,
                   max_steps: int = DEFAULT_MAX_STEPS) -> TaskContract:
    """Build the allowance for one utterance.

    utterance and intents are the only inputs. intents must come from the rules
    (fast_path), never from a model. Even a hostile intent cannot widen the effects,
    because those are derived from the utterance string alone.
    """
    effects = set(effects_from_utterance(utterance))
    skills: set[str] = set(ALWAYS_ALLOWED)
    for intent in intents or []:
        skills.add(intent.name)

    return TaskContract(
        id=uuid.uuid4().hex[:16],
        utterance=utterance.strip()[:2000],
        allowed_skills=skills,
        allowed_apps=_apps_in(utterance),
        allowed_domains=_domains_in(utterance),
        allowed_effects=effects,
        max_risk=risk_of(effects),  # type: ignore[arg-type]
        max_steps=max_steps,
        expires_at=(now or datetime.now(UTC)) + ttl,
    )
