"""Isolated Browser Use 1.0.12 subprocess worker (AGENT_INTEGRATION_PLAN.md Stage 2).

Executed inside `.venv-browser-use`, never imported in Dracula's main Python 3.12 runtime.
Reads one SpecialistRequest JSON object from stdin and writes one SpecialistResult JSON object
to stdout. API keys are read from environment only and never echoed back.
"""

from __future__ import annotations

import asyncio
import json
import sys
from typing import Any


def _run_browser_use(payload: dict[str, Any]) -> dict[str, Any]:
    try:
        from browser_use import Agent, Browser, ChatGoogle  # type: ignore[import-not-found]
    except ImportError as exc:
        return {
            "task_id": payload.get("task_id", ""),
            "engine": "browser_use",
            "status": "unsupported",
            "summary": "browser-use==1.0.12 is not installed in the browser worker environment.",
            "evidence": [],
            "artifacts": [],
            "actions_performed": [],
            "needs_user_input": False,
            "error": str(exc),
        }

    allowed_domains = list(payload.get("allowed_domains") or [])
    if not allowed_domains:
        return {
            "task_id": payload.get("task_id", ""),
            "engine": "browser_use",
            "status": "failed",
            "summary": "Browser Use worker refused to start without allowed_domains.",
            "evidence": [],
            "artifacts": [],
            "actions_performed": [],
            "needs_user_input": False,
            "error": "missing_allowed_domains",
        }

    async def _exec() -> dict[str, Any]:
        browser = Browser(
            "chromium",
            headless=False,
            allowed_domains=allowed_domains,
            captcha_solver=False,
        )
        llm = ChatGoogle(model="gemini-2.5-flash")
        agent = Agent(
            task=str(payload["objective"]),
            llm=llm,
            browser=browser,
            web_search=False,
            judge=True,
        )
        history = await agent.run(
            max_steps=int(payload.get("max_steps") or 8),
            timeout=int(payload.get("timeout_seconds") or 90),
        )
        judgement = getattr(history, "judgement", None)
        if judgement and (
            getattr(judgement, "bot_block_or_captcha_detected", False)
            or getattr(judgement, "prompt_injection_detected", False)
        ):
            reason = "CAPTCHA/bot check detected" if getattr(judgement, "bot_block_or_captcha_detected", False) else "prompt injection detected"
            return {
                "task_id": payload["task_id"],
                "engine": "browser_use",
                "status": "needs_user_input",
                "summary": f"Handed over to user: {reason}.",
                "evidence": [],
                "artifacts": [],
                "actions_performed": ["navigate"],
                "needs_user_input": True,
                "error": reason,
            }
        urls = [str(u) for u in (history.urls() if hasattr(history, "urls") else []) if u]
        final = str(history.final_result() or "") if hasattr(history, "final_result") else ""
        evidence = [{"type": "url", "value": u} for u in urls[:10]]
        if not evidence:
            return {
                "task_id": payload["task_id"],
                "engine": "browser_use",
                "status": "failed",
                "summary": "Browser Use finished without verifiable URL evidence.",
                "evidence": [],
                "artifacts": [],
                "actions_performed": [],
                "needs_user_input": False,
                "error": "missing_evidence",
            }
        return {
            "task_id": payload["task_id"],
            "engine": "browser_use",
            "status": "verified",
            "summary": final[:2000] or "Browser Use workflow completed.",
            "evidence": evidence,
            "artifacts": [],
            "actions_performed": ["navigate", "read"],
            "needs_user_input": False,
            "error": None,
        }

    return asyncio.run(_exec())


def main() -> int:
    raw = sys.stdin.read()
    payload = json.loads(raw)
    result = _run_browser_use(payload)
    sys.stdout.write(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
