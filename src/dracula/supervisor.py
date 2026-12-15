"""Stdlib-only multi-process supervisor for Dracula children (Phase C2.1).

Keep imports strictly to Python's standard library + lightweight local stdlib helpers
(`.core.atomic`, `.core.instance`) so supervisor failures or optional dependencies never
take down supervision itself.
"""

from __future__ import annotations

import contextlib
import ctypes
import json
import logging
import os
import random
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .core.atomic import atomic_write_json
from .core.instance import is_port_free, pick_free_port

log = logging.getLogger("dracula.supervisor")

PR_SET_PDEATHSIG = 1


def _windows_job_object() -> Any:
    """Create a Windows Job object configured with JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE."""
    if sys.platform != "win32":
        return None
    kernel32 = ctypes.windll.kernel32
    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        return None

    class _IO_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("ReadOperationCount", ctypes.c_uint64),
            ("WriteOperationCount", ctypes.c_uint64),
            ("OtherOperationCount", ctypes.c_uint64),
            ("ReadTransferCount", ctypes.c_uint64),
            ("WriteTransferCount", ctypes.c_uint64),
            ("OtherTransferCount", ctypes.c_uint64),
        ]

    class _BASIC_LIMIT(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", ctypes.c_uint32),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", ctypes.c_uint32),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", ctypes.c_uint32),
            ("SchedulingClass", ctypes.c_uint32),
        ]

    class _EXTENDED_LIMIT(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _BASIC_LIMIT),
            ("IoInfo", _IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
    JobObjectExtendedLimitInformation = 9
    info = _EXTENDED_LIMIT()
    info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    ok = kernel32.SetInformationJobObject(
        job,
        JobObjectExtendedLimitInformation,
        ctypes.byref(info),
        ctypes.sizeof(info),
    )
    if not ok:
        kernel32.CloseHandle(job)
        return None
    return job


def _linux_pdeathsig_preexec() -> Callable[[], None] | None:
    if not sys.platform.startswith("linux"):
        return None

    def _set() -> None:
        with contextlib.suppress(Exception):
            libc = ctypes.CDLL("libc.so.6")
            libc.prctl(PR_SET_PDEATHSIG, signal.SIGTERM)

    return _set


@dataclass(frozen=True)
class BackoffPolicy:
    base_s: float = 0.5
    factor: float = 2.0
    cap_s: float = 30.0
    jitter: float = 0.2

    def delay(self, attempt: int) -> float:
        raw = min(self.cap_s, self.base_s * (self.factor ** max(0, attempt - 1)))
        spread = raw * self.jitter
        return max(0.05, raw + random.uniform(-spread, spread))


class CrashLoopBreaker:
    """Trips when > `max_crashes` unexpected restarts occur inside `window_s`."""

    def __init__(self, *, window_s: float = 120.0, max_crashes: int = 5) -> None:
        self.window_s = window_s
        self.max_crashes = max_crashes
        self._timestamps: deque[float] = deque()

    def record(self, now: float | None = None) -> bool:
        ts = time.monotonic() if now is None else now
        cutoff = ts - self.window_s
        while self._timestamps and self._timestamps[0] < cutoff:
            self._timestamps.popleft()
        self._timestamps.append(ts)
        return len(self._timestamps) > self.max_crashes

    def count(self, now: float | None = None) -> int:
        ts = time.monotonic() if now is None else now
        cutoff = ts - self.window_s
        while self._timestamps and self._timestamps[0] < cutoff:
            self._timestamps.popleft()
        return len(self._timestamps)

    def reset(self) -> None:
        self._timestamps.clear()


EXIT_UNAVAILABLE = 78


@dataclass
class ChildSpec:
    name: str
    argv: list[str]
    restart: str = "backoff"  # backoff | immediate | never
    exit_policy: str = "always"  # always | on-failure | never
    critical: bool = True
    health_url: str | None = None
    pipe_heartbeat: bool = False
    heartbeat_timeout_s: float = 10.0
    startup_grace_s: float = 15.0
    env: dict[str, str] | None = None


@dataclass
class _ChildRuntime:
    spec: ChildSpec
    proc: subprocess.Popen[str] | None = None
    status: str = "starting"  # starting | running | stopped | unavailable | crashed
    unavailable_reason: str = ""
    restarts: int = 0
    attempt: int = 0
    next_start_at: float = 0.0
    started_at: float = 0.0
    last_heartbeat_at: float = 0.0
    reader_thread: threading.Thread | None = None


def preferred_python_executable() -> str:
    """Use windowless pythonw.exe on Windows GUI supervisor spawns when present."""
    exe = Path(sys.executable)
    if sys.platform == "win32":
        pyw = exe.with_name("pythonw.exe")
        if pyw.is_file():
            return str(pyw)
    return str(exe)


class Supervisor:
    """Owns child sub-processes, health checks, backoff restarts, and safe-mode fallback."""

    def __init__(
        self,
        specs: list[ChildSpec],
        *,
        data_dir: Path,
        health_interval_s: float = 2.0,
        backoff: BackoffPolicy | None = None,
        breaker: CrashLoopBreaker | None = None,
        on_safe_mode: Callable[[str], None] | None = None,
        safe_mode_recover_s: float = 300.0,
        on_exit_safe_mode: Callable[[str], None] | None = None,
    ) -> None:
        self.data_dir = data_dir
        self.health_interval_s = health_interval_s
        self.backoff = backoff or BackoffPolicy()
        self.breaker = breaker or CrashLoopBreaker()
        self.on_safe_mode = on_safe_mode
        self.on_exit_safe_mode = on_exit_safe_mode
        self.safe_mode_recover_s = max(0.0, float(safe_mode_recover_s))
        self._children: dict[str, _ChildRuntime] = {s.name: _ChildRuntime(spec=s) for s in specs}
        self._stop = threading.Event()
        self._job = _windows_job_object()
        self.safe_mode = False
        self.safe_mode_reason = ""
        self._safe_mode_entered_at: float | None = None
        self._core_healthy_since: float | None = None
        self._last_health_check = 0.0

    def status_snapshot(self) -> dict[str, Any]:
        return {
            "safe_mode": self.safe_mode,
            "safe_mode_reason": self.safe_mode_reason,
            "children": {
                name: {
                    "pid": rt.proc.pid if rt.proc and rt.proc.poll() is None else None,
                    "running": bool(rt.proc and rt.proc.poll() is None),
                    "status": rt.status,
                    "unavailable_reason": rt.unavailable_reason,
                    "restarts": rt.restarts,
                    "last_heartbeat_age_s": round(max(0.0, time.monotonic() - rt.last_heartbeat_at), 1)
                    if rt.last_heartbeat_at
                    else None,
                }
                for name, rt in self._children.items()
            },
        }

    def _write_state(self) -> None:
        with contextlib.suppress(OSError):
            atomic_write_json(self.data_dir / "supervisor.json", self.status_snapshot(), indent=1)

    def _spawn_child(self, rt: _ChildRuntime) -> None:
        spec = rt.spec
        env = {**os.environ, **(spec.env or {})}
        if self.safe_mode:
            env["DRACULA_SAFE_MODE"] = "1"
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
        stdout_pipe = subprocess.PIPE if spec.pipe_heartbeat else None
        preexec = _linux_pdeathsig_preexec()
        proc = subprocess.Popen(
            spec.argv,
            env=env,
            stdout=stdout_pipe,
            stderr=subprocess.STDOUT if spec.pipe_heartbeat else None,
            text=bool(spec.pipe_heartbeat),
            creationflags=creationflags,
            preexec_fn=preexec,  # noqa: PLW1509 — async-signal-safe prctl(PR_SET_PDEATHSIG) on Linux
        )
        if self._job is not None:
            with contextlib.suppress(Exception):
                ctypes.windll.kernel32.AssignProcessToJobObject(self._job, int(proc._handle))
        now = time.monotonic()
        rt.proc = proc
        rt.status = "running"
        rt.started_at = now
        rt.last_heartbeat_at = now
        if spec.pipe_heartbeat and proc.stdout is not None:
            def _read_pipe(p: subprocess.Popen[str] = proc, runtime: _ChildRuntime = rt) -> None:
                assert p.stdout is not None
                for raw in p.stdout:
                    if self._stop.is_set():
                        break
                    line = raw.strip()
                    if not line:
                        continue
                    with contextlib.suppress(ValueError):
                        msg = json.loads(line)
                        if isinstance(msg, dict) and msg.get("type") == "heartbeat":
                            runtime.last_heartbeat_at = time.monotonic()

            t = threading.Thread(target=_read_pipe, name=f"sup-pipe-{spec.name}", daemon=True)
            rt.reader_thread = t
            t.start()

    @staticmethod
    def _probe_http(url: str) -> bool:
        try:
            with urllib.request.urlopen(url, timeout=1.5) as resp:
                return 200 <= resp.status < 300
        except (urllib.error.URLError, OSError, ValueError):
            return False

    def _terminate_child(self, rt: _ChildRuntime) -> None:
        proc = rt.proc
        if proc is None or proc.poll() is not None:
            return
        with contextlib.suppress(OSError):
            proc.terminate()
        try:
            proc.wait(timeout=3.0)
        except subprocess.TimeoutExpired:
            with contextlib.suppress(OSError):
                proc.kill()
            with contextlib.suppress(Exception):
                proc.wait(timeout=2.0)

    def enter_safe_mode(self, reason: str) -> None:
        if self.safe_mode:
            return
        self.safe_mode = True
        self.safe_mode_reason = reason
        self._safe_mode_entered_at = time.monotonic()
        self._core_healthy_since = None
        log.error("Entering safe mode: %s", reason)
        for name, rt in list(self._children.items()):
            if name != "core":
                self._terminate_child(rt)
                rt.proc = None
                if rt.status != "unavailable":
                    rt.status = "stopped"
                rt.next_start_at = float("inf")
        core = self._children.get("core")
        if core is not None:
            self._terminate_child(core)
            core.proc = None
            if "--safe-mode" not in core.spec.argv:
                core.spec.argv = [*core.spec.argv, "--safe-mode"]
            core.next_start_at = time.monotonic()
        self._write_state()
        if self.on_safe_mode is not None:
            with contextlib.suppress(Exception):
                self.on_safe_mode(reason)

    def exit_safe_mode(self, reason: str = "User requested recovery") -> None:
        if not self.safe_mode:
            return
        self.safe_mode = False
        self.safe_mode_reason = ""
        self._safe_mode_entered_at = None
        self._core_healthy_since = None
        self.breaker.reset()
        now = time.monotonic()
        log.info("Exiting safe mode: %s", reason)
        core = self._children.get("core")
        if core is not None:
            self._terminate_child(core)
            core.proc = None
            core.spec.argv = [arg for arg in core.spec.argv if arg != "--safe-mode"]
            core.attempt = 0
            core.next_start_at = now
        for name, rt in list(self._children.items()):
            if name != "core" and rt.status != "unavailable":
                rt.attempt = 0
                rt.next_start_at = now
        self._write_state()
        if self.on_exit_safe_mode is not None:
            with contextlib.suppress(Exception):
                self.on_exit_safe_mode(reason)

    def start_all(self) -> None:
        for rt in self._children.values():
            if rt.status != "unavailable" and (not self.safe_mode or rt.spec.name == "core"):
                self._spawn_child(rt)
        self._write_state()

    def step(self) -> None:
        """Run one supervision cycle (exit-code checks, heartbeats, backoff restarts, recovery)."""
        now = time.monotonic()

        exit_flag = self.data_dir / "exit_safe_mode.flag"
        if exit_flag.is_file():
            with contextlib.suppress(OSError):
                exit_flag.unlink()
            if self.safe_mode:
                self.exit_safe_mode("User requested exit from safe mode")
                return

        shutdown_flag = self.data_dir / "shutdown.flag"
        if shutdown_flag.is_file():
            with contextlib.suppress(OSError):
                shutdown_flag.unlink()
            self.stop()
            return

        summon_flag = self.data_dir / "summon_shell.flag"
        if summon_flag.is_file():
            with contextlib.suppress(OSError):
                summon_flag.unlink()
            shell_rt = self._children.get("shell")
            if shell_rt is not None and not self.safe_mode and shell_rt.status == "stopped":
                shell_rt.spec.argv = [arg for arg in shell_rt.spec.argv if arg != "--background"]
                shell_rt.attempt = 0
                shell_rt.next_start_at = now

        check_health = (now - self._last_health_check) >= self.health_interval_s
        if check_health:
            self._last_health_check = now

        for name, rt in list(self._children.items()):
            if rt.status == "unavailable":
                continue
            if self.safe_mode and name != "core":
                continue
            proc = rt.proc
            if proc is None:
                if now >= rt.next_start_at:
                    self._spawn_child(rt)
                continue

            code = proc.poll()
            unhealthy = False
            if code is not None:
                self._terminate_child(rt)
                rt.proc = None
                if code == EXIT_UNAVAILABLE:
                    rt.status = "unavailable"
                    rt.unavailable_reason = "backend unavailable (exit 78)"
                    rt.next_start_at = float("inf")
                    log.warning("Child %s unavailable (exit %d); disabling restarts", name, code)
                    continue
                if code == 0 and rt.spec.exit_policy == "on-failure":
                    rt.status = "stopped"
                    rt.attempt = 0
                    rt.next_start_at = float("inf")
                    log.info("Child %s exited cleanly (code 0, exit_policy=on-failure)", name)
                    continue
                if rt.spec.restart == "never" or rt.spec.exit_policy == "never":
                    rt.status = "stopped"
                    rt.next_start_at = float("inf")
                    continue
                unhealthy = True
                rt.status = "crashed"
                log.warning("Child %s exited with code %s", name, code)
            elif check_health and (now - rt.started_at) >= rt.spec.startup_grace_s:
                if rt.spec.health_url:
                    if self._probe_http(rt.spec.health_url):
                        rt.last_heartbeat_at = now
                        rt.attempt = 0
                    elif (now - max(rt.last_heartbeat_at, rt.started_at + rt.spec.startup_grace_s)) >= rt.spec.heartbeat_timeout_s:
                        unhealthy = True
                        rt.status = "crashed"
                        log.warning("Child %s missed HTTP health checks; restarting", name)
                elif rt.spec.pipe_heartbeat:
                    if (now - max(rt.last_heartbeat_at, rt.started_at + rt.spec.startup_grace_s)) >= rt.spec.heartbeat_timeout_s:
                        unhealthy = True
                        rt.status = "crashed"
                        log.warning("Child %s missed pipe heartbeat; restarting", name)

            if unhealthy:
                self._terminate_child(rt)
                rt.proc = None
                if rt.spec.restart == "never":
                    rt.status = "stopped"
                    rt.next_start_at = float("inf")
                    continue
                if self.breaker.record(now):
                    self.enter_safe_mode(
                        f"Crash-loop breaker tripped ({self.breaker.count(now)} crashes in {int(self.breaker.window_s)}s; last={name})"
                    )
                    return
                rt.restarts += 1
                rt.attempt += 1
                delay = 0.0 if rt.spec.restart == "immediate" else self.backoff.delay(rt.attempt)
                rt.next_start_at = now + delay

        if self.safe_mode:
            core = self._children.get("core")
            if core is not None and core.proc is not None and core.proc.poll() is None:
                if self._core_healthy_since is None:
                    self._core_healthy_since = now
                elif (now - self._core_healthy_since) >= self.safe_mode_recover_s:
                    self.exit_safe_mode("Core remained healthy past recovery window")
                    return
            else:
                self._core_healthy_since = None

        self._write_state()

    def run_forever(self, *, poll_s: float = 0.2) -> None:
        self.start_all()
        try:
            while not self._stop.is_set():
                self.step()
                self._stop.wait(timeout=poll_s)
        finally:
            self.stop()

    def stop(self) -> None:
        self._stop.set()
        for rt in reversed(list(self._children.values())):
            self._terminate_child(rt)
        if self._job is not None:
            with contextlib.suppress(Exception):
                ctypes.windll.kernel32.CloseHandle(self._job)
            self._job = None
        self._write_state()


def build_default_specs(*, data_dir: Path, port: int = 47821, safe_mode: bool = False,
                        with_shell: bool = True, background: bool = False,
                        with_orb: bool | None = None, with_voice: bool = True,
                        python_exe: str | None = None) -> list[ChildSpec]:
    """Construct the supervised process graph for interactive Dracula launches."""
    exe = python_exe or sys.executable
    active_port = port if is_port_free(port, "127.0.0.1") else pick_free_port(port, "127.0.0.1")
    core_argv = [exe, "-m", "dracula", "core", "--no-window", "--port", str(active_port)]
    if safe_mode:
        core_argv.append("--safe-mode")
    core_env_dict: dict[str, str] = {}
    if with_voice and not safe_mode:
        core_env_dict["DRACULA_VOICE_EXTERNAL"] = "1"
    if with_shell and not safe_mode:
        core_env_dict["DRACULA_SHELL_MANAGED"] = "1"
    core_env = core_env_dict or None
    specs = [
        ChildSpec(
            name="core",
            argv=core_argv,
            restart="backoff",
            exit_policy="always",
            critical=True,
            health_url=f"http://127.0.0.1:{active_port}/api/health",
            heartbeat_timeout_s=10.0,
            startup_grace_s=25.0,
            env=core_env,
        )
    ]
    if with_shell and not safe_mode:
        shell_argv = [exe, "-m", "dracula", "shell"]
        if background:
            shell_argv.append("--background")
        specs.append(
            ChildSpec(
                name="shell",
                argv=shell_argv,
                restart="backoff",
                exit_policy="on-failure",
                critical=False,
            )
        )
    enable_orb = with_shell if with_orb is None else with_orb
    if enable_orb and not safe_mode:
        specs.append(
            ChildSpec(
                name="orb",
                argv=[exe, "-m", "dracula", "orb"],
                restart="backoff",
                exit_policy="always",
                critical=False,
                pipe_heartbeat=True,
                heartbeat_timeout_s=10.0,
                startup_grace_s=20.0,
            )
        )
    if with_voice and not safe_mode:
        specs.append(
            ChildSpec(
                name="voice",
                argv=[exe, "-m", "dracula", "voice"],
                restart="backoff",
                exit_policy="always",
                critical=False,
                pipe_heartbeat=True,
                heartbeat_timeout_s=12.0,
                startup_grace_s=20.0,
            )
        )
    return specs
