"""Specialist integration contracts and deterministic tool routing (AGENT_INTEGRATION_PLAN.md)."""

from __future__ import annotations

from .browser_use import BrowserUseAdapter
from .models import (
    Engine,
    RouteDecision,
    SpecialistEvidence,
    SpecialistRequest,
    SpecialistResult,
    SpecialistStatus,
)
from .noca import NocaAdapter
from .router import build_specialist_request, classify_route, dispatch_specialist
from .ufo2 import UFO2Adapter

__all__ = [
    "BrowserUseAdapter",
    "Engine",
    "NocaAdapter",
    "RouteDecision",
    "SpecialistEvidence",
    "SpecialistRequest",
    "SpecialistResult",
    "SpecialistStatus",
    "UFO2Adapter",
    "build_specialist_request",
    "classify_route",
    "dispatch_specialist",
]
