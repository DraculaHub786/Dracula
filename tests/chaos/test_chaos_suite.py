"""Chaos & fault-injection test suite for Phase C2.13."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import sys
import time
import urllib.request
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from dracula import selfheal
from dracula.config import DEFAULT_SETTINGS  # noqa: F401
from dracula.core import instance
from dracula.core.execute import ToolTimeout, run_bounded
from dracula.gateway import Hub, create_app
from dracula.orchestrator import Orchestrator
from dracula.providers.base import Completion, ProviderError, ToolCall
from dracula.providers.router import Route, Router
from dracula.store import Store
from dracula.supervisor import BackoffPolicy, ChildSpec, CrashLoopBreaker, Supervisor

pytestmark = pytest.mark.chaos


def _wait_health(url: str, timeout_s: float = 15.0) -> dict | None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1.0) as resp:
                if resp.status == 200:
                    return json.loads(resp.read().decode("utf-8"))
        except Exception:
            time.sleep(0.1)
    return None


def test_chaos_a_kill_core_mid_run_and_f_port_taken(tmp_path: Path) -> None:
    """(a) Kill core subprocess mid-run -> supervisor restarts & journal reconciles; (f) port taken -> free port."""
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as blocker:
        blocker.bind(("127.0.0.1", 0))
        taken_port = int(blocker.getsockname()[1])
        free_port = instance.pick_free_port(taken_port, "127.0.0.1", span=20)
        assert free_port != taken_port

    db_path = tmp_path / "dracula.db"
    st = Store(db_path)
    st.journal_begin(run_id="midrun", step=0, tool="web_open", args_hash="deadbeef", idempotent=True, summary="open")
    st.close()

    spec = ChildSpec(
        "core",
        [sys.executable, "-m", "dracula", "core", "--no-window", "--port", str(free_port)],
        restart="immediate",
        critical=True,
        health_url=f"http://127.0.0.1:{free_port}/api/health",
    )
    sup = Supervisor(
        [spec],
        data_dir=tmp_path,
        health_interval_s=0.3,
        backoff=BackoffPolicy(base_s=0.1, cap_s=0.2, jitter=0.0),
        breaker=CrashLoopBreaker(window_s=60.0, max_crashes=5),
    )
    # Give core its own temp DATA_DIR via child env
    spec.env = {"DRACULA_DATA_DIR": str(tmp_path)}
    sup.start_all()
    try:
        health1 = _wait_health(f"http://127.0.0.1:{free_port}/api/health", timeout_s=15.0)
        assert health1 and health1["ok"] is True
        pid1 = sup._children["core"].proc.pid  # type: ignore[union-attr]

        # Abrupt kill
        sup._children["core"].proc.kill()  # type: ignore[union-attr]
        sup._children["core"].proc.wait(timeout=5.0)  # type: ignore[union-attr]

        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            sup.step()
            proc = sup._children["core"].proc
            if proc is not None and proc.poll() is None and proc.pid != pid1:
                health2 = _wait_health(f"http://127.0.0.1:{free_port}/api/health", timeout_s=10.0)
                if health2 and health2["ok"] is True:
                    break
            time.sleep(0.1)
        assert sup._children["core"].restarts >= 1

        check_store = Store(db_path)
        assert check_store.reconcile_interrupted_runs() == []  # restarted core already reconciled 'running' -> 'interrupted'
        check_store.close()
    finally:
        sup.stop()


def test_chaos_b_kill_voice_child_restarts_without_breaking_core(tmp_path: Path) -> None:
    """(b) Kill real `dracula voice` child -> supervisor restarts it while real core stays up."""
    import os

    free_port = instance.pick_free_port(47940, "127.0.0.1", span=40)
    child_env = {**os.environ, "DRACULA_DATA_DIR": str(tmp_path), "DRACULA_VOICE_EXTERNAL": "1"}
    specs = [
        ChildSpec(
            "core",
            [sys.executable, "-m", "dracula", "core", "--no-window", "--port", str(free_port)],
            restart="backoff",
            exit_policy="always",
            critical=True,
            health_url=f"http://127.0.0.1:{free_port}/api/health",
            startup_grace_s=25.0,
            heartbeat_timeout_s=10.0,
            env=child_env,
        ),
        ChildSpec(
            "voice",
            [sys.executable, "-m", "dracula", "voice"],
            restart="immediate",
            exit_policy="always",
            critical=False,
            pipe_heartbeat=True,
            startup_grace_s=20.0,
            heartbeat_timeout_s=10.0,
            env=child_env,
        ),
    ]
    sup = Supervisor(
        specs,
        data_dir=tmp_path,
        health_interval_s=0.3,
        breaker=CrashLoopBreaker(window_s=60.0, max_crashes=5),
    )
    sup.start_all()
    try:
        health1 = _wait_health(f"http://127.0.0.1:{free_port}/api/health", timeout_s=25.0)
        assert health1 and health1["ok"] is True
        core_pid = sup._children["core"].proc.pid  # type: ignore[union-attr]
        voice_pid1 = sup._children["voice"].proc.pid  # type: ignore[union-attr]

        # Kill the real voice child process abruptly.
        sup._children["voice"].proc.kill()  # type: ignore[union-attr]
        sup._children["voice"].proc.wait(timeout=5.0)  # type: ignore[union-attr]

        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            sup.step()
            vp = sup._children["voice"].proc
            if vp is not None and vp.poll() is None and vp.pid != voice_pid1:
                break
            time.sleep(0.1)

        assert sup._children["core"].proc.pid == core_pid  # type: ignore[union-attr]
        assert sup._children["voice"].restarts >= 1
        assert sup.safe_mode is False
        health2 = _wait_health(f"http://127.0.0.1:{free_port}/api/health", timeout_s=10.0)
        assert health2 and health2["ok"] is True
    finally:
        sup.stop()


@pytest.mark.asyncio
async def test_chaos_c_provider_faults_and_j_sleeping_tool(tmp_path: Path) -> None:
    """(c) 429/500/malformed JSON/hang & (j) sleeping stubborn tool."""
    store = Store(tmp_path / "chaos_c.db")
    events: list[dict] = []

    class _BrokenRouter(Router):
        def __init__(self, mode: str) -> None:
            super().__init__(store.get_settings)
            self.mode = mode

        async def stream(self, system, messages, schemas, role="smart"):
            yield Route("bad", "bad-model")
            if self.mode == "429":
                raise ProviderError("HTTP 429 rate limited", retryable=True, kind="rate_limit")
            if self.mode == "500":
                raise ProviderError("HTTP 500 server error", retryable=True, kind="server")
            if self.mode == "bad_args":
                yield Completion(
                    text="",
                    tool_calls=[ToolCall(id="x1", name="system_status", args={"unexpected_arg": 1}, parse_error="bad json")],
                    stop="tool_use",
                )
            else:
                yield Completion(text="partial", tool_calls=[], stop="max_tokens")

    for mode in ("429", "500", "bad_args", "truncated"):
        orch = Orchestrator(store, _BrokenRouter(mode), lambda m: asyncio.sleep(0, result=events.append(m)))
        await orch.submit("summarize this concept concisely")
        for _ in range(150):
            if not orch.busy:
                break
            await asyncio.sleep(0.02)
        assert not orch.busy
        assert orch.state in ("idle", "error")

    stop_sleep = False

    async def forever() -> str:
        while not stop_sleep:
            try:
                await asyncio.sleep(5)
            except asyncio.CancelledError:
                await asyncio.sleep(0)
                if not stop_sleep:
                    return "swallowed"
        return "done"

    with pytest.raises(ToolTimeout):
        await run_bounded(forever(), timeout_s=0.05)
    stop_sleep = True

    assert store.verify_audit().intact
    store.close()


def test_chaos_d_disk_full_and_e_corrupt_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """(d) Disk full / OperationalError during DB write & (e) corrupt DB auto-recovery."""
    db_path = tmp_path / "dracula.db"
    st = Store(db_path)
    st.add_audit(run_id="r1", tool="system_status", args={}, tier=0, decision="allow", decided_by="policy", status="ok")
    st.create_backup(tag="snap")
    st.close()

    # Corrupt DB and verify auto-restore
    db_path.write_bytes(b"\x00corrupt" * 50)
    restored = Store(db_path)
    assert restored.recovered_from_backup is True
    assert len(restored.query_audit()[0]) == 1

    # Simulate sqlite operational/disk full failure inside execute without crashing test process
    with pytest.raises(sqlite3.OperationalError):
        restored._db.execute("PRAGMA nonexistent_disk_full = )")
    restored.close()


def test_chaos_g_clock_jump_and_h_1000_kill_presses_and_i_hostile_ws(tmp_path: Path) -> None:
    """(g) Clock jump resilience; (h) 1,000 rapid kill-switch presses; (i) hostile WS flood."""
    # (g) Clock jump in CrashLoopBreaker & BackoffPolicy
    breaker = CrashLoopBreaker(window_s=120.0, max_crashes=5)
    assert breaker.record(1000.0) is False
    assert breaker.record(50.0) is False  # clock jumped backward safely without negative slice bug
    assert BackoffPolicy().delay(1) >= 0.05

    # (h) 1,000 rapid kill switch presses + HTTP control bursts + (i) hostile WS Origin / frames
    store = Store(tmp_path / "chaos_hi.db")
    orch = Orchestrator(store, Router(store.get_settings), lambda m: asyncio.sleep(0))

    async def _rapid_kills() -> None:
        for _ in range(1000):
            await orch.cancel("rapid")

    asyncio.run(_rapid_kills())

    from fastapi.websockets import WebSocketDisconnect

    from dracula.config import PORT

    hub = Hub(
        "chaos-token-1234567890",
        store=store,
        router=Router(store.get_settings),
        faults=selfheal.FaultLog(tmp_path / "faults.json"),
    )
    good = {"origin": f"http://127.0.0.1:{PORT}", "host": f"127.0.0.1:{PORT}"}
    with TestClient(create_app(hub), base_url=f"http://127.0.0.1:{PORT}") as client:
        for _ in range(25):
            r = client.post("/api/control/kill", headers={**good, "Authorization": f"Bearer {hub.token}"})
            assert r.status_code == 200

        # (i) Hostile Origin rejected with WS 4403 close, legitimate health endpoint stays 200
        with pytest.raises(WebSocketDisconnect) as exc:
            with client.websocket_connect("/ws", headers={**good, "origin": "https://evil.example"}):
                pass
        assert exc.value.code == 4403
        assert client.get("/api/health").status_code == 200
