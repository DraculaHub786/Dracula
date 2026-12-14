"""R1 supervision & crash-resistance gate tests."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from starlette.testclient import TestClient

from dracula.core.instance import pick_free_port
from dracula.core.orb.child import _ws_pump
from dracula.core.orb.window import OrbHost, OrbWindow
from dracula.gateway import Hub, create_app
from dracula.store import Store
from dracula.supervisor import (
    EXIT_UNAVAILABLE,
    BackoffPolicy,
    ChildSpec,
    CrashLoopBreaker,
    Supervisor,
    build_default_specs,
)


def test_r11_default_launch_uses_supervisor_subprocess(tmp_path: Path) -> None:
    """R1.1: running `dracula` with no supervision flags starts Supervisor -> core child."""
    port = pick_free_port(47910, "127.0.0.1", span=40)
    env = {k: v for k, v in os.environ.items() if k != "DRACULA_SUPERVISED"}
    env["DRACULA_DATA_DIR"] = str(tmp_path)

    sup_proc = subprocess.Popen(
        [sys.executable, "-m", "dracula", "--no-window", "--port", str(port)],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        sup_state_file = tmp_path / "supervisor.json"
        snap: dict = {}
        deadline = time.monotonic() + 35.0
        while time.monotonic() < deadline:
            if sup_state_file.is_file():
                try:
                    data = json.loads(sup_state_file.read_text(encoding="utf-8"))
                    if isinstance(data, dict) and data.get("children", {}).get("core", {}).get("running"):
                        snap = data
                        break
                except (OSError, ValueError):
                    pass
            assert sup_proc.poll() is None, f"supervisor exited early ({sup_proc.returncode})"
            time.sleep(0.15)

        assert snap.get("safe_mode") is False
        core_info = snap["children"]["core"]
        assert isinstance(core_info["pid"], int) and core_info["pid"] != sup_proc.pid

        health = None
        while time.monotonic() < deadline:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1.5) as resp:
                    if resp.status == 200:
                        health = json.loads(resp.read().decode("utf-8"))
                        break
            except Exception:
                time.sleep(0.15)
        assert health and health["ok"] is True
    finally:
        sup_proc.terminate()
        try:
            sup_proc.wait(timeout=8.0)
        except subprocess.TimeoutExpired:
            sup_proc.kill()
            sup_proc.wait(timeout=5.0)


def test_r12_exit_policies_unavailable_and_safe_mode_recovery(tmp_path: Path) -> None:
    """R1.2: exit 0 on-failure & EXIT_UNAVAILABLE never trip breaker; safe mode recovers."""
    alive = tmp_path / "alive.py"
    alive.write_text("import time; time.sleep(30)\n", encoding="utf-8")
    exit0 = tmp_path / "exit0.py"
    exit0.write_text("import sys; sys.exit(0)\n", encoding="utf-8")
    unavail = tmp_path / "unavail.py"
    unavail.write_text(f"import sys; sys.exit({EXIT_UNAVAILABLE})\n", encoding="utf-8")
    crash1 = tmp_path / "crash1.py"
    crash1.write_text("import sys; sys.exit(1)\n", encoding="utf-8")

    # 1. Unavailable shell (exit 78) + clean exit0 on-failure never trip breaker across a core kill.
    specs = [
        ChildSpec("core", [sys.executable, str(alive)], restart="immediate", exit_policy="always", critical=True),
        ChildSpec("shell", [sys.executable, str(unavail)], restart="immediate", exit_policy="on-failure", critical=False),
        ChildSpec("dialog", [sys.executable, str(exit0)], restart="immediate", exit_policy="on-failure", critical=False),
    ]
    sup = Supervisor(
        specs,
        data_dir=tmp_path,
        health_interval_s=0.1,
        backoff=BackoffPolicy(base_s=0.05, cap_s=0.05, jitter=0.0),
        breaker=CrashLoopBreaker(window_s=60.0, max_crashes=2),
    )
    sup.start_all()
    try:
        for _ in range(20):
            sup.step()
            time.sleep(0.05)
        snap = sup.status_snapshot()
        assert snap["safe_mode"] is False
        assert snap["children"]["shell"]["status"] == "unavailable"
        assert snap["children"]["shell"]["restarts"] == 0
        assert snap["children"]["dialog"]["status"] == "stopped"
        assert snap["children"]["dialog"]["restarts"] == 0

        # Real kill on core restarts core once and leaves safe_mode=False.
        old_pid = sup._children["core"].proc.pid  # type: ignore[union-attr]
        sup._children["core"].proc.kill()  # type: ignore[union-attr]
        sup._children["core"].proc.wait(timeout=5.0)  # type: ignore[union-attr]
        for _ in range(20):
            sup.step()
            proc = sup._children["core"].proc
            if proc is not None and proc.poll() is None and proc.pid != old_pid:
                break
            time.sleep(0.05)
        assert sup.safe_mode is False
        assert sup._children["core"].restarts == 1
        assert sup.breaker.count() == 1
    finally:
        sup.stop()

    # 2. Hang / missed pipe heartbeat counts toward crash breaker and exits safe mode cleanly.
    hang = tmp_path / "hang.py"
    hang.write_text("import time; time.sleep(30)\n", encoding="utf-8")
    specs2 = [
        ChildSpec("core", [sys.executable, str(alive)], restart="immediate", exit_policy="always", critical=True),
        ChildSpec(
            "worker",
            [sys.executable, str(crash1)],
            restart="immediate",
            exit_policy="always",
            critical=False,
        ),
        ChildSpec(
            "hung",
            [sys.executable, str(hang)],
            restart="immediate",
            exit_policy="always",
            critical=False,
            pipe_heartbeat=True,
            startup_grace_s=0.05,
            heartbeat_timeout_s=0.1,
        ),
    ]
    sup2 = Supervisor(
        specs2,
        data_dir=tmp_path,
        health_interval_s=0.05,
        backoff=BackoffPolicy(base_s=0.05, cap_s=0.05, jitter=0.0),
        breaker=CrashLoopBreaker(window_s=60.0, max_crashes=2),
        safe_mode_recover_s=0.4,
    )
    sup2.start_all()
    try:
        deadline = time.monotonic() + 5.0
        while not sup2.safe_mode and time.monotonic() < deadline:
            sup2.step()
            time.sleep(0.05)
        assert sup2.safe_mode is True
        assert "--safe-mode" in sup2._children["core"].spec.argv

        # Automatic recovery once core stays healthy past safe_mode_recover_s.
        deadline = time.monotonic() + 3.0
        while sup2.safe_mode and time.monotonic() < deadline:
            sup2.step()
            time.sleep(0.05)
        assert sup2.safe_mode is False
        assert "--safe-mode" not in sup2._children["core"].spec.argv

        # Explicit user exit via flag / API.
        sup2.enter_safe_mode("manual test")
        assert sup2.safe_mode is True
        st = Store(tmp_path / "dracula.db")
        hub = Hub("r12-test-token", store=st)
        with TestClient(create_app(hub), base_url="http://127.0.0.1:47821") as client:
            sup2._write_state()
            h = client.get("/api/health").json()
            assert h["safe_mode"] is True
            assert h["supervisor"]["children"]["hung"]["status"] == "stopped"
            resp = client.post(
                "/api/control/exit-safe-mode",
                headers={"Host": "127.0.0.1:47821", "Authorization": f"Bearer {hub.token}"},
            )
            assert resp.status_code == 200
            sup2.step()
            assert sup2.safe_mode is False
        st.close()
    finally:
        sup2.stop()


def test_r13_default_specs_include_orb_and_voice_and_orb_shows_error_when_core_down(tmp_path: Path) -> None:
    """R1.3: default specs include core/shell/orb/voice; orb enters error when core is offline."""
    import asyncio
    import threading

    specs = {s.name: s for s in build_default_specs(data_dir=tmp_path, with_shell=True)}
    assert set(specs) == {"core", "shell", "orb", "voice"}
    assert specs["core"].env and specs["core"].env.get("DRACULA_VOICE_EXTERNAL") == "1"
    assert specs["orb"].pipe_heartbeat is True
    assert specs["voice"].pipe_heartbeat is True

    win = OrbWindow("Dracula")
    host = OrbHost(win)
    stop = threading.Event()

    async def _probe() -> None:
        task = asyncio.create_task(_ws_pump(host, tmp_path, stop, emit_heartbeats=False))
        for _ in range(30):
            if host.controller.state == "error":
                break
            await asyncio.sleep(0.05)
        stop.set()
        await asyncio.wait_for(task, timeout=3.0)

    asyncio.run(_probe())
    assert host.controller.state == "error"


def test_r16_audit_chain_uses_vault_fallback_and_doctor_warns_unsealed(tmp_path: Path, monkeypatch) -> None:
    """R1.6: keyringless environments seal audit rows via vault.enc; doctor WARNs on unsealed rows."""
    from keyring.errors import KeyringError

    from dracula import audit_chain, doctor, secrets
    from dracula import store as store_mod

    monkeypatch.setattr(secrets, "DATA_DIR", tmp_path)
    if store_mod.keyring is not None:
        def _deny(*args, **kwargs):
            raise KeyringError("no SecretService")

        monkeypatch.setattr(store_mod.keyring, "get_password", _deny)
        monkeypatch.setattr(store_mod.keyring, "set_password", _deny)

    db_path = tmp_path / "audit_vault.db"
    st = Store(db_path)
    try:
        st.add_audit(run_id="r1", tool="system_status", args={}, tier=0, decision="allow", decided_by="policy", status="ok")
        st.add_audit(run_id="r1", tool="windows_list", args={}, tier=0, decision="allow", decided_by="policy", status="ok")
        rep = st.verify_audit()
        assert rep.ok is True and rep.sealed == 2 and rep.unsealed == 0
    finally:
        st.close()
    assert (tmp_path / "vault.enc").is_file()

    # Re-open without keyring and confirm rows verify from vault.enc.
    st2 = Store(db_path)
    try:
        rep2 = st2.verify_audit()
        assert rep2.ok is True and rep2.sealed == 2
        res_ok, detail_ok = doctor._audit_chain(db_path)
        assert res_ok == doctor.OK and "2 sealed row(s)" in detail_ok
    finally:
        st2.close()

    # Now insert an unsealed row via patched no-key loader and confirm doctor WARNs loudly.
    monkeypatch.setattr(audit_chain, "load_or_create_key", lambda g, s: None)
    db_unsealed = tmp_path / "unsealed.db"
    st3 = Store(db_unsealed)
    try:
        st3.add_audit(run_id="r2", tool="system_status", args={}, tier=0, decision="allow", decided_by="policy", status="ok")
    finally:
        st3.close()
    res_warn, detail_warn = doctor._audit_chain(db_unsealed)
    assert res_warn == doctor.WARN and "unsealed" in detail_warn

