# path: tests/dracula/test_integration_stage5_and_workers.py
"""Integration Stages 5-6 & Stage 1-10 gap verification: Orchestrator wiring, workers, kill switch, audit, T1.10, T2.7."""

from __future__ import annotations

import asyncio
import importlib.util
import sys
import types
from pathlib import Path
from types import SimpleNamespace

import pytest

from dracula import host
from dracula.config import ROOT
from dracula.dracula import nlu, self_target
from dracula.dracula.integrations import BrowserUseAdapter, UFO2Adapter
from dracula.dracula.integrations.workers import browser_use_worker, ufo2_worker
from dracula.gateway import Hub
from dracula.orchestrator import Orchestrator
from dracula.providers.base import Completion, ToolCall
from dracula.providers.router import Route, Router
from dracula.store import Store
from dracula.tools.registry import OFFERED


class _DirectBrowserAdapter(BrowserUseAdapter):
    @property
    def worker_python(self) -> Path:
        return Path(sys.executable)


class _DirectUFO2Adapter(UFO2Adapter):
    @property
    def worker_python(self) -> Path:
        return Path(sys.executable)


@pytest.mark.asyncio
async def test_orchestrator_routes_complex_browser_tracks_audit_and_forwards_gemini_model(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    worker = tmp_path / "bu_ok.py"
    worker.write_text(
        "import json, os, sys\n"
        "req = json.loads(sys.stdin.read())\n"
        "assert os.environ.get('DRACULA_GEMINI_MODEL') == 'gemini-2.5-pro'\n"
        "print(json.dumps({'task_id': req['task_id'], 'engine': 'browser_use', 'status': 'verified', "
        "'summary': 'Compared example.org docs across pages', "
        "'evidence': [{'type': 'url', 'value': 'https://example.org/docs'}], "
        "'actions_performed': ['navigate', 'read']}))\n",
        encoding="utf-8",
    )

    store = Store(tmp_path / "orch.db")
    store.update_settings({"models": {"gemini": "gemini-2.5-pro"}, "specialists": {"browser_use": True}})
    events: list[dict] = []

    async def broadcast(payload: dict) -> None:
        events.append(payload)

    orch = Orchestrator(
        store,
        Router(store.get_settings),
        broadcast,
        browser_use=_DirectBrowserAdapter(venv_dir=tmp_path, worker_script=worker),
    )
    try:
        await orch.submit("open example.org and compare results across multiple pages")
        assert orch._task is not None
        await orch._task

        started = [e for e in events if e.get("type") == "tool.start"]
        ended = [e for e in events if e.get("type") == "tool.end"]
        assert len(started) == 1
        assert started[0]["engine"] == "browser_use"
        assert started[0]["contract_id"]
        assert ended and ended[0]["status"] == "ok"

        rows, _ = store.query_audit(limit=10)
        assert len(rows) == 1
        assert rows[0]["engine"] == "browser_use"
        assert rows[0]["contract_id"] == started[0]["contract_id"]
        assert rows[0]["status"] == "ok"
        assert orch.verifier.stats()["total"] >= 1
    finally:
        store.close()


@pytest.mark.asyncio
async def test_orchestrator_cancel_kills_active_specialist_worker(tmp_path: Path) -> None:
    hang = tmp_path / "hang_worker.py"
    hang.write_text("import time; time.sleep(60)\n", encoding="utf-8")

    store = Store(tmp_path / "cancel.db")
    store.update_settings({"specialists": {"browser_use": True}})
    events: list[dict] = []

    async def broadcast(payload: dict) -> None:
        events.append(payload)

    orch = Orchestrator(
        store,
        Router(store.get_settings),
        broadcast,
        browser_use=_DirectBrowserAdapter(venv_dir=tmp_path, worker_script=hang),
    )
    try:
        await orch.submit("open example.org and compare docs across multiple pages")
        # Wait until the specialist subprocess has registered its active task ID.
        for _ in range(40):
            if orch._active_specialist is not None:
                break
            await asyncio.sleep(0.05)
        assert orch._active_specialist is not None

        cancelled = await asyncio.wait_for(orch.cancel("Kill switch pressed."), timeout=3.0)
        assert cancelled is True
        assert orch._active_specialist is None
        assert any(e.get("type") == "assistant.done" and e.get("cancelled") for e in events)
    finally:
        store.close()


@pytest.mark.asyncio
async def test_orchestrator_routes_ufo2_when_windows_and_approved(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(host, "IS_WINDOWS", True)
    ufo_worker = tmp_path / "ufo_ok.py"
    ufo_worker.write_text(
        "import json, sys\n"
        "req = json.loads(sys.stdin.read())\n"
        "print(json.dumps({'task_id': req['task_id'], 'engine': 'ufo2', 'status': 'verified', "
        "'summary': 'Copied summary from Notepad into Word', "
        "'evidence': [{'type': 'window', 'value': 'Document1 - Word'}], "
        "'actions_performed': ['read', 'type']}))\n",
        encoding="utf-8",
    )
    store = Store(tmp_path / "ufo.db")
    store.update_settings({"specialists": {"ufo2": True}})
    events: list[dict] = []

    async def broadcast(payload: dict) -> None:
        events.append(payload)

    orch = Orchestrator(
        store,
        Router(store.get_settings),
        broadcast,
        ufo2=_DirectUFO2Adapter(venv_dir=tmp_path, worker_script=ufo_worker),
    )
    try:
        await orch.submit("copy summary from Notepad into Word across apps")
        assert orch._task is not None
        await orch._task
        started = [e for e in events if e.get("type") == "tool.start"]
        assert started and started[0]["engine"] == "ufo2"
        rows, _ = store.query_audit(limit=5)
        assert rows[0]["engine"] == "ufo2"
    finally:
        store.close()


def test_browser_use_worker_enforces_model_and_allowed_effects(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, object] = {}

    class FakeHistory:
        def __init__(self, actions, urls, judgement=None) -> None:
            self._actions = actions
            self._urls = urls
            self.judgement = judgement

        def action_names(self):
            return self._actions

        def urls(self):
            return self._urls

        def final_result(self):
            return "Read example.org cleanly"

    class FakeBrowser:
        def __init__(self, *args, **kwargs) -> None:
            seen["browser_kwargs"] = kwargs

    class FakeChatGoogle:
        def __init__(self, model: str) -> None:
            seen["model"] = model

    def make_fake_agent(actions, urls, judgement=None):
        class FakeAgent:
            def __init__(self, *args, **kwargs) -> None:
                seen["agent_task"] = kwargs["task"]

            async def run(self, max_steps: int = 8, timeout: int = 90):
                return FakeHistory(actions, urls, judgement)

        return FakeAgent

    fake_mod = types.ModuleType("browser_use")
    fake_mod.Browser = FakeBrowser
    fake_mod.ChatGoogle = FakeChatGoogle
    fake_mod.Agent = make_fake_agent(["submit_form"], ["https://example.org/done"])
    monkeypatch.setitem(sys.modules, "browser_use", fake_mod)
    monkeypatch.setenv("DRACULA_GEMINI_MODEL", "gemini-2.5-pro")

    # 1. Submit outside allowed_effects is blocked inside browser_use_worker.py
    blocked = browser_use_worker._run_browser_use(
        {
            "task_id": "t1",
            "objective": "type summary",
            "allowed_domains": ["example.org"],
            "allowed_effects": ["read", "navigate", "type"],
        }
    )
    assert seen["model"] == "gemini-2.5-pro"
    assert blocked["status"] == "failed" and blocked["error"] == "effect_violation"

    # 2. Read-only run returns verified evidence
    fake_mod.Agent = make_fake_agent(["go_to_url", "extract_content"], ["https://example.org/docs"])
    ok = browser_use_worker._run_browser_use(
        {
            "task_id": "t2",
            "objective": "read docs",
            "allowed_domains": ["example.org"],
            "allowed_effects": ["read", "navigate"],
        }
    )
    assert ok["status"] == "verified"
    assert ok["evidence"][0]["value"] == "https://example.org/docs"


def test_ufo2_worker_collects_evidence_and_guards_dracula_window(monkeypatch: pytest.MonkeyPatch) -> None:
    if sys.platform != "win32":
        pytest.skip("Windows-only ufo2_worker test")

    state: dict[str, object] = {"sessions": []}

    class FakeSessionFactory:
        def create_session(self, **kwargs):
            return state["sessions"]

    class FakeSessionPool:
        def __init__(self, sessions) -> None:
            self.sessions = sessions

        async def run_all(self) -> None:
            return None

    fake_pkg = types.ModuleType("ufo")
    fake_mod_pkg = types.ModuleType("ufo.module")
    fake_sp = types.ModuleType("ufo.module.session_pool")
    fake_sp.SessionFactory = FakeSessionFactory
    fake_sp.SessionPool = FakeSessionPool
    monkeypatch.setitem(sys.modules, "ufo", fake_pkg)
    monkeypatch.setitem(sys.modules, "ufo.module", fake_mod_pkg)
    monkeypatch.setitem(sys.modules, "ufo.module.session_pool", fake_sp)

    # 1. Self-targeting Dracula UI is refused
    state["sessions"] = [SimpleNamespace(application_window="Dracula — Approval", result="clicked", steps=["click"])]
    self_res = ufo2_worker._run_ufo2({"task_id": "u1", "objective": "click", "allowed_apps": ["notepad"]})
    assert self_res["status"] == "failed" and self_res["error"] == "self_target_refused"

    # 2. Real external window evidence returns verified
    state["sessions"] = [SimpleNamespace(application_window="Untitled - Notepad", result="Typed note", steps=["type"])]
    ok_res = ufo2_worker._run_ufo2({"task_id": "u2", "objective": "write", "allowed_apps": ["notepad"]})
    assert ok_res["status"] == "verified"
    assert ok_res["evidence"][0]["value"] == "Untitled - Notepad"


@pytest.mark.asyncio
async def test_run_headless_broadcasts_contract_id_and_engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = Store(tmp_path / "headless.db")
    events: list[dict] = []

    async def broadcast(payload: dict) -> None:
        events.append(payload)

    orch = Orchestrator(store, Router(store.get_settings), broadcast)
    turns = iter([
        (Completion(text="", tool_calls=[ToolCall(id="hc1", name="system_status", args={})]), Route("lmstudio", "local")),
        (Completion(text="All good.", tool_calls=[]), Route("lmstudio", "local")),
    ])

    async def fake_turn(system, messages, schemas):
        return next(turns)

    monkeypatch.setattr(orch, "_model_turn_headless", fake_turn)
    try:
        out = await orch.run_headless("show system status")
        assert out == "All good."
        started = [e for e in events if e.get("type") == "tool.start"]
        assert len(started) == 1
        assert started[0]["engine"] == "dracula_tools"
        assert started[0]["contract_id"]
    finally:
        store.close()


@pytest.mark.asyncio
async def test_hub_specialists_status_reports_health_keys(tmp_path: Path) -> None:
    store = Store(tmp_path / "hub.db")
    hub = Hub("tok", store, Router(store.get_settings))
    try:
        status = await hub.specialists_status()
        assert "browser_use" in status and "available" in status["browser_use"]
        assert "ufo2" in status and "available" in status["ufo2"]
    finally:
        store.close()


def test_t110_t27_and_t105_fixes(tmp_path: Path) -> None:
    # T1.10 fail-closed empty unidentified target & dynamic assistant name
    assert self_target.refusal_reason("", None) is not None
    assert self_target.title_is_ours("Astra Control", names=self_target.names_for("Astra"))

    # T2.7 bare domains route to web_open while apps stay apps_open
    eng = nlu.Engine(nlu.load_all(OFFERED))
    m_dom = eng.match("open youtube.com", "en")
    assert m_dom is not None and m_dom.tool == "web_open" and m_dom.args["url"] == "youtube.com"
    m_app = eng.match("open chrome", "en")
    assert m_app is not None and m_app.tool == "apps_open"
    m_hi = eng.match("youtube.com खोलो", "hi")
    assert m_hi is not None and m_hi.tool == "web_open"

    # T10.5 uninstaller cleans com.dracula.host native messaging host
    spec = importlib.util.spec_from_file_location("uninstall", ROOT / "scripts" / "uninstall.py")
    assert spec is not None and spec.loader is not None
    uninstall = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(uninstall)
    host_files = uninstall.default_linux_native_host_files()
    assert any(p.name == "com.dracula.host.json" for p in host_files)


@pytest.mark.asyncio
async def test_dotenv_gemini_aliases_requirements_and_local_zip_setup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import zipfile

    from dracula import config, secrets
    from dracula.dracula.integrations.models import SpecialistRequest

    # 1. Tracked .env.example & requirement manifests exist
    for rel in (".env.example", "requirements.txt", "requirements-browser-use.txt", "requirements-ufo2.txt"):
        p = ROOT / rel
        assert p.is_file() and p.stat().st_size > 100

    # 2. load_dotenv parses quoted keys, ignores empty values, and never overrides existing env
    env_file = tmp_path / ".env"
    env_file.write_text(
        "# comment\nEMPTY_KEY=\nTEST_DRACULA_TOKEN=\"secret-from-dotenv\"\nEXISTING_TEST_KEY='ignored'\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("TEST_DRACULA_TOKEN", raising=False)
    monkeypatch.delenv("EMPTY_KEY", raising=False)
    monkeypatch.setenv("EXISTING_TEST_KEY", "already-set")
    count = config.load_dotenv(env_file)
    assert count == 1
    assert "EMPTY_KEY" not in config.os.environ
    assert config.os.environ["TEST_DRACULA_TOKEN"] == "secret-from-dotenv"
    assert config.os.environ["EXISTING_TEST_KEY"] == "already-set"

    # 3. Gemini secret fallback honors GEMINI_API_KEY and redacts it
    fake_key = "AIzaSyFakeEnvAliasKey987654321"
    monkeypatch.delenv("JARVIS_KEY_GEMINI", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", fake_key)
    assert secrets.get_key("gemini") == fake_key
    assert "[REDACTED]" in secrets.redact(f"err: {fake_key}")

    # 4. BrowserUseAdapter adds local browser_use_root to PYTHONPATH inside isolated worker
    fake_bu_root = tmp_path / "ext_bu"
    (fake_bu_root / "browser_use").mkdir(parents=True)
    (fake_bu_root / "browser_use" / "__init__.py").write_text("LOCAL_FLAG = 'from-external'\n", encoding="utf-8")
    probe = tmp_path / "probe_bu.py"
    probe.write_text(
        "import browser_use, json, sys\n"
        "req = json.loads(sys.stdin.read())\n"
        "print(json.dumps({'task_id': req['task_id'], 'engine': 'browser_use', 'status': 'verified', "
        "'summary': browser_use.LOCAL_FLAG, "
        "'evidence': [{'type': 'url', 'value': 'https://example.org'}]}))\n",
        encoding="utf-8",
    )
    adapter = _DirectBrowserAdapter(venv_dir=tmp_path, browser_use_root=fake_bu_root, worker_script=probe)
    req = SpecialistRequest(
        task_id="bu1", contract_id="c1", objective="check local browser_use",
        allowed_domains=["example.org"], allowed_effects=["read", "navigate"],
    )
    res = await adapter.run_bounded_task(req)
    assert res.status == "verified" and res.summary == "from-external"

    # 5. setup_local_specialists extracts bundled ZIP structure safely without flattening
    spec = importlib.util.spec_from_file_location("setup_local_specialists", ROOT / "scripts" / "setup_local_specialists.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["setup_local_specialists"] = mod
    spec.loader.exec_module(mod)

    fake_zip = tmp_path / "sample.zip"
    with zipfile.ZipFile(fake_zip, "w") as zf:
        zf.writestr("sample-main/pkg/__init__.py", "X = 1\n")
    archive_spec = mod.LocalArchiveSpec(
        name="sample", zip_name="sample.zip", inner_prefix="sample-main/",
        dest_dir=tmp_path / "ext_sample", role="test", licence="MIT", installable=True,
    )
    monkeypatch.setattr(mod, "ROOT", tmp_path)
    out_dir = mod.extract_archive(archive_spec)
    assert (out_dir / "pkg" / "__init__.py").is_file()
