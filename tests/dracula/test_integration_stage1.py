# path: tests/dracula/test_integration_stage1.py
"""Integration Stage 1: deterministic routing, contract IDs, cancellation, and ULTRON hygiene patterns."""

from __future__ import annotations

import asyncio

import pytest

from dracula.dracula.contract import build_contract
from dracula.dracula.execute import ToolTimeout
from dracula.dracula.integrations import (
    SpecialistEvidence,
    SpecialistRequest,
    SpecialistResult,
    build_specialist_request,
    classify_route,
    dispatch_specialist,
)
from dracula.orchestrator import Orchestrator, Run
from dracula.policy import normalise_web_url
from dracula.providers.base import ToolCall
from dracula.providers.router import Router
from dracula.store import Store
from dracula.tools.registry import schemas, strip_declaration_meta


@pytest.mark.parametrize("utterance", [
    "open Chrome and search kimi",
    "open https://docs.python.org",
    "read this web page",
    "open notepad",
    "mute volume",
    "focus Chrome window",
    "take a screenshot",
])
def test_simple_browser_and_desktop_tasks_stay_on_dracula_tools(utterance: str) -> None:
    decision = classify_route(utterance, browser_use_enabled=True, ufo2_enabled=True)
    assert decision.engine == "dracula_tools"
    assert decision.requires_specialist is False


def test_complex_browser_and_multi_app_desktop_are_distinguished() -> None:
    b = classify_route(
        "open Chrome, search the latest documentation, and compare results across multiple pages",
        browser_use_enabled=True,
    )
    assert b.engine == "browser_use" and b.complex_browser is True and b.requires_specialist is True

    d = classify_route(
        "copy the summary from Excel into Outlook across apps",
        ufo2_enabled=True,
    )
    assert d.engine == "ufo2" and d.complex_desktop is True and d.requires_specialist is True


@pytest.mark.asyncio
async def test_no_external_engine_is_called_for_dracula_supported_tasks() -> None:
    called = []

    async def fail_runner(req: SpecialistRequest) -> SpecialistResult:
        called.append(req.engine if hasattr(req, "engine") else "called")
        return SpecialistResult(task_id=req.task_id, engine="browser_use", status="verified", summary="ok")

    contract = build_contract("open Chrome and search kimi")
    decision, result = await dispatch_specialist(
        "open Chrome and search kimi",
        contract,
        browser_runner=fail_runner,
        ufo2_runner=fail_runner,
    )
    assert decision.engine == "dracula_tools"
    assert result.status == "unsupported"
    assert called == []


@pytest.mark.asyncio
async def test_unconfigured_specialist_returns_honest_unsupported() -> None:
    contract = build_contract("open Chrome and compare results across multiple pages")
    decision, result = await dispatch_specialist(
        "open Chrome and compare results across multiple pages",
        contract,
    )
    assert decision.engine == "browser_use"
    assert result.status == "unsupported"
    assert result.error == "specialist_unavailable"


@pytest.mark.asyncio
async def test_specialist_verified_without_evidence_is_rejected() -> None:
    async def no_evidence_runner(req: SpecialistRequest) -> SpecialistResult:
        return SpecialistResult(task_id=req.task_id, engine="browser_use", status="verified", summary="claimed done")

    contract = build_contract("open Chrome and compare docs across multiple pages")
    _, result = await dispatch_specialist(
        "open Chrome and compare docs across multiple pages",
        contract,
        browser_runner=no_evidence_runner,
    )
    assert result.status == "failed"
    assert result.error == "missing_evidence"


@pytest.mark.asyncio
async def test_specialist_request_carries_contract_id_and_respects_timeout() -> None:
    contract = build_contract("open Chrome and compare docs across multiple pages")
    req = build_specialist_request("open Chrome and compare docs across multiple pages", contract)
    assert req.contract_id == contract.id

    async def slow_runner(r: SpecialistRequest) -> SpecialistResult:
        await asyncio.sleep(5)
        return SpecialistResult(
            task_id=r.task_id,
            engine="browser_use",
            status="verified",
            summary="done",
            evidence=[SpecialistEvidence(type="url", value="https://example.com")],
        )

    with pytest.raises(ToolTimeout):
        await dispatch_specialist(
            "open Chrome and compare docs across multiple pages",
            contract,
            browser_runner=slow_runner,
            budget_seconds=0.05,
        )


@pytest.mark.asyncio
async def test_orchestrator_tool_dispatch_carries_contract_id(tmp_path) -> None:
    store = Store(tmp_path / "orch.db")
    events: list[dict] = []

    async def broadcast(payload: dict) -> None:
        events.append(payload)

    orch = Orchestrator(store, Router(store.get_settings), broadcast)
    run = Run(conversation_id=store.new_conversation(), id="run1")
    opened = run.gate.open_for("show system status")
    await orch._execute(run, ToolCall(id="call1", name="system_status", args={}))
    started = [e for e in events if e.get("type") == "tool.start"]
    assert len(started) == 1
    assert started[0]["contract_id"] == opened.id
    assert started[0]["engine"] == "dracula_tools"


def test_ultron_hygiene_url_punctuation_and_schema_meta_stripping() -> None:
    assert normalise_web_url("https://example.com.") == "https://example.com"
    assert normalise_web_url("example.org,") == "https://example.org"

    cleaned = strip_declaration_meta([{"name": "x", "tier": "core", "brief": "short", "parameters": {}}])
    assert cleaned == [{"name": "x", "parameters": {}}]
    for s in schemas():
        assert not ({"tier", "brief", "engine", "specialist"} & set(s))
