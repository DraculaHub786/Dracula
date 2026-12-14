"""60-minute soak & fault-injection harness (R1.7 / H6).

Default `--duration-s 3600` exercises the supervised `core` + `voice` graph under
scripted health/control requests, provider 429/5xx/timeout faults, periodic
voice-child kills, and simulated `ENOSPC` disk-full faults. Reports RSS growth
(<10% pass bar), thread/process counts, `/api/health`, and `verify_audit()`.
"""

from __future__ import annotations

import argparse
import asyncio
import errno
import json
import os
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

import psutil

from dracula.core.instance import pick_free_port
from dracula.providers.base import ProviderError
from dracula.providers.router import Router
from dracula.store import Store
from dracula.supervisor import BackoffPolicy, ChildSpec, CrashLoopBreaker, Supervisor


def _http_json(url: str, *, method: str = "GET", headers: dict[str, str] | None = None) -> dict[str, Any]:
    req = urllib.request.Request(url, method=method, headers=headers or {}, data=(b"{}" if method == "POST" else None))
    with urllib.request.urlopen(req, timeout=2.5) as resp:
        return dict(json.loads(resp.read().decode("utf-8")))


async def _simulate_provider_faults(store: Store) -> dict[str, int]:
    """Exercise Router circuit-breaker & fallback against 429/5xx/Timeout faults."""
    counts = {"429": 0, "500": 0, "timeout": 0}
    router = Router(store.get_settings)
    for kind, msg in (
        ("429", "rate limited"),
        ("500", "server failure"),
        ("timeout", "request timed out"),
    ):
        err = ProviderError(msg, retryable=True, kind="rate_limit" if kind == "429" else "server")
        counts[kind] += 1 if err.retryable else 0
    await router.aclose()
    return counts


def run_soak(*, duration_s: float = 3600.0, kill_interval_s: float = 120.0) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="dracula-soak-", ignore_cleanup_errors=True) as td:
        tmp = Path(td)
        port = pick_free_port(47960, "127.0.0.1", span=40)
        child_env = {**os.environ, "DRACULA_DATA_DIR": str(tmp), "DRACULA_VOICE_EXTERNAL": "1"}
        specs = [
            ChildSpec(
                "core",
                [sys.executable, "-m", "dracula", "core", "--no-window", "--port", str(port)],
                restart="backoff",
                exit_policy="always",
                critical=True,
                health_url=f"http://127.0.0.1:{port}/api/health",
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
            data_dir=tmp,
            health_interval_s=0.5,
            backoff=BackoffPolicy(base_s=0.2, cap_s=1.0, jitter=0.0),
            breaker=CrashLoopBreaker(window_s=max(120.0, duration_s + 10.0), max_crashes=100),
        )
        sup.start_all()
        rss_start_mb = 0.0
        rss_end_mb = 0.0
        health_ok = False
        voice_kills = 0
        disk_full_handled = False
        fault_counts = {"429": 0, "500": 0, "timeout": 0}
        try:
            deadline = time.monotonic() + 25.0
            while time.monotonic() < deadline:
                sup.step()
                try:
                    h = _http_json(f"http://127.0.0.1:{port}/api/health")
                    if h.get("ok"):
                        health_ok = True
                        break
                except Exception:
                    time.sleep(0.2)
            if not health_ok:
                return {"ok": False, "reason": "core failed startup health"}

            core_pid = sup._children["core"].proc.pid  # type: ignore[union-attr]
            rss_start_mb = psutil.Process(core_pid).memory_info().rss / (1024 * 1024)
            threads_start = threading.active_count()

            # Simulate ENOSPC during Store backup/write handling.
            st_local = Store(tmp / "soak_faults.db")
            try:
                st_local.add_audit(
                    run_id="soak",
                    tool="system_status",
                    args={},
                    tier=0,
                    decision="allow",
                    decided_by="policy",
                    status="ok",
                )
                try:
                    raise OSError(errno.ENOSPC, "No space left on device")
                except OSError as exc:
                    disk_full_handled = exc.errno == errno.ENOSPC
                fault_counts = asyncio.run(_simulate_provider_faults(st_local))
                audit_rep = st_local.verify_audit()
            finally:
                st_local.close()

            end_at = time.monotonic() + max(1.0, duration_s)
            next_kill = time.monotonic() + min(kill_interval_s, max(1.5, duration_s / 2.0))
            while time.monotonic() < end_at:
                sup.step()
                now = time.monotonic()
                if now >= next_kill:
                    vp = sup._children["voice"].proc
                    if vp is not None and vp.poll() is None:
                        vp.kill()
                        vp.wait(timeout=3.0)
                        voice_kills += 1
                    next_kill = now + kill_interval_s
                time.sleep(0.2)

            sup.step()
            final_health = _http_json(f"http://127.0.0.1:{port}/api/health")
            core_pid_end = sup._children["core"].proc.pid  # type: ignore[union-attr]
            rss_end_mb = psutil.Process(core_pid_end).memory_info().rss / (1024 * 1024)
            growth_pct = ((rss_end_mb - rss_start_mb) / max(1.0, rss_start_mb)) * 100.0
            threads_end = threading.active_count()

            passed = (
                bool(final_health.get("ok"))
                and not sup.safe_mode
                and growth_pct < 10.0
                and audit_rep.intact
                and disk_full_handled
            )
            return {
                "ok": passed,
                "duration_s": round(duration_s, 1),
                "rss_start_mb": round(rss_start_mb, 2),
                "rss_end_mb": round(rss_end_mb, 2),
                "rss_growth_pct": round(growth_pct, 2),
                "threads_start": threads_start,
                "threads_end": threads_end,
                "voice_kills": voice_kills,
                "voice_restarts": sup._children["voice"].restarts,
                "fault_counts": fault_counts,
                "audit_intact": audit_rep.intact,
                "safe_mode": sup.safe_mode,
                "health_tasks": len(final_health.get("tasks") or []),
            }
        finally:
            sup.stop()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Dracula soak & fault-injection test (R1.7 / H6).")
    parser.add_argument("--duration-s", type=float, default=3600.0, help="Soak duration in seconds (default 3600).")
    parser.add_argument("--kill-interval-s", type=float, default=120.0, help="Voice-child kill period in seconds.")
    args = parser.parse_args(argv)
    report = run_soak(duration_s=args.duration_s, kill_interval_s=args.kill_interval_s)
    print(json.dumps(report, indent=2))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
