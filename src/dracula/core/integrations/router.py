"""Deterministic routing between Dracula's existing tools and optional specialist engines.

Straightforward browser and desktop commands always stay on Dracula's existing tools.
Complex multi-step browser research or multi-app Windows workflows are flagged cleanly,
and when no specialist worker is enabled/available, dispatch returns an honest `unsupported`
result rather than faking execution or bypassing the Task Contract.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from ..contract import TaskContract, build_contract
from ..execute import run_bounded
from .models import RouteDecision, SpecialistRequest, SpecialistResult

if TYPE_CHECKING:
    from ...outcome_verify import OutcomeVerifier

_BROWSER_HINTS = re.compile(
    r"(?i)(?:\b(?:browser|chrome|edge|website|websites|web\s*pages?|urls?|https?://|search|kimi|google|forms?|tabs?|pages?|docs|documentation)\b|(?:[a-z0-9-]+\.)+(?:com|org|net|io|dev|ai|cn|edu|gov)\b)"
)
_COMPLEX_BROWSER_HINTS = re.compile(
    r"(?i)\b(compare|multi-?page|across\s+(?:pages|sites|tabs)|multiple\s+(?:pages|sites|results)|"
    r"research\s+and\s+compare|extract\s+from\s+(?:multiple|several)|paginate|fill\s+out\s+(?:the\s+)?multi)\b"
)
_DESKTOP_HINTS = re.compile(
    r"(?i)\b(window|notepad|word|excel|outlook|powerpoint|calculator|explorer|app|desktop|file|screenshot)\b"
)
_MULTI_APP_HINTS = re.compile(
    r"(?i)\b(across\s+(?:multiple\s+)?apps|multi-?app|between\s+\w+\s+and\s+\w+|"
    r"from\s+\w+\s+(?:to|into)\s+\w+|compare\s+in\s+\w+\s+and\s+\w+)\b"
)
_SIMPLE_DESKTOP_ONLY = re.compile(
    r"(?i)^\s*(?:open|launch|close|focus|minimize|maximize|mute|unmute|lock|volume|brightness|screenshot)\b"
)


_EXPLICIT_NOCA = re.compile(r"(?i)\b(?:use|with|via)\s+noca\b")


def classify_route(
    utterance: str,
    contract: TaskContract | None = None,
    *,
    browser_use_enabled: bool = False,
    ufo2_enabled: bool = False,
    noca_enabled: bool = False,
) -> RouteDecision:
    """Choose `dracula_tools`, `browser_use`, `ufo2`, or `noca` deterministically from the utterance."""
    text = (utterance or "").strip()
    if not text:
        return RouteDecision(engine="dracula_tools", reason="Empty utterance defaults to Dracula tools.")

    if _EXPLICIT_NOCA.search(text):
        return RouteDecision(
            engine="noca",
            reason=(
                "Explicitly routed to NOCA."
                if noca_enabled
                else "Requested NOCA, but NOCA is not enabled."
            ),
            complex_desktop=True,
            requires_specialist=True,
        )

    has_browser = bool(_BROWSER_HINTS.search(text))
    complex_browser = has_browser and bool(_COMPLEX_BROWSER_HINTS.search(text))
    if complex_browser:
        if browser_use_enabled:
            return RouteDecision(
                engine="browser_use",
                reason="Complex multi-step browser workflow routed to Browser Use.",
                complex_browser=True,
                requires_specialist=True,
            )
        return RouteDecision(
            engine="browser_use",
            reason="Complex multi-step browser workflow requires Browser Use (not enabled).",
            complex_browser=True,
            requires_specialist=True,
        )

    has_desktop = bool(_DESKTOP_HINTS.search(text))
    multi_app = bool(_MULTI_APP_HINTS.search(text)) and not _SIMPLE_DESKTOP_ONLY.match(text)
    if (has_desktop or multi_app) and multi_app:
        if noca_enabled and not ufo2_enabled:
            return RouteDecision(
                engine="noca",
                reason="Multi-application Windows workflow routed to NOCA.",
                complex_desktop=True,
                requires_specialist=True,
            )
        return RouteDecision(
            engine="ufo2",
            reason=(
                "Multi-application Windows workflow routed to UFO²."
                if ufo2_enabled
                else "Multi-application Windows workflow requires UFO² (not enabled)."
            ),
            complex_desktop=True,
            requires_specialist=True,
        )

    return RouteDecision(
        engine="dracula_tools",
        reason="Task is covered directly by Dracula's existing tools.",
        complex_browser=False,
        complex_desktop=False,
        requires_specialist=False,
    )


def build_specialist_request(
    utterance: str,
    contract: TaskContract | None = None,
    *,
    max_steps: int = 8,
    timeout_seconds: int = 90,
    approval_grant_id: str | None = None,
) -> SpecialistRequest:
    """Build a bounded SpecialistRequest strictly from the Task Contract."""
    active = contract or build_contract(utterance)
    return SpecialistRequest(
        task_id=uuid.uuid4().hex[:16],
        contract_id=active.id,
        objective=active.utterance,
        allowed_domains=sorted(active.allowed_domains),
        allowed_apps=sorted(active.allowed_apps),
        allowed_effects=sorted(active.allowed_effects),
        max_steps=min(max_steps, active.max_steps),
        timeout_seconds=timeout_seconds,
        approval_grant_id=approval_grant_id,
    )


SpecialistRunner = Callable[[SpecialistRequest], Awaitable[SpecialistResult]]


async def dispatch_specialist(
    utterance: str,
    contract: TaskContract,
    *,
    browser_runner: SpecialistRunner | None = None,
    ufo2_runner: SpecialistRunner | None = None,
    noca_runner: SpecialistRunner | None = None,
    timeout_seconds: int = 90,
    budget_seconds: float | None = None,
    approval_grant_id: str | None = None,
    verifier: OutcomeVerifier | None = None,
) -> tuple[RouteDecision, SpecialistResult]:
    """Route and optionally invoke a specialist under `run_bounded` cancellation/timeout.

    Never fakes success: if a specialist is needed but unconfigured, returns `status='unsupported'`.
    """
    decision = classify_route(
        utterance,
        contract,
        browser_use_enabled=browser_runner is not None,
        ufo2_enabled=ufo2_runner is not None,
        noca_enabled=noca_runner is not None,
    )
    req = build_specialist_request(
        utterance,
        contract,
        timeout_seconds=timeout_seconds,
        approval_grant_id=approval_grant_id,
    )
    if decision.engine == "dracula_tools":
        return decision, SpecialistResult(
            task_id=req.task_id,
            engine="dracula_tools",
            status="unsupported",
            summary="Use Dracula's built-in tools directly; no external specialist needed.",
        )

    runners: dict[str, SpecialistRunner | None] = {
        "browser_use": browser_runner,
        "ufo2": ufo2_runner,
        "noca": noca_runner,
    }
    runner = runners.get(decision.engine)
    if runner is None:
        return decision, SpecialistResult(
            task_id=req.task_id,
            engine=decision.engine,
            status="unsupported",
            summary=f"Optional specialist {decision.engine} is not configured.",
            error="specialist_unavailable",
        )

    budget = float(req.timeout_seconds) if budget_seconds is None else float(budget_seconds)
    result = await run_bounded(runner(req), budget)
    # Never report verified if the worker produced no evidence (AGENT_INTEGRATION_PLAN.md §6.2 / §10).
    if result.status == "verified" and not result.evidence:
        return decision, result.model_copy(
            update={
                "status": "failed",
                "error": "missing_evidence",
                "summary": f"{result.summary} (rejected: specialist returned no verifiable evidence)",
            }
        )
    if verifier is not None and result.status == "verified":
        await verifier.verify(f"specialist:{decision.engine}", req.model_dump(), result.model_dump())
    return decision, result
