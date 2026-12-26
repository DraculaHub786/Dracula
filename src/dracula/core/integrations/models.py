"""Common bounded task request/result contracts for specialist engines (AGENT_INTEGRATION_PLAN.md §6)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Engine = Literal["dracula_tools", "browser_use", "ufo2", "noca"]
SpecialistStatus = Literal["verified", "failed", "unsupported", "needs_user_input", "cancelled"]


class SpecialistRequest(BaseModel):
    """Bounded request passed from Dracula to an optional specialist worker."""

    model_config = ConfigDict(frozen=True)

    task_id: str = Field(min_length=1, max_length=64)
    contract_id: str = Field(min_length=1, max_length=64)
    objective: str = Field(min_length=1, max_length=2000)
    allowed_domains: list[str] = Field(default_factory=list)
    allowed_apps: list[str] = Field(default_factory=list)
    allowed_effects: list[str] = Field(default_factory=list)
    max_steps: int = Field(8, ge=1, le=25)
    timeout_seconds: int = Field(90, ge=5, le=900)
    approval_grant_id: str | None = None


class SpecialistEvidence(BaseModel):
    """Verifiable evidence returned by a specialist worker (URL, window title, file path)."""

    model_config = ConfigDict(frozen=True)

    type: str = Field(min_length=1, max_length=40)
    value: str = Field(min_length=1, max_length=2000)


class SpecialistResult(BaseModel):
    """Normalized outcome returned to Dracula's verifier and audit pipeline."""

    model_config = ConfigDict(frozen=True)

    task_id: str
    engine: Engine
    status: SpecialistStatus
    summary: str
    evidence: list[SpecialistEvidence] = Field(default_factory=list)
    artifacts: list[str] = Field(default_factory=list)
    actions_performed: list[str] = Field(default_factory=list)
    needs_user_input: bool = False
    error: str | None = None


class RouteDecision(BaseModel):
    """Deterministic routing outcome for one user request."""

    model_config = ConfigDict(frozen=True)

    engine: Engine
    reason: str
    complex_browser: bool = False
    complex_desktop: bool = False
    requires_specialist: bool = False
