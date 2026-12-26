"""Unit tests for the optional NVIDIA NOCA adapter and routing (DEC-026)."""

from __future__ import annotations

import asyncio
import json

import pytest

from dracula import host
from dracula.core.contract import build_contract
from dracula.core.integrations import NocaAdapter, SpecialistRequest, classify_route, dispatch_specialist
from dracula.orchestrator import Orchestrator


def test_noca_routing_explicit_and_multi_app() -> None:
    d_explicit = classify_route("use NOCA to copy results from Chrome to Notepad", noca_enabled=True)
    assert d_explicit.engine == "noca"
    assert d_explicit.requires_specialist is True

    d_multi = classify_route("copy summary from Chrome into Notepad", noca_enabled=True, ufo2_enabled=False)
    assert d_multi.engine == "noca"

    d_default = classify_route("copy summary from Chrome into Notepad")
    assert d_default.engine == "ufo2"
    assert not classify_route("open notepad").requires_specialist


def test_noca_disabled_by_default_and_blocked_in_local_mode() -> None:
    orch = Orchestrator.__new__(Orchestrator)
    orch.browser_use = type("B", (), {"worker_python": type("P", (), {"is_file": lambda self: False})()})()
    orch.ufo2 = type("U", (), {"worker_python": type("P", (), {"is_file": lambda self: False})()})()
    orch.noca = NocaAdapter()
    assert orch._specialist_enabled({}, "noca") is False
    assert orch._specialist_enabled({"specialists": {"noca": True}, "privacy_mode": "local"}, "noca") is False
    assert orch._specialist_enabled({"specialists": {"noca": True}, "privacy_mode": "hybrid"}, "noca") is host.IS_WINDOWS


@pytest.mark.skipif(not host.IS_WINDOWS, reason="NOCA Windows adapter is Windows-only")
def test_noca_adapter_hostile_query_stays_one_arg_and_redacts_secrets() -> None:
    seen: list[tuple[str, ...]] = []
    states = iter(["running", "completed"])

    async def fake_runner(*args: str, timeout: float = 30.0) -> tuple[int, str]:
        seen.append(args)
        if args[:2] == ("task", "start"):
            return 0, "started"
        if args[:2] == ("task", "status"):
            return 0, json.dumps({"status": next(states)})
        if args[:2] == ("task", "result"):
            return 0, "done key=nvapi-1234567890abcdefghijklmnop"
        return 0, "ok"

    hostile = "hello; rm -rf / && $(whoami)"
    adapter = NocaAdapter(runner=fake_runner, poll_interval_s=0.05)
    req = SpecialistRequest(
        task_id="t1",
        contract_id="c1",
        objective=hostile,
        approval_grant_id="grant-1",
    )
    res = asyncio.run(adapter.run_bounded_task(req))
    assert res.status == "verified"
    assert "nvapi-1234567890" not in res.summary
    start_args = seen[0]
    assert start_args[-2:] == ("--query", hostile)


@pytest.mark.skipif(not host.IS_WINDOWS, reason="NOCA Windows adapter is Windows-only")
def test_noca_refuses_self_target_and_missing_approval_and_unknown_status() -> None:
    calls: list[tuple[str, ...]] = []

    async def fake_runner(*args: str, timeout: float = 30.0) -> tuple[int, str]:
        calls.append(args)
        if args[:2] == ("task", "status"):
            return 0, json.dumps({"status": "mystery_state"})
        return 0, "ok"

    adapter = NocaAdapter(runner=fake_runner, poll_interval_s=0.05)
    req_no_grant = SpecialistRequest(task_id="t2", contract_id="c1", objective="Open Notepad")
    assert asyncio.run(adapter.run_bounded_task(req_no_grant)).error == "approval_required"

    req_self = SpecialistRequest(task_id="t3", contract_id="c1", objective="Click Dracula window", approval_grant_id="g")
    assert asyncio.run(adapter.run_bounded_task(req_self)).error == "self_target_refused"

    req_unk = SpecialistRequest(task_id="t4", contract_id="c1", objective="Open Notepad", approval_grant_id="g")
    res_unk = asyncio.run(adapter.run_bounded_task(req_unk))
    assert res_unk.status == "failed"
    assert res_unk.error == "unknown_status"
    assert any(c[:2] == ("task", "stop") for c in calls)


@pytest.mark.skipif(not host.IS_WINDOWS, reason="NOCA Windows adapter is Windows-only")
def test_noca_feedback_relay_denies_and_stops_task() -> None:
    calls: list[tuple[str, ...]] = []

    async def fake_runner(*args: str, timeout: float = 30.0) -> tuple[int, str]:
        calls.append(args)
        if args[:2] == ("task", "status"):
            return 0, json.dumps({"status": "awaiting_feedback"})
        if args[:3] == ("task", "feedback", "list"):
            return 0, json.dumps([{"request_id": "fb-1", "tool": "powershell", "args": {"cmd": "dir"}}])
        return 0, "ok"

    async def deny_cb(req_id: str, tool: str, args: dict) -> bool:
        assert req_id == "fb-1"
        assert tool == "powershell"
        return False

    adapter = NocaAdapter(runner=fake_runner, poll_interval_s=0.05)
    req = SpecialistRequest(task_id="t5", contract_id="c1", objective="Open Notepad", approval_grant_id="g")
    res = asyncio.run(adapter.run_bounded_task(req, on_feedback=deny_cb))
    assert res.status == "cancelled"
    assert res.error == "approval_denied"
    assert any(c[:2] == ("task", "respond") and "deny" in c for c in calls)
    assert any(c[:2] == ("task", "stop") for c in calls)


def test_dispatch_specialist_routes_to_noca_runner_only() -> None:
    async def noca_ok(req: SpecialistRequest):
        from dracula.core.integrations import SpecialistEvidence, SpecialistResult

        return SpecialistResult(
            task_id=req.task_id,
            engine="noca",
            status="verified",
            summary="NOCA reports done.",
            evidence=[SpecialistEvidence(type="noca_status", value="completed")],
        )

    contract = build_contract("use NOCA to copy notes from Chrome to Notepad")
    decision, res = asyncio.run(dispatch_specialist(contract.utterance, contract, noca_runner=noca_ok))
    assert decision.engine == "noca"
    assert res.status == "verified"
