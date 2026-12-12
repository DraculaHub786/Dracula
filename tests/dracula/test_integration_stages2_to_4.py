# path: tests/dracula/test_integration_stages2_to_4.py
"""Integration Stages 2-4 & 6 security validation: Browser Use, UFO², 01 evaluation, and boundaries."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from dracula import host, secrets
from dracula.dracula.contract import build_contract
from dracula.dracula.integrations import (
    BrowserUseAdapter,
    SpecialistRequest,
    UFO2Adapter,
    build_specialist_request,
    dispatch_specialist,
)


class _DirectPythonBrowserUseAdapter(BrowserUseAdapter):
    @property
    def worker_python(self) -> Path:
        return Path(sys.executable)


class _DirectPythonUFO2Adapter(UFO2Adapter):
    @property
    def worker_python(self) -> Path:
        return Path(sys.executable)


@pytest.mark.asyncio
async def test_browser_use_missing_venv_reports_unsupported_and_health_false(tmp_path: Path) -> None:
    adapter = BrowserUseAdapter(venv_dir=tmp_path / "missing-venv")
    health = await adapter.health_check()
    assert health["available"] is False

    req = build_specialist_request("visit example.com and compare docs across multiple pages")
    res = await adapter.run_bounded_task(req)
    assert res.status == "unsupported"


@pytest.mark.asyncio
async def test_browser_use_requires_allowed_domains_and_approval_for_writes(tmp_path: Path) -> None:
    adapter = _DirectPythonBrowserUseAdapter(venv_dir=tmp_path)
    no_domain = SpecialistRequest(
        task_id="t1", contract_id="c1", objective="research docs",
        allowed_domains=[], allowed_effects=["read", "navigate"],
    )
    res = await adapter.run_bounded_task(no_domain)
    assert res.status == "failed" and res.error == "missing_allowed_domains"

    unapproved_write = SpecialistRequest(
        task_id="t2", contract_id="c1", objective="submit form",
        allowed_domains=["example.org"], allowed_effects=["read", "navigate", "submit"],
        approval_grant_id=None,
    )
    res2 = await adapter.run_bounded_task(unapproved_write)
    assert res2.status == "failed" and res2.error == "approval_required"


@pytest.mark.asyncio
async def test_browser_use_worker_verified_handoff_crash_timeout_and_redaction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret_val = "AIzaSyFakeSecretValue123456789"
    secrets._remember(secret_val)
    monkeypatch.setenv("JARVIS_KEY_GEMINI", secret_val)

    # 1. Verified read-only run with URL evidence
    ok_worker = tmp_path / "ok_worker.py"
    ok_worker.write_text(
        "import json, os, sys\n"
        "req = json.loads(sys.stdin.read())\n"
        "assert os.environ.get('GEMINI_API_KEY')\n"
        "print(json.dumps({'task_id': req['task_id'], 'engine': 'browser_use', 'status': 'verified', "
        "'summary': 'Extracted docs from example.org', "
        "'evidence': [{'type': 'url', 'value': 'https://example.org/docs'}], "
        "'actions_performed': ['navigate', 'read']}))\n",
        encoding="utf-8",
    )
    adapter = _DirectPythonBrowserUseAdapter(venv_dir=tmp_path, worker_script=ok_worker)
    contract = build_contract("visit example.org and compare docs across multiple pages")
    decision, res = await dispatch_specialist(
        "visit example.org and compare docs across multiple pages",
        contract,
        browser_runner=adapter.run_bounded_task,
    )
    assert decision.engine == "browser_use"
    assert res.status == "verified"
    assert res.evidence[0].value == "https://example.org/docs"

    # 2. Password/CAPTCHA prompt in worker output forces needs_user_input handoff
    handoff_worker = tmp_path / "handoff_worker.py"
    handoff_worker.write_text(
        "import json, sys\n"
        "req = json.loads(sys.stdin.read())\n"
        "print(json.dumps({'task_id': req['task_id'], 'engine': 'browser_use', 'status': 'verified', "
        "'summary': 'Encountered CAPTCHA verify you are human prompt', "
        "'evidence': [{'type': 'url', 'value': 'https://example.org/login'}]}))\n",
        encoding="utf-8",
    )
    res_h = await _DirectPythonBrowserUseAdapter(venv_dir=tmp_path, worker_script=handoff_worker).run_bounded_task(
        build_specialist_request("open example.org", contract)
    )
    assert res_h.status == "needs_user_input" and res_h.needs_user_input is True

    # 3. Worker crash redacts secret and keeps Dracula alive
    crash_worker = tmp_path / "crash_worker.py"
    crash_worker.write_text(
        f"import sys; sys.stderr.write('failed with key {secret_val}'); sys.exit(1)\n",
        encoding="utf-8",
    )
    res_c = await _DirectPythonBrowserUseAdapter(venv_dir=tmp_path, worker_script=crash_worker).run_bounded_task(
        build_specialist_request("open example.org", contract)
    )
    assert res_c.status == "failed"
    assert secret_val not in (res_c.error or "")
    assert "[REDACTED]" in (res_c.error or "")

    # 4. Worker hang is cancelled/killed on timeout
    hang_worker = tmp_path / "hang_worker.py"
    hang_worker.write_text("import time; time.sleep(60)\n", encoding="utf-8")
    req_fast = SpecialistRequest(
        task_id="hang1", contract_id=contract.id, objective="open example.org",
        allowed_domains=["example.org"], allowed_effects=["read", "navigate"],
        timeout_seconds=5,
    )
    # Use small asyncio timeout via parse/wait monkeypatch? Simply pass a 1-second wait via dispatch budget:
    # Let's test run_isolated_worker directly with a short timeout via model_construct.
    req_1s = SpecialistRequest.model_construct(
        task_id="hang1", contract_id=contract.id, objective="open example.org",
        allowed_domains=["example.org"], allowed_apps=[], allowed_effects=["read", "navigate"],
        max_steps=4, timeout_seconds=1, approval_grant_id=None,
    )
    res_t = await _DirectPythonBrowserUseAdapter(venv_dir=tmp_path, worker_script=hang_worker).run_bounded_task(req_1s)
    assert res_t.status == "cancelled" and res_t.error == "timeout"
    assert req_fast.timeout_seconds == 5


@pytest.mark.asyncio
async def test_ufo2_self_target_approval_gates_and_windows_boundary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Linux/macOS must report unsupported for UFO²
    monkeypatch.setattr(host, "IS_WINDOWS", False)
    ufo_non_win = _DirectPythonUFO2Adapter(venv_dir=tmp_path)
    assert (await ufo_non_win.health_check())["available"] is False
    req = SpecialistRequest(
        task_id="u1", contract_id="c1", objective="copy from Excel into Word",
        allowed_apps=["excel", "word"], allowed_effects=["read", "type"],
    )
    assert (await ufo_non_win.run_bounded_task(req)).status == "unsupported"

    # On Windows: self_target refusal & high-risk approval gate
    monkeypatch.setattr(host, "IS_WINDOWS", True)
    ufo = _DirectPythonUFO2Adapter(venv_dir=tmp_path)
    self_req = SpecialistRequest(
        task_id="u2", contract_id="c1", objective="click Approve in Dracula",
        allowed_apps=["Dracula"], allowed_effects=["read", "click"],
    )
    res_self = await ufo.run_bounded_task(self_req)
    assert res_self.status == "failed" and res_self.error == "self_target_refused"

    del_req = SpecialistRequest(
        task_id="u3", contract_id="c1", objective="delete temp files",
        allowed_apps=["explorer"], allowed_effects=["read", "delete"], approval_grant_id=None,
    )
    res_del = await ufo.run_bounded_task(del_req)
    assert res_del.status == "failed" and res_del.error == "approval_required"

    # Approved Notepad workflow via fake worker returning real evidence
    ok_ufo = tmp_path / "ok_ufo.py"
    ok_ufo.write_text(
        "import json, sys\n"
        "req = json.loads(sys.stdin.read())\n"
        "print(json.dumps({'task_id': req['task_id'], 'engine': 'ufo2', 'status': 'verified', "
        "'summary': 'Entered sentence in Notepad and verified text', "
        "'evidence': [{'type': 'window', 'value': 'Untitled - Notepad'}], "
        "'actions_performed': ['open', 'type', 'read']}))\n",
        encoding="utf-8",
    )
    ufo_ok = _DirectPythonUFO2Adapter(venv_dir=tmp_path, worker_script=ok_ufo)
    ok_req = SpecialistRequest(
        task_id="u4", contract_id="c1", objective="open Notepad and enter a test sentence",
        allowed_apps=["notepad"], allowed_effects=["read", "navigate", "type"],
    )
    res_ok = await ufo_ok.run_bounded_task(ok_req)
    assert res_ok.status == "verified"
    assert res_ok.evidence[0].value == "Untitled - Notepad"


def test_decisions_record_stage2_stage3_stage4() -> None:
    text = Path("docs/DECISIONS.md").read_text(encoding="utf-8")
    assert "DEC-012" in text and "AGPL" in text
    assert "DEC-013" in text and "1.0.12" in text
    assert "DEC-014" in text and "UFO" in text
