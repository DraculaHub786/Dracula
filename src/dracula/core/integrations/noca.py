"""NVIDIA NOCA optional specialist adapter via WSL2 `wsl.exe --exec` (DEC-026).

NOCA runs inside a WSL2 Ubuntu operator host + Docker sandbox and controls the Windows
desktop through Windows OpenSSH controllers (ports 8000-8002). Because NOCA sends
screenshots to the configured cloud model provider and runs outside Dracula's tool
allowlist, this adapter is:
- Windows-only and OFF by default (opt-in via Settings -> Specialists -> NOCA).
- Always blocked when `privacy_mode == "local"`.
- Always gated on explicit human approval in Dracula's orchestrator.
- Never invoked through a shell (`--exec`), never passes `--approve-tools`, and always
  calls `task stop` on timeout or cancellation.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import time
from collections.abc import Awaitable, Callable
from typing import Any

from ... import host, secrets
from .. import self_target
from .models import SpecialistEvidence, SpecialistRequest, SpecialistResult

NocaRunner = Callable[..., Awaitable[tuple[int, str]]]
FeedbackCallback = Callable[[str, str, dict[str, Any]], Awaitable[bool]]

DEFAULT_DISTRO = os.environ.get("DRACULA_NOCA_DISTRO") or "Ubuntu"
DEFAULT_BIN = os.environ.get("DRACULA_NOCA_BIN") or "noca"
DEFAULT_SANDBOX = os.environ.get("DRACULA_NOCA_SANDBOX") or "win-agent"
DEFAULT_VM = os.environ.get("DRACULA_NOCA_VM") or "win-desktop"
POLL_INTERVAL_S = 2.0

_STATUS_KEY_RE = re.compile(r"(?im)\b(?:status|state)\s*[:=]\s*([a-z_-]+)")


async def _default_noca(
    *args: str,
    timeout: float = 30.0,
    distro: str = DEFAULT_DISTRO,
    noca_bin: str = DEFAULT_BIN,
) -> tuple[int, str]:
    cmd = ["wsl.exe", "-d", distro, "--exec", noca_bin, *args]
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        **host.child_kwargs(),
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except (TimeoutError, asyncio.CancelledError):
        proc.kill()
        with contextlib.suppress(Exception):
            await proc.wait()
        raise
    return proc.returncode or 0, out.decode("utf-8", "replace")


def _parse_json_or_text(raw: str) -> dict[str, Any]:
    text = raw.strip()
    if not text:
        return {}
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            return data
    except ValueError:
        pass
    match = _STATUS_KEY_RE.search(text)
    if match:
        return {"status": match.group(1).lower(), "raw": text}
    return {"raw": text}


def _extract_status(raw: str) -> str:
    data = _parse_json_or_text(raw)
    val = str(data.get("status") or data.get("state") or "").strip().lower().replace("-", "_")
    return val


def _extract_feedback_items(raw: str) -> list[dict[str, Any]]:
    text = raw.strip()
    if not text:
        return []
    try:
        parsed = json.loads(text)
        if isinstance(parsed, list):
            return [x for x in parsed if isinstance(x, dict)]
        if isinstance(parsed, dict):
            for key in ("requests", "items", "feedback", "pending"):
                val = parsed.get(key)
                if isinstance(val, list):
                    return [x for x in val if isinstance(x, dict)]
            if parsed.get("request_id") or parsed.get("id"):
                return [parsed]
    except ValueError:
        pass
    return []


class NocaAdapter:
    """Bounded Windows-only adapter wrapping the NOCA CLI inside WSL2 Ubuntu."""

    def __init__(
        self,
        *,
        distro: str = DEFAULT_DISTRO,
        noca_bin: str = DEFAULT_BIN,
        sandbox: str = DEFAULT_SANDBOX,
        vm_name: str = DEFAULT_VM,
        runner: NocaRunner | None = None,
        poll_interval_s: float = POLL_INTERVAL_S,
    ) -> None:
        self.distro = distro
        self.noca_bin = noca_bin
        self.sandbox = sandbox
        self.vm_name = vm_name
        self._runner = runner
        self._poll_interval_s = max(0.05, float(poll_interval_s))
        self._active_task_id: str | None = None

    async def _call(self, *args: str, timeout: float = 30.0) -> tuple[int, str]:
        if self._runner is not None:
            return await self._runner(*args, timeout=timeout)
        return await _default_noca(*args, timeout=timeout, distro=self.distro, noca_bin=self.noca_bin)

    async def health_check(self) -> dict[str, Any]:
        if not host.IS_WINDOWS:
            return {
                "available": False,
                "engine": "noca",
                "detail": "NOCA Windows target integration is Windows-only.",
            }
        try:
            rc, out = await self._call("router", "status", timeout=10.0)
        except FileNotFoundError:
            return {
                "available": False,
                "engine": "noca",
                "detail": "WSL2/noca CLI not found.",
            }
        except Exception as exc:
            return {
                "available": False,
                "engine": "noca",
                "detail": secrets.redact(f"{type(exc).__name__}: {exc}")[:200],
            }
        ok = rc == 0
        return {
            "available": ok,
            "engine": "noca",
            "detail": secrets.redact(out.strip())[:200] or ("ready" if ok else "noca router unavailable"),
        }

    async def cancel(self, task_id: str) -> bool:
        """Stop an active NOCA sandbox task; falls back to stopping Windows VM services."""
        tid = task_id or self._active_task_id
        if not tid:
            return False
        try:
            rc, _ = await self._call("task", "stop", self.sandbox, "--task-id", tid, timeout=15.0)
            if rc == 0:
                return True
        except Exception:
            pass
        try:
            rc, _ = await self._call("vm", "services", "stop", self.vm_name, timeout=15.0)
            return rc == 0
        except Exception:
            return False

    async def run_bounded_task(
        self,
        request: SpecialistRequest,
        *,
        on_feedback: FeedbackCallback | None = None,
    ) -> SpecialistResult:
        if not host.IS_WINDOWS:
            return SpecialistResult(
                task_id=request.task_id,
                engine="noca",
                status="unsupported",
                summary="NOCA Windows control only runs on Windows.",
                error="windows_only",
            )
        for app in request.allowed_apps:
            if self_target.title_is_ours(app):
                return SpecialistResult(
                    task_id=request.task_id,
                    engine="noca",
                    status="failed",
                    summary="Refused: NOCA cannot target Dracula's own window.",
                    error="self_target_refused",
                )
        if self_target.title_is_ours(request.objective):
            return SpecialistResult(
                task_id=request.task_id,
                engine="noca",
                status="failed",
                summary="Refused: NOCA cannot act on Dracula's own window.",
                error="self_target_refused",
            )
        if not request.approval_grant_id:
            return SpecialistResult(
                task_id=request.task_id,
                engine="noca",
                status="failed",
                summary="Refused: NOCA requires explicit approval because screenshots leave the machine.",
                error="approval_required",
            )
        if self._active_task_id is not None:
            return SpecialistResult(
                task_id=request.task_id,
                engine="noca",
                status="failed",
                summary="Another NOCA task is already running. Wait or press Stop first.",
                error="busy",
            )

        self._active_task_id = request.task_id
        # Leave headroom before run_bounded cancels us so `task stop` completes cleanly.
        deadline = time.monotonic() + max(5.0, float(request.timeout_seconds) - 10.0)
        try:
            rc, start_out = await self._call(
                "task",
                "start",
                self.sandbox,
                "--task-id",
                request.task_id,
                "--query",
                request.objective,
                timeout=30.0,
            )
            if rc != 0:
                return SpecialistResult(
                    task_id=request.task_id,
                    engine="noca",
                    status="failed",
                    summary=f"NOCA failed to start task: {secrets.redact(start_out.strip())[:300]}",
                    error="start_failed",
                )

            while True:
                if time.monotonic() >= deadline:
                    await self.cancel(request.task_id)
                    return SpecialistResult(
                        task_id=request.task_id,
                        engine="noca",
                        status="failed",
                        summary="NOCA task timed out and was stopped.",
                        error="timeout",
                    )

                s_rc, status_raw = await self._call(
                    "task",
                    "status",
                    self.sandbox,
                    "--task-id",
                    request.task_id,
                    timeout=15.0,
                )
                if s_rc != 0:
                    await self.cancel(request.task_id)
                    return SpecialistResult(
                        task_id=request.task_id,
                        engine="noca",
                        status="failed",
                        summary=f"NOCA status failed: {secrets.redact(status_raw.strip())[:240]}",
                        error="status_failed",
                    )

                state = _extract_status(status_raw)
                if state == "completed":
                    _, result_raw = await self._call(
                        "task",
                        "result",
                        self.sandbox,
                        "--task-id",
                        request.task_id,
                        timeout=20.0,
                    )
                    clean = secrets.redact(result_raw.strip())[:1500]
                    return SpecialistResult(
                        task_id=request.task_id,
                        engine="noca",
                        status="verified",
                        summary=f"NOCA reports done. {clean}".strip(),
                        evidence=[
                            SpecialistEvidence(type="noca_status", value="completed"),
                            *([SpecialistEvidence(type="noca_result", value=clean[:500])] if clean else []),
                        ],
                    )
                if state in ("stopped", "cancelled", "canceled"):
                    return SpecialistResult(
                        task_id=request.task_id,
                        engine="noca",
                        status="cancelled",
                        summary="NOCA task was stopped.",
                        error="cancelled",
                    )
                if state in ("failed", "interrupted", "error"):
                    return SpecialistResult(
                        task_id=request.task_id,
                        engine="noca",
                        status="failed",
                        summary=f"NOCA task {state}: {secrets.redact(status_raw.strip())[:300]}",
                        error=state,
                    )
                if state in ("awaiting_feedback", "waiting_feedback", "waiting", "paused"):
                    _, fb_raw = await self._call(
                        "task",
                        "feedback",
                        "list",
                        self.sandbox,
                        "--task-id",
                        request.task_id,
                        timeout=15.0,
                    )
                    items = _extract_feedback_items(fb_raw)
                    if not items or on_feedback is None:
                        await self.cancel(request.task_id)
                        return SpecialistResult(
                            task_id=request.task_id,
                            engine="noca",
                            status="failed",
                            summary="NOCA requested tool feedback without an approval handler; task stopped.",
                            error="feedback_unhandled",
                        )
                    for item in items:
                        req_id = str(item.get("request_id") or item.get("id") or "")
                        tool_name = str(item.get("tool") or item.get("action") or "noca_tool")
                        args = item.get("args") or item.get("arguments") or item
                        if not isinstance(args, dict):
                            args = {"detail": str(args)}
                        approved = await on_feedback(req_id, tool_name, args)
                        decision = "approve" if approved else "deny"
                        await self._call(
                            "task",
                            "respond",
                            self.sandbox,
                            "--task-id",
                            request.task_id,
                            "--request-id",
                            req_id,
                            "--decision",
                            decision,
                            timeout=15.0,
                        )
                        if not approved:
                            await self.cancel(request.task_id)
                            return SpecialistResult(
                                task_id=request.task_id,
                                engine="noca",
                                status="cancelled",
                                summary=f"User denied NOCA tool request ({tool_name}).",
                                error="approval_denied",
                            )
                    # Resume without --query after all pending feedback items are approved.
                    await self._call(
                        "task",
                        "start",
                        self.sandbox,
                        "--task-id",
                        request.task_id,
                        timeout=20.0,
                    )
                    await asyncio.sleep(self._poll_interval_s)
                    continue
                if state in ("running", "pending", "queued", "starting", "in_progress"):
                    await asyncio.sleep(self._poll_interval_s)
                    continue

                # Fail closed on unknown states rather than looping forever or pretending success.
                await self.cancel(request.task_id)
                return SpecialistResult(
                    task_id=request.task_id,
                    engine="noca",
                    status="failed",
                    summary=f"Unknown NOCA task state ({state or 'empty'}); failing closed.",
                    error="unknown_status",
                )
        except asyncio.CancelledError:
            await self.cancel(request.task_id)
            raise
        finally:
            if self._active_task_id == request.task_id:
                self._active_task_id = None
