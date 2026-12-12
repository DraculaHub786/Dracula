"""Isolated UFO² Windows subprocess worker (AGENT_INTEGRATION_PLAN.md Stage 3).

Executed inside a separate Python 3.10/3.11 environment with `external/UFO` on PYTHONPATH.
Reads one SpecialistRequest JSON object from stdin and writes one SpecialistResult JSON object
to stdout.
"""

from __future__ import annotations

import asyncio
import json
import sys
from typing import Any


def _run_ufo2(payload: dict[str, Any]) -> dict[str, Any]:
    if sys.platform != "win32":
        return {
            "task_id": payload.get("task_id", ""),
            "engine": "ufo2",
            "status": "unsupported",
            "summary": "UFO² only runs on Windows.",
            "evidence": [],
            "artifacts": [],
            "actions_performed": [],
            "needs_user_input": False,
            "error": "windows_only",
        }
    try:
        from ufo.module.session_pool import SessionFactory, SessionPool  # type: ignore[import-not-found]
    except ImportError as exc:
        return {
            "task_id": payload.get("task_id", ""),
            "engine": "ufo2",
            "status": "unsupported",
            "summary": "UFO² is not installed in the isolated UFO worker environment.",
            "evidence": [],
            "artifacts": [],
            "actions_performed": [],
            "needs_user_input": False,
            "error": str(exc),
        }

    async def _exec() -> dict[str, Any]:
        sessions = SessionFactory().create_session(
            task=str(payload["task_id"]),
            mode="normal",
            plan="",
            request=str(payload["objective"]),
        )
        pool = SessionPool(sessions)
        await pool.run_all()
        return {
            "task_id": payload["task_id"],
            "engine": "ufo2",
            "status": "failed",
            "summary": "UFO² session finished; attach window/file verifier evidence before marking verified.",
            "evidence": [],
            "artifacts": [],
            "actions_performed": [],
            "needs_user_input": False,
            "error": "missing_evidence",
        }

    return asyncio.run(_exec())


def main() -> int:
    raw = sys.stdin.read()
    payload = json.loads(raw)
    result = _run_ufo2(payload)
    sys.stdout.write(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
