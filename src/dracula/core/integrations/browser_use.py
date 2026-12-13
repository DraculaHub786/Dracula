"""Browser Use 1.0.12 isolated adapter (AGENT_INTEGRATION_PLAN.md Stage 2)."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any

from ... import host
from ...config import ROOT
from ._worker import _worker_env, cancel_active_worker, run_isolated_worker
from .models import SpecialistRequest, SpecialistResult

DEFAULT_VENV = Path(os.environ.get("DRACULA_BROWSER_USE_VENV") or (ROOT / ".venv-browser-use"))
DEFAULT_BROWSER_USE_ROOT = Path(os.environ.get("DRACULA_BROWSER_USE_ROOT") or (ROOT / "external" / "browser-use"))
WORKER_SCRIPT = Path(__file__).resolve().parent / "workers" / "browser_use_worker.py"
_DISALLOWED_BROWSER_EFFECTS = frozenset({"delete", "install", "spend", "auth_grant"})


def _venv_python(venv_dir: Path) -> Path:
    return venv_dir / ("Scripts" if host.IS_WINDOWS else "bin") / ("python.exe" if host.IS_WINDOWS else "python")


class BrowserUseAdapter:
    """Bounded adapter invoking Browser Use only inside its isolated worker venv."""

    def __init__(
        self,
        venv_dir: Path | None = None,
        browser_use_root: Path | None = None,
        worker_script: Path | None = None,
    ) -> None:
        self.venv_dir = venv_dir or DEFAULT_VENV
        self.browser_use_root = browser_use_root or DEFAULT_BROWSER_USE_ROOT
        self.worker_script = worker_script or WORKER_SCRIPT
        self._active_pids: dict[str, int] = {}

    @property
    def worker_python(self) -> Path:
        return _venv_python(self.venv_dir)

    async def health_check(self) -> dict[str, Any]:
        py = self.worker_python
        if not py.is_file():
            return {
                "available": False,
                "engine": "browser_use",
                "detail": f"Isolated environment not found at {py}.",
            }
        extra = self.browser_use_root if self.browser_use_root.is_dir() else None
        proc = await asyncio.create_subprocess_exec(
            str(py), "-c", "import browser_use; print(getattr(browser_use, '__version__', 'installed'))",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=_worker_env(extra_pythonpath=extra),
            **host.child_kwargs(),
        )
        out, err = await proc.communicate()
        ok = proc.returncode == 0
        return {
            "available": ok,
            "engine": "browser_use",
            "detail": (out if ok else err).decode("utf-8", errors="replace").strip()[:200],
        }

    async def cancel(self, task_id: str) -> bool:
        """Stop a running Browser Use worker process tree."""
        return await cancel_active_worker(task_id, active_pids=self._active_pids)

    async def run_bounded_task(
        self,
        request: SpecialistRequest,
        *,
        gemini_model: str | None = None,
    ) -> SpecialistResult:
        if not self.worker_python.is_file():
            return SpecialistResult(
                task_id=request.task_id,
                engine="browser_use",
                status="unsupported",
                summary=f"browser_use worker environment is not installed at {self.worker_python}.",
                error="worker_not_installed",
            )
        if not request.allowed_domains:
            return SpecialistResult(
                task_id=request.task_id,
                engine="browser_use",
                status="failed",
                summary="Refused: Browser Use requires non-empty allowed_domains from the Task Contract.",
                error="missing_allowed_domains",
            )
        if set(request.allowed_effects) & _DISALLOWED_BROWSER_EFFECTS:
            return SpecialistResult(
                task_id=request.task_id,
                engine="browser_use",
                status="failed",
                summary="Refused: Browser Use cannot perform credential grants, deletions, installs, or payments.",
                error="disallowed_effect",
            )
        if not set(request.allowed_effects) <= {"read", "navigate"}:
            if not request.approval_grant_id:
                return SpecialistResult(
                    task_id=request.task_id,
                    engine="browser_use",
                    status="failed",
                    summary="Refused: mutating browser specialist tasks require a Dracula approval grant.",
                    error="approval_required",
                )
        return await run_isolated_worker(
            self.worker_python,
            self.worker_script,
            request,
            engine="browser_use",
            extra_pythonpath=self.browser_use_root if self.browser_use_root.is_dir() else None,
            gemini_model=gemini_model,
            active_pids=self._active_pids,
        )
