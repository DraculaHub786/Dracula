"""Browser Use 1.0.12 isolated adapter (AGENT_INTEGRATION_PLAN.md Stage 2)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from ... import host
from ...config import ROOT
from ._worker import run_isolated_worker
from .models import SpecialistRequest, SpecialistResult

DEFAULT_VENV = ROOT / ".venv-browser-use"
WORKER_SCRIPT = Path(__file__).resolve().parent / "workers" / "browser_use_worker.py"


def _venv_python(venv_dir: Path) -> Path:
    return venv_dir / ("Scripts" if host.IS_WINDOWS else "bin") / ("python.exe" if host.IS_WINDOWS else "python")


class BrowserUseAdapter:
    """Bounded adapter invoking Browser Use only inside its isolated worker venv."""

    def __init__(self, venv_dir: Path | None = None, worker_script: Path | None = None) -> None:
        self.venv_dir = venv_dir or DEFAULT_VENV
        self.worker_script = worker_script or WORKER_SCRIPT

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
        proc = await asyncio.create_subprocess_exec(
            str(py), "-c", "import browser_use; print(getattr(browser_use, '__version__', 'installed'))",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            **host.child_kwargs(),
        )
        out, err = await proc.communicate()
        ok = proc.returncode == 0
        return {
            "available": ok,
            "engine": "browser_use",
            "detail": (out if ok else err).decode("utf-8", errors="replace").strip()[:200],
        }

    async def run_bounded_task(self, request: SpecialistRequest) -> SpecialistResult:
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
        )
