"""Phase C8 verification tests: licence audit, secret/gitignore hygiene,
expanded fuzzing across C7 tool models, SSRF validator, and provider SSE parser.
"""

from __future__ import annotations

import importlib.util
import random
from pathlib import Path

import httpx2 as httpx
import pytest
from pydantic import ValidationError

from dracula import secrets
from dracula.config import PROVIDER_BY_ID
from dracula.providers.base import Completion
from dracula.providers.gemini_native import GeminiNativeProvider
from dracula.tools.calendar_tools import CalendarCreateArgs, CalendarListArgs
from dracula.tools.comms import SendArgs
from dracula.tools.registry import ToolError
from dracula.tools.timer_tools import ReminderSetArgs, TimerSetArgs
from dracula.tools.web_tools import WebFetchArgs, WebSearchArgs, validate_public_url


def _load_script(name: str, rel_path: str):
    spec = importlib.util.spec_from_file_location(name, Path(rel_path).resolve())
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_c8_fuzz_tool_args_and_ssrf_bounds() -> None:
    """C8.5: 320-case fuzz across new C7 Pydantic args models and URL/SSRF validator."""
    rng = random.Random(20261213)
    alphabet = (
        "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
        " :/\\.?&=#_-@[]{}'\"\n\t\x00"
    )
    for i in range(320):
        s = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 120)))
        for model_cls, payload in (
            (WebSearchArgs, {"query": s, "limit": rng.randint(-3, 15)}),
            (WebFetchArgs, {"url": s, "max_chars": rng.randint(0, 25_000)}),
            (CalendarListArgs, {"limit": rng.randint(-5, 150), "from_date": s}),
            (CalendarCreateArgs, {"title": s, "starts_at": s, "location": s}),
            (SendArgs, {"to": [s], "subject": s, "body": s}),
            (TimerSetArgs, {"duration": s, "label": s}),
            (ReminderSetArgs, {"message": s, "minutes": rng.uniform(-5, 12000), "time": s}),
        ):
            try:
                model_cls.model_validate(payload)
            except ValidationError:
                pass

        try:
            url = validate_public_url(s, resolve_dns=False)
            assert url.startswith(("http://", "https://"))
        except ToolError:
            pass

    for internal in (
        "http://0.0.0.0/",
        "http://[::1]/",
        "http://192.168.1.1/",
        "http://172.16.0.1/",
        "http://mybox.local/status",
        "javascript:alert(1)",
    ):
        with pytest.raises(ToolError):
            validate_public_url(internal)


@pytest.mark.asyncio
async def test_c8_fuzz_gemini_sse_malformed_chunks() -> None:
    """C8.5: GeminiNativeProvider SSE stream handles malformed/partial chunks cleanly."""
    rng = random.Random(8080)
    sse_lines = [
        "data: {not json",
        "data: {}",
        'data: {"candidates": []}',
        'data: {"candidates": [{"content": {"parts": [null, "bad", {"functionCall": {"name": "web_search", "args": "{bad"}}]}}]}',
        'data: {"candidates": [{"content": {"parts": [{"text": "Recovered cleanly"}]}, "finishReason": "STOP"}], "usageMetadata": {"promptTokenCount": 5, "candidatesTokenCount": 3}}',
        "data: [DONE]",
    ]
    rng.shuffle(sse_lines[:-2])
    body = "\n".join(sse_lines) + "\n"

    def _handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})

    provider = GeminiNativeProvider(
        PROVIDER_BY_ID["gemini"],
        "test-key-placeholder",
        transport=httpx.MockTransport(_handler),
    )
    try:
        events = []
        async for ev in provider.stream("gemini-3-flash-preview", "sys", [{"role": "user", "content": "hi"}], []):
            events.append(ev)
        completions = [e for e in events if isinstance(e, Completion)]
        assert len(completions) == 1
        assert "Recovered cleanly" in completions[0].text
    finally:
        await provider.aclose()


def test_c8_fuzz_redaction_and_security_hygiene() -> None:
    """C8.1, C8.2, C8.4, C8.5: redaction removes keys; security_scan & licence_audit pass."""
    fake_tok = "AIza" + "B" * 35  # secret-scan-ok
    fake_sk = "sk-" + "Z" * 24  # secret-scan-ok
    sample = f"Authorization: Bearer tok123 token={fake_sk} key={fake_tok} password=hunter22"
    redacted = secrets.redact(sample)
    assert fake_sk not in redacted
    assert "hunter22" not in redacted

    licence_audit = _load_script("c8_licence_audit", "scripts/licence_audit.py")
    security_scan = _load_script("c8_security_scan", "scripts/security_scan.py")
    assert licence_audit.audit(check=True) == 0
    assert security_scan.scan_repo() == []

    checklist = Path("docs/SECURITY_CHECKLIST.md").read_text(encoding="utf-8")
    for marker in (
        "supervisor.py",
        "core/orb/child.py",
        "doctor.py --bundle",
        "vault.enc",
        "web_search",
        "timers.py",
        "email_draft",
        "calendar_create",
    ):
        assert marker in checklist, f"{marker} missing from docs/SECURITY_CHECKLIST.md"


def test_gemini_clean_schema_preserves_title_property_and_collapses_nullable() -> None:
    """`_clean_schema` must not strip parameter names like `title` inside `properties`."""
    from dracula.providers.gemini_native import _clean_schema
    from dracula.tools.registry import REGISTRY, default_allowlist

    cal = _clean_schema(REGISTRY["calendar_create"].schema()["parameters"])
    assert "title" in cal["properties"]
    assert "title" in cal["required"]

    email = _clean_schema(REGISTRY["email_list"].schema()["parameters"])
    assert email["properties"]["search"]["type"] == "string"
    assert email["properties"]["search"]["nullable"] is True
    assert "anyOf" not in email["properties"]["search"]

    for name in sorted(default_allowlist()):
        cleaned = _clean_schema(REGISTRY[name].schema()["parameters"])
        props = set((cleaned.get("properties") or {}).keys())
        req = set(cleaned.get("required") or [])
        assert req <= props, f"{name} missing required keys in properties: {req - props}"
