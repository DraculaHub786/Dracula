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


def _is_self_window(label: str) -> bool:
    low = f" {label.casefold()} "
    return any(f" {name} " in low or low.strip() == name for name in ("dracula", "jarvis"))  # legacy-migration-shim


def _collect_session_evidence(sessions: Any) -> tuple[list[dict[str, str]], list[str], str]:
    """Extract verifiable window/step evidence produced by UFO² sessions."""
    evidence: list[dict[str, str]] = []
    actions: list[str] = []
    summaries: list[str] = []
    seq = sessions if isinstance(sessions, (list, tuple)) else ([sessions] if sessions is not None else [])
    for sess in seq:
        win = str(getattr(sess, "application_window", "") or getattr(sess, "window_title", "") or "").strip()
        if win:
            if _is_self_window(win):
                raise RuntimeError(f"UFO² targeted Dracula's own window ({win!r})")
            evidence.append({"type": "window", "value": win[:200]})
        res = str(getattr(sess, "result", "") or getattr(sess, "summary", "") or "").strip()
        if res:
            summaries.append(res[:500])
            if not win:
                evidence.append({"type": "session_result", "value": res[:200]})
        for step in getattr(sess, "rounds", ()) or getattr(sess, "steps", ()) or ():
            actions.append(str(step)[:60])
    return evidence[:10], actions[:20], "; ".join(summaries)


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
    for app in payload.get("allowed_apps") or []:
        if _is_self_window(str(app)):
            return {
                "task_id": payload.get("task_id", ""),
                "engine": "ufo2",
                "status": "failed",
                "summary": "Refused: UFO² cannot target Dracula's own UI.",
                "evidence": [],
                "artifacts": [],
                "actions_performed": [],
                "needs_user_input": False,
                "error": "self_target_refused",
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
        try:
            evidence, actions, summary = _collect_session_evidence(getattr(pool, "sessions", sessions))
        except RuntimeError as exc:
            return {
                "task_id": payload["task_id"],
                "engine": "ufo2",
                "status": "failed",
                "summary": str(exc),
                "evidence": [],
                "artifacts": [],
                "actions_performed": [],
                "needs_user_input": False,
                "error": "self_target_refused",
            }
        if not evidence:
            return {
                "task_id": payload["task_id"],
                "engine": "ufo2",
                "status": "failed",
                "summary": "UFO² session finished without verifiable window or session evidence.",
                "evidence": [],
                "artifacts": [],
                "actions_performed": actions,
                "needs_user_input": False,
                "error": "missing_evidence",
            }
        return {
            "task_id": payload["task_id"],
            "engine": "ufo2",
            "status": "verified",
            "summary": summary or "UFO² Windows workflow completed and verified.",
            "evidence": evidence,
            "artifacts": [],
            "actions_performed": actions or ["read"],
            "needs_user_input": False,
            "error": None,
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
