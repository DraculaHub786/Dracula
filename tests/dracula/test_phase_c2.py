"""Phase C2 tests: crash resistance, supervision, TaskSupervisor, run_journal, DB safety, bundles."""

from __future__ import annotations

import ast
import asyncio
import json
import sys
import time
import zipfile
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from dracula import crash, doctor, secrets, selfheal
from dracula.config import DEFAULT_SETTINGS
from dracula.core import atomic, instance
from dracula.core.task_supervisor import Backoff, TaskSupervisor
from dracula.gateway import Hub, create_app
from dracula.orchestrator import Orchestrator
from dracula.providers.base import Completion, ToolCall
from dracula.providers.router import Route, Router
from dracula.store import CURRENT_SCHEMA_VERSION, Store
from dracula.supervisor import ChildSpec, CrashLoopBreaker, Supervisor
from dracula.tools.registry import Tool

ROOT = Path(__file__).resolve().parents[2]


def test_c21_supervisor_stdlib_only_and_crash_loop_breaker(tmp_path: Path) -> None:
    sup_src = (ROOT / "src" / "dracula" / "supervisor.py").read_text(encoding="utf-8")
    tree = ast.parse(sup_src)
    imports: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.add(node.module.split(".")[0])
    assert not (imports & {"fastapi", "uvicorn", "numpy", "torch", "webview", "pydantic", "httpx2"})

    breaker = CrashLoopBreaker(window_s=120.0, max_crashes=5)
    for idx in range(5):
        assert breaker.record(100.0 + idx) is False
    assert breaker.record(106.0) is True  # 6th crash within 120s trips safe mode

    safe_reasons: list[str] = []
    crash_script = tmp_path / "crash_fast.py"
    crash_script.write_text("import sys; sys.exit(1)\n", encoding="utf-8")
    specs = [
        ChildSpec("core", [sys.executable, str(crash_script)], restart="immediate", critical=True),
        ChildSpec("voice", [sys.executable, "-c", "import time; time.sleep(30)"], restart="backoff", critical=False),
    ]
    sup = Supervisor(
        specs,
        data_dir=tmp_path,
        breaker=CrashLoopBreaker(window_s=60.0, max_crashes=2),
        on_safe_mode=safe_reasons.append,
    )
    sup.start_all()
    try:
        deadline = time.monotonic() + 8.0
        while not sup.safe_mode and time.monotonic() < deadline:
            sup.step()
            time.sleep(0.05)
        assert sup.safe_mode is True
        assert safe_reasons and "Crash-loop breaker" in safe_reasons[0]
    finally:
        sup.stop()


def test_c22_instance_lock_free_port_and_control_file(tmp_path: Path) -> None:
    import socket

    # Stale PID lock is overwritten safely
    lock = instance.InstanceLock(tmp_path)
    lock.path.write_text(json.dumps({"pid": 99999999, "started_at": 1.0, "port": 47821}), encoding="utf-8")
    assert lock.acquire(port=47821) is True
    assert lock.owner is None
    lock.release()
    assert not lock.path.exists()

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as occupied:
        occupied.bind(("127.0.0.1", 0))
        taken = int(occupied.getsockname()[1])
        chosen = instance.pick_free_port(taken, "127.0.0.1", span=10)
        assert chosen != taken and instance.is_port_free(chosen, "127.0.0.1")

    instance.write_control_file(tmp_path, host="127.0.0.1", port=chosen, token="tok-1234567890abcdef")
    read_back = instance.read_control_file(tmp_path)
    assert read_back and read_back["port"] == chosen and read_back["url"] == f"http://127.0.0.1:{chosen}"


@pytest.mark.asyncio
async def test_c23_crash_hooks_and_async_loop_handler_redact_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret_val = "sk-c23-supersecret-token-9999"
    monkeypatch.setenv("DRACULA_KEY_OPENAI", secret_val)
    assert secrets.get_key("openai") == secret_val

    faults = selfheal.FaultLog(tmp_path / "faults.json")
    loop = asyncio.get_running_loop()
    crash.install_loop_exception_handler(loop, faults, source="core")
    loop.call_exception_handler({"message": f"boom with {secret_val}", "exception": RuntimeError(f"bad {secret_val}")})
    snap = faults.snapshot()
    assert snap["faults"]
    rendered = json.dumps(snap)
    assert secret_val not in rendered

    state = crash.install_hooks("testchild", faults, crash_dir=tmp_path / "crash")
    try:
        assert state.hooks_installed and state.fault_log_path and state.fault_log_path.parent.is_dir()
    finally:
        if state.stream is not None:
            import faulthandler

            faulthandler.disable()
            state.stream.close()
        sys.excepthook = sys.__excepthook__


