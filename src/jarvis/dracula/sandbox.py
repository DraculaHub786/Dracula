"""T10.1: isolated subprocess sandbox with wall timeout and resource limits for approved skills."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Child script executes inside `-I` (isolated Python mode) so user site-packages and cwd leaks are blocked.
_CHILD_RUNNER = """
import importlib.util, json, math, os, sys
from pathlib import Path

skill_file = Path(sys.argv[1])
payload = json.loads(sys.argv[2])
max_mem_mb = int(sys.argv[3])
max_cpu_s = max(1, math.ceil(float(sys.argv[4])))

if os.name == "posix":
    try:
        import resource
        mem_bytes = max_mem_mb * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_CPU, (max_cpu_s, max_cpu_s))
        resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))
        try:
            resource.setrlimit(resource.RLIMIT_AS, (mem_bytes, mem_bytes))
        except (ValueError, OSError):
            pass
    except Exception:
        pass

spec = importlib.util.spec_from_file_location("_user_skill", skill_file)
if spec is None or spec.loader is None:
    raise RuntimeError(f"Cannot load skill module from {skill_file}")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
run_fn = getattr(mod, "run", None)
if not callable(run_fn):
    raise AttributeError("Skill must define callable run(payload)")
result = run_fn(payload)
print(json.dumps({"result": result}, ensure_ascii=False))
"""


@dataclass(frozen=True)
class SkillSandboxResult:
    ok: bool
    returncode: int | None
    stdout: str
    stderr: str
    timed_out: bool
    killed: bool
    duration_s: float
    output: Any = None


def _safe_env() -> dict[str, str]:
    """Build a minimal environment for skill subprocesses without leaking API keys or credentials."""
    keep = ("PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP", "HOME", "LANG")
    env = {k: os.environ[k] for k in keep if k in os.environ}
    env["PYTHONNOUSERSITE"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _kill_process_tree(proc: subprocess.Popen[str]) -> bool:
    """Terminate a timed-out sandboxed process and any child processes it spawned."""
    if proc.poll() is not None:
        return False
    if sys.platform == "win32":
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                timeout=3.0,
                check=False,
            )
        except OSError:
            pass
    else:
        try:
            import signal
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
    try:
        proc.kill()
        proc.wait(timeout=2.0)
    except (OSError, subprocess.TimeoutExpired):
        pass
    return True


def run_sandboxed_skill(
    skill_dir: Path,
    payload: dict[str, Any] | None = None,
    *,
    timeout_s: float = 5.0,
    max_memory_mb: int = 256,
) -> SkillSandboxResult:
    """Run an approved user/drafted skill inside a bounded subprocess with minimal env."""
    manifest = skill_dir / "manifest.json"
    if not manifest.is_file():
        raise FileNotFoundError(f"Missing skill manifest: {manifest}")
    meta = json.loads(manifest.read_text(encoding="utf-8"))
    if meta.get("approved") is not True:
        raise PermissionError(f"Unapproved skill {meta.get('name', skill_dir.name)!r} cannot execute.")

    skill_file = skill_dir / "skill.py"
    if not skill_file.is_file():
        raise FileNotFoundError(f"Missing skill module: {skill_file}")

    bounded_timeout = max(0.05, min(float(timeout_s), 60.0))
    bounded_mem = max(32, min(int(max_memory_mb), 2048))
    popen_kwargs: dict[str, Any] = {
        "cwd": str(skill_dir),
        "env": _safe_env(),
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
    }
    if sys.platform == "win32":
        popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        popen_kwargs["start_new_session"] = True

    started = time.monotonic()
    proc = subprocess.Popen(
        [
            sys.executable,
            "-I",
            "-c",
            _CHILD_RUNNER,
            str(skill_file.resolve()),
            json.dumps(payload or {}),
            str(bounded_mem),
            str(bounded_timeout),
        ],
        **popen_kwargs,
    )
    try:
        stdout, stderr = proc.communicate(timeout=bounded_timeout)
        duration = round(time.monotonic() - started, 4)
        parsed = None
        if proc.returncode == 0 and stdout.strip():
            last_line = stdout.strip().splitlines()[-1]
            try:
                parsed = json.loads(last_line).get("result")
            except json.JSONDecodeError:
                parsed = None
        return SkillSandboxResult(
            ok=proc.returncode == 0,
            returncode=proc.returncode,
            stdout=stdout,
            stderr=stderr,
            timed_out=False,
            killed=False,
            duration_s=duration,
            output=parsed,
        )
    except subprocess.TimeoutExpired:
        killed = _kill_process_tree(proc)
        try:
            stdout, stderr = proc.communicate(timeout=1.0)
        except subprocess.TimeoutExpired:
            stdout, stderr = "", ""
        duration = round(time.monotonic() - started, 4)
        return SkillSandboxResult(
            ok=False,
            returncode=proc.returncode,
            stdout=stdout,
            stderr=stderr,
            timed_out=True,
            killed=killed,
            duration_s=duration,
        )
