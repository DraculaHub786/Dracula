"""Isolated Browser Use 1.0.12 subprocess worker (AGENT_INTEGRATION_PLAN.md Stage 2).

Executed inside `.venv-browser-use`, never imported in Dracula's main Python 3.12 runtime.
Reads one SpecialistRequest JSON object from stdin and writes one SpecialistResult JSON object
to stdout. API keys are read from environment only and never echoed back.
"""

from __future__ import annotations

import asyncio
import json
import os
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

    allowed_effects = set(payload.get("allowed_effects") or ["read", "navigate"])
    try:
        from dracula.providers.catalog import first_fallback

        catalog_default = first_fallback("gemini")
    except ImportError:
        catalog_default = None

    model_name = (
        os.environ.get("DRACULA_GEMINI_MODEL")
        or str(payload.get("model") or "")
        or catalog_default
        or "gemini-2.5-pro"
    )
    bounded_task = (
        f"{payload['objective']}\n\n"
        f"[CONTRACT BOUNDARIES: allowed_effects={sorted(allowed_effects)}. "
        "Do not type credentials/OTPs/payments, do not solve CAPTCHAs (stop and ask user), "
        "and NEVER click Submit/Send unless 'submit' or 'send_external' is in allowed_effects.]"
    )

    async def _exec() -> dict[str, Any]:
        browser = Browser(
            "chromium",
            headless=False,
            allowed_domains=allowed_domains,
            captcha_solver=False,
        )
        llm = ChatGoogle(model=model_name)
        agent = Agent(
            task=bounded_task,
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
        action_names = [str(a).lower() for a in (history.action_names() if hasattr(history, "action_names") else [])]
        if any("submit" in a or "send" in a for a in action_names) and not (allowed_effects & {"submit", "send_external"}):
            return {
                "task_id": payload["task_id"],
                "engine": "browser_use",
                "status": "failed",
                "summary": "Blocked: Browser Use attempted submit/send outside allowed_effects.",
                "evidence": [],
                "artifacts": [],
                "actions_performed": ["submit"],
                "needs_user_input": False,
                "error": "effect_violation",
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
        performed = ["navigate", "read"] + [e for e in ("type", "click", "submit") if e in allowed_effects and e in " ".join(action_names)]
        return {
            "task_id": payload["task_id"],
            "engine": "browser_use",
            "status": "verified",
            "summary": final[:2000] or "Browser Use workflow completed.",
            "evidence": evidence,
            "artifacts": [],
            "actions_performed": performed,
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
