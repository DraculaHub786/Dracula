"""Shared subprocess runner for isolated specialist workers (Browser Use & UFO²)."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any

from ... import host, secrets
from .models import Engine, SpecialistRequest, SpecialistResult

_HANDOFF_CUES = ("password", "otp", "one-time", "captcha", "verify you are human", "passkey", "uac", "sign in")


def _worker_env(gemini_key: str | None = None, extra_pythonpath: Path | None = None) -> dict[str, str]:
    env = dict(os.environ)
    env.setdefault("PYTHONUTF8", "1")
    if gemini_key:
        env["GEMINI_API_KEY"] = gemini_key
        env["GOOGLE_API_KEY"] = gemini_key
    if extra_pythonpath is not None:
        existing = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = f"{extra_pythonpath}{os.pathsep}{existing}" if existing else str(extra_pythonpath)
    return env


def parse_worker_output(
    raw_stdout: str,
    raw_stderr: str,
    *,
    request: SpecialistRequest,
    engine: Engine,
    returncode: int,
) -> SpecialistResult:
    """Parse worker JSON safely, redact secrets, enforce evidence and handoff rules."""
    if returncode != 0 and not raw_stdout.strip():
        detail = secrets.redact((raw_stderr or f"worker exited with code {returncode}").strip()[:400])
        return SpecialistResult(
            task_id=request.task_id,
            engine=engine,
            status="failed",
            summary=f"{engine} worker crashed or failed to start.",
            error=detail,
        )
    try:
        data: dict[str, Any] = json.loads(raw_stdout)
    except ValueError as exc:
        detail = secrets.redact(f"invalid worker output: {exc}")
        return SpecialistResult(
            task_id=request.task_id,
            engine=engine,
            status="failed",
            summary=f"{engine} worker returned unreadable output.",
            error=detail,
        )

    summary = secrets.redact(str(data.get("summary") or ""))
    error = secrets.redact(str(data["error"])) if data.get("error") else None
    status = str(data.get("status") or "failed")
    needs_input = bool(data.get("needs_user_input", False))

    # Stop and hand over on credential/CAPTCHA/UAC cues even if worker marked otherwise.
    blob = f"{summary} {error or ''}".casefold()
    if any(cue in blob for cue in _HANDOFF_CUES):
        status = "needs_user_input"
        needs_input = True

    result = SpecialistResult(
        task_id=request.task_id,
        engine=engine,
        status=status if status in ("verified", "failed", "unsupported", "needs_user_input", "cancelled") else "failed",
        summary=summary or f"{engine} finished.",
        evidence=list(data.get("evidence") or []),
        artifacts=list(data.get("artifacts") or []),
        actions_performed=list(data.get("actions_performed") or []),
        needs_user_input=needs_input,
        error=error,
    )
    if result.status == "verified" and not result.evidence:
        return result.model_copy(
            update={
                "status": "failed",
                "error": "missing_evidence",
                "summary": f"{result.summary} (rejected: no verifiable evidence returned)",
            }
        )
    return result


async def run_isolated_worker(
    worker_python: Path,
    worker_script: Path,
    request: SpecialistRequest,
    *,
    engine: Engine,
    extra_pythonpath: Path | None = None,
) -> SpecialistResult:
    """Execute one specialist worker subprocess with timeout and kill-tree cancellation."""
    if not worker_python.is_file():
        return SpecialistResult(
            task_id=request.task_id,
            engine=engine,
            status="unsupported",
            summary=f"{engine} worker environment is not installed at {worker_python}.",
            error="worker_not_installed",
        )

    gemini_key = secrets.get_key("gemini")
    proc = await asyncio.create_subprocess_exec(
        str(worker_python),
        str(worker_script),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=_worker_env(gemini_key, extra_pythonpath),
        **host.child_kwargs(),
    )
    payload = request.model_dump_json().encode("utf-8")
    try:
        stdout_b, stderr_b = await asyncio.wait_for(
            proc.communicate(input=payload),
            timeout=float(request.timeout_seconds),
        )
    except TimeoutError:
        await asyncio.to_thread(host.kill_tree, proc.pid)
        return SpecialistResult(
            task_id=request.task_id,
            engine=engine,
            status="cancelled",
            summary=f"{engine} worker timed out after {request.timeout_seconds}s and was stopped.",
            error="timeout",
        )
    except asyncio.CancelledError:
        await asyncio.shield(asyncio.to_thread(host.kill_tree, proc.pid))
        raise

    return parse_worker_output(
        stdout_b.decode("utf-8", errors="replace"),
        stderr_b.decode("utf-8", errors="replace"),
        request=request,
        engine=engine,
        returncode=int(proc.returncode or 0),
    )
