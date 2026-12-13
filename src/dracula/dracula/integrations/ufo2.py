"""Microsoft UFO² isolated Windows desktop adapter (AGENT_INTEGRATION_PLAN.md Stage 3)."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any

from ... import host
from ...config import ROOT
from .. import self_target
from ._worker import _worker_env, cancel_active_worker, run_isolated_worker
from .models import SpecialistRequest, SpecialistResult

DEFAULT_VENV = Path(os.environ.get("DRACULA_UFO2_VENV") or (ROOT / ".venv-ufo2"))
DEFAULT_UFO_ROOT = Path(os.environ.get("DRACULA_UFO2_ROOT") or (ROOT / "external" / "UFO"))
WORKER_SCRIPT = Path(__file__).resolve().parent / "workers" / "ufo2_worker.py"
_HIGH_RISK_EFFECTS = frozenset({"delete", "install", "spend", "auth_grant", "send_external"})


def _venv_python(venv_dir: Path) -> Path:
    return venv_dir / ("Scripts" if host.IS_WINDOWS else "bin") / ("python.exe" if host.IS_WINDOWS else "python")


class UFO2Adapter:
    """Bounded Windows-only adapter invoking UFO² in an isolated Python 3.10/3.11 environment."""

    def __init__(
        self,
        venv_dir: Path | None = None,
        ufo_root: Path | None = None,
        worker_script: Path | None = None,
    ) -> None:
        self.venv_dir = venv_dir or DEFAULT_VENV
        self.ufo_root = ufo_root or DEFAULT_UFO_ROOT
        self.worker_script = worker_script or WORKER_SCRIPT
        self._active_pids: dict[str, int] = {}

    @property
    def worker_python(self) -> Path:
        return _venv_python(self.venv_dir)

    async def health_check(self) -> dict[str, Any]:
        if not host.IS_WINDOWS:
            return {
                "available": False,
                "engine": "ufo2",
                "detail": "UFO² is Windows-only and unavailable on this OS.",
            }
        py = self.worker_python
        if not py.is_file():
            return {
                "available": False,
                "engine": "ufo2",
                "detail": f"Isolated UFO² environment not found at {py}.",
            }
        extra = self.ufo_root if self.ufo_root.is_dir() else None
        proc = await asyncio.create_subprocess_exec(
            str(py), "-c", "import ufo; print('ufo2-ready')",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=_worker_env(extra_pythonpath=extra),
            **host.child_kwargs(),
        )
        out, err = await proc.communicate()
        ok = proc.returncode == 0
        return {
            "available": ok,
            "engine": "ufo2",
            "detail": (out if ok else err).decode("utf-8", errors="replace").strip()[:200],
        }

    async def cancel(self, task_id: str) -> bool:
        """Stop a running UFO² worker process tree."""
        return await cancel_active_worker(task_id, active_pids=self._active_pids)

    async def run_bounded_task(self, request: SpecialistRequest) -> SpecialistResult:
        if not host.IS_WINDOWS:
            return SpecialistResult(
                task_id=request.task_id,
                engine="ufo2",
                status="unsupported",
                summary="UFO² only runs on Windows.",
                error="windows_only",
            )
        # Never allow targeting Dracula's own window or approval UI.
        for app in request.allowed_apps:
            if self_target.title_is_ours(app):
                return SpecialistResult(
                    task_id=request.task_id,
                    engine="ufo2",
                    status="failed",
                    summary="Refused: UFO² cannot target Dracula's own approval or HUD window.",
                    error="self_target_refused",
                )
        if self_target.title_is_ours(request.objective):
            return SpecialistResult(
                task_id=request.task_id,
                engine="ufo2",
                status="failed",
                summary="Refused: UFO² cannot act on Dracula's own window.",
                error="self_target_refused",
            )
        if (set(request.allowed_effects) & _HIGH_RISK_EFFECTS) and not request.approval_grant_id:
            return SpecialistResult(
                task_id=request.task_id,
                engine="ufo2",
                status="failed",
                summary="Refused: high-risk UFO² action requires explicit Dracula approval.",
                error="approval_required",
            )
        return await run_isolated_worker(
            self.worker_python,
            self.worker_script,
            request,
            engine="ufo2",
            extra_pythonpath=self.ufo_root if self.ufo_root.is_dir() else None,
            active_pids=self._active_pids,
        )