def test_c24_no_bare_create_task_outside_supervisor() -> None:
    hits: list[str] = []
    for path in sorted((ROOT / "src" / "dracula").rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        if rel == "src/dracula/core/task_supervisor.py":
            continue
        text = path.read_text(encoding="utf-8")
        if "create_task(" in text or "ensure_future(" in text:
            hits.append(rel)
    assert hits == [], f"Unsupervised create_task/ensure_future calls found in: {hits}"


@pytest.mark.asyncio
async def test_c24_task_supervisor_restarts_failed_loop() -> None:
    sup = TaskSupervisor()
    runs = 0

    async def flaky() -> None:
        nonlocal runs
        runs += 1
        if runs == 1:
            raise RuntimeError("transient probe failure")
        await asyncio.sleep(0.05)

    sup.spawn("probe", flaky, restart=Backoff(base=0.02, cap=0.05, jitter=0.0), max_restarts=5)
    try:
        for _ in range(40):
            if runs >= 2:
                break
            await asyncio.sleep(0.02)
        assert runs >= 2
        snap = sup.snapshot()
        assert snap[0]["name"] == "probe" and snap[0]["restarts"] >= 1
    finally:
        await sup.cancel_all(timeout=1.0)


def test_c25_healer_recover_all_watchdogs_and_safe_mode_flag(tmp_path: Path) -> None:
    faults = selfheal.FaultLog(tmp_path / "faults.json")
    healer = selfheal.Healer(faults)
    restarts = 0

    def _restart() -> None:
        nonlocal restarts
        restarts += 1

    healer.register_service(
        selfheal.ServiceWatchdog(
            "hotkeys",
            is_failed=lambda: (True, "dead"),
            restart=_restart,
            max_restarts=2,
            critical=True,
        )
    )
    assert healer.recover_all() == ["hotkeys"]
    assert restarts == 1
    # Exhaust remaining attempt immediately by shifting attempt timestamp
    healer._attempts["hotkeys"] = (1, time.monotonic() - 60)
    assert healer.recover_all() == ["hotkeys"]
    assert restarts == 2
    assert healer.recover_all() == []
    assert healer.safe_mode_requested is True


def test_c26_c27_sqlite_user_version_backup_corruption_recovery_and_run_journal(tmp_path: Path) -> None:
    db_path = tmp_path / "dracula.db"
    store = Store(db_path)
    assert store.schema_version() == CURRENT_SCHEMA_VERSION == 2
    entry_id = store.journal_begin(
        run_id="r1", step=0, tool="web_open", args_hash="abc123", idempotent=True, summary="open example.org"
    )
    assert entry_id > 0
    backup = store.create_backup(tag="good")
    assert backup is not None and backup.is_file()
    store.close()

    # Corrupt database bytes and verify Store quarantines + restores from backup
    db_path.write_bytes(b"not a sqlite file" * 100)
    recovered = Store(db_path)
    try:
        assert recovered.recovered_from_backup is True
        interrupted = recovered.reconcile_interrupted_runs()
        assert len(interrupted) == 1
        assert interrupted[0]["tool"] == "web_open" and interrupted[0]["idempotent"] == 1
        assert recovered.reconcile_interrupted_runs() == []
    finally:
        recovered.close()

    atomic_target = tmp_path / "atomic.json"
    atomic.atomic_write_json(atomic_target, {"ok": True})
    assert json.loads(atomic_target.read_text(encoding="utf-8")) == {"ok": True}
    assert list(tmp_path.glob("*.tmp")) == []


@pytest.mark.asyncio
async def test_c29_kill_switch_stops_speech_within_200ms_and_budget_caps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dracula import speech

    stopped: list[float] = []
    monkeypatch.setattr(speech, "stop", lambda: stopped.append(time.perf_counter()))

    store = Store(tmp_path / "c29.db")
    events: list[dict] = []

    class _SlowRouter(Router):
        def __init__(self) -> None:
            super().__init__(store.get_settings)

        async def stream(self, system, messages, schemas, role="smart"):
            yield Route("fake", "fake-model")
            await asyncio.sleep(5.0)
            yield Completion(text="late", tool_calls=[], stop="end")

    orch = Orchestrator(store, _SlowRouter(), lambda m: asyncio.sleep(0, result=events.append(m)))
    await orch.submit("analyze a slow custom task please")
    await asyncio.sleep(0.05)

    t0 = time.perf_counter()
    cancelled = await orch.cancel("Kill switch")
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert cancelled is True
    assert stopped, "kill switch must call speech.stop()"
    assert elapsed_ms <= 200.0
    assert Tool.timeout_s == 30.0
    store.close()


@pytest.mark.asyncio
async def test_c29_run_budget_stops_runaway_loop(tmp_path: Path) -> None:
    store = Store(tmp_path / "budget.db")
    store.update_settings({"max_steps": 2})
    events: list[dict] = []

    class _LoopRouter(Router):
        def __init__(self) -> None:
            super().__init__(store.get_settings)

        async def stream(self, system, messages, schemas, role="smart"):
            yield Route("fake", "fake-model")
            yield Completion(
                text="",
                tool_calls=[ToolCall(id="c1", name="system_status", args={})],
                stop="tool_use",
                input_tokens=100,
                output_tokens=50,
            )

    async def broadcast(m: dict) -> None:
        events.append(m)

    orch = Orchestrator(store, _LoopRouter(), broadcast)
    await orch.submit("please trace diagnostic loop steps carefully")
    for _ in range(200):
        if not orch.busy:
            break
        await asyncio.sleep(0.02)
    assert not orch.busy
    assert any("Stopped after 2 steps" in str(e.get("message", "")) for e in events if e.get("type") == "notice")
    store.close()


def test_c210_c211_c212_self_repair_default_boot_check_and_bundle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert DEFAULT_SETTINGS["advanced"]["self_repair"] is False

    monkeypatch.setattr(doctor, "DATA_DIR", tmp_path)
    monkeypatch.setattr(doctor, "DB_PATH", tmp_path / "dracula.db")
    monkeypatch.setattr(doctor, "LOG_PATH", tmp_path / "dracula.log")
    db = Store(tmp_path / "dracula.db")
    db.add_audit(
        run_id="r1",
        tool="files_read",
        args={"path": "secret-payload-not-in-bundle"},
        tier=0,
        decision="allow",
        decided_by="policy",
        status="ok",
    )
    db.close()

    secret_val = "sk-c212-bundle-secret-4242"
    monkeypatch.setenv("DRACULA_KEY_OPENAI", secret_val)
    assert secrets.get_key("openai") == secret_val
    (tmp_path / "dracula.log").write_text(f'{{"msg": "leaked {secret_val}"}}\n', encoding="utf-8")
    (tmp_path / "selfheal").mkdir(parents=True, exist_ok=True)
    (tmp_path / "selfheal" / "faults.json").write_text(
        json.dumps({"faults": [{"id": "1", "message": secret_val}]}), encoding="utf-8"
    )

    bundle_path = doctor.write_bundle(include_slow_doctor=False)
    assert bundle_path.is_file()
    with zipfile.ZipFile(bundle_path, "r") as zf:
        names = set(zf.namelist())
        assert {"versions.json", "doctor.json", "faults.json", "logs/dracula.log", "audit_summary.json"} <= names
        assert secret_val not in zf.read("logs/dracula.log").decode("utf-8")
        assert secret_val not in zf.read("faults.json").decode("utf-8")
        audit_text = zf.read("audit_summary.json").decode("utf-8")
        assert "secret-payload-not-in-bundle" not in audit_text
        assert "files_read" in audit_text

    boot = doctor.boot_check(has_provider=False)
    assert "no_provider" in boot["degraded_modes"]

    hub = Hub("test-token-1234567890", store=Store(tmp_path / "hub.db"), faults=selfheal.FaultLog(tmp_path / "f.json"))
    with TestClient(create_app(hub)) as client:
        resp = client.get("/api/health")
        assert resp.status_code == 200
        body = resp.json()
        assert body["ok"] is True and isinstance(body["tasks"], list)
        assert "degraded_modes" in body and body["safe_mode"] is False
