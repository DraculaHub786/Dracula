"""Task-class model ladder with measured-outcome escalation (Phase C3.6).

Replaces regex quality heuristics with explicit task classes (`command`, `chat`, `plan`,
`vision`, `speech`) and escalates strictly on measured failures (argument validation failure,
post-action verification failure, explicit user correction, empty/refused completion).
"""

from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from .providers.base import Completion
    from .providers.local import LocalModelCapabilities

log = logging.getLogger(__name__)

Tier = Literal["fast_local", "fast_cloud", "smart", "premium"]
TaskClass = Literal["command", "chat", "plan", "vision", "speech"]

TIER_ORDER: list[Tier] = ["fast_local", "fast_cloud", "smart", "premium"]

TIER_ROLE: dict[Tier, str] = {
    "fast_local": "fast",
    "fast_cloud": "fast",
    "smart": "smart",
    "premium": "smart",
}

LOCAL_PROVIDERS = frozenset({"lmstudio", "ollama", "dracula-local"})
FAST_CLOUD_PROVIDERS = frozenset({"groq", "gemini"})
SMART_PROVIDERS = frozenset({"gemini", "openai", "anthropic", "nvidia", "openrouter"})
PREMIUM_PROVIDERS = frozenset({"anthropic", "openai"})


@dataclass
class TierStats:
    calls: int = 0
    total_latency_ms: float = 0.0
    total_input_tokens: int = 0
    total_output_tokens: int = 0
    successes: int = 0
    escalations: int = 0

    @property
    def avg_latency_ms(self) -> float:
        return self.total_latency_ms / self.calls if self.calls else 0.0

    @property
    def success_rate(self) -> float:
        return self.successes / self.calls if self.calls else 0.0


def classify_task(
    text: str,
    *,
    has_tools: bool = True,
    has_images: bool = False,
    is_speech: bool = False,
) -> TaskClass:
    """Classify request structurally without regex heuristics over prose wording."""
    if has_images:
        return "vision"
    if is_speech:
        return "speech"
    from .core import nlu

    clean = (text or "").strip()
    if nlu.match(clean, "auto") is not None:
        return "command"
    if has_tools and len(clean.split()) > 16:
        return "plan"
    if has_tools and any(sep in clean for sep in ("\n", ";", " and then ", " then ")):
        return "plan"
    return "chat"


class ModelLadder:
    """Task-class tier routing with escalation triggered only by measured failure."""

    def __init__(self) -> None:
        self._stats: dict[Tier, TierStats] = defaultdict(TierStats)
        self._last_tier: Tier | None = None
        self._last_task_class: TaskClass = "chat"

    def select_tier(
        self,
        text: str,
        history_len: int = 0,
        has_tools: bool = True,
        *,
        task_class: TaskClass | None = None,
        local_caps: LocalModelCapabilities | None = None,
        has_images: bool = False,
        is_speech: bool = False,
    ) -> Tier:
        """Select initial tier from task class and local-model declared ownership."""
        tc = task_class or classify_task(text, has_tools=has_tools, has_images=has_images, is_speech=is_speech)
        self._last_task_class = tc

        if tc == "command":
            tier: Tier = "fast_local"
        elif tc in ("chat", "speech"):
            if local_caps is not None and tc in local_caps.tasks:
                tier = "fast_local"
            else:
                tier = "fast_cloud"
        elif tc == "vision":
            tier = "smart"
        else:  # "plan"
            tier = "smart" if history_len <= 25 else "premium"

        self._last_tier = tier
        return tier

    def should_escalate(
        self,
        completion: Completion,
        current_tier: Tier,
        *,
        validation_failed: bool = False,
        verifier_failed: bool = False,
        user_rejected: bool = False,
    ) -> Tier | None:
        """Escalate strictly on measured execution/validation failures (never reply wording)."""
        next_idx = TIER_ORDER.index(current_tier) + 1
        if next_idx >= len(TIER_ORDER):
            return None

        text = (completion.text or "").strip()
        tool_calls = completion.tool_calls or []
        parse_failed = bool(tool_calls and all(getattr(c, "parse_error", None) for c in tool_calls))
        empty_turn = not text and not tool_calls
        refused = getattr(completion, "stop", "end") == "refusal"

        if validation_failed or verifier_failed or user_rejected or parse_failed or empty_turn or refused:
            self._stats[current_tier].escalations += 1
            return TIER_ORDER[next_idx]
        return None

    def record_outcome(
        self,
        tier: Tier,
        latency_ms: float,
        input_tokens: int = 0,
        output_tokens: int = 0,
        success: bool = True,
    ) -> None:
        s = self._stats[tier]
        s.calls += 1
        s.total_latency_ms += latency_ms
        s.total_input_tokens += input_tokens
        s.total_output_tokens += output_tokens
        if success:
            s.successes += 1

    def tier_to_role(self, tier: Tier) -> str:
        """Map a ladder tier to the router's role string."""
        return TIER_ROLE.get(tier, "smart")

    def tier_preference(self, tier: Tier) -> dict[str, Any]:
        """Hints the router can use to pick a provider within a tier."""
        if tier == "fast_local":
            return {"prefer_local": True}
        if tier == "premium":
            return {"prefer_premium": True}
        return {}

    def stats(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for tier_name in TIER_ORDER:
            s = self._stats.get(tier_name)
            if s and s.calls > 0:
                out[tier_name] = {
                    "calls": s.calls,
                    "avg_latency_ms": round(s.avg_latency_ms, 1),
                    "success_rate": round(s.success_rate, 3),
                    "total_input_tokens": s.total_input_tokens,
                    "total_output_tokens": s.total_output_tokens,
                    "escalations": s.escalations,
                }
        return out

