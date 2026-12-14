"""Verification suites for R5–R9 release-gate behaviors."""

from __future__ import annotations

import socket
from typing import Any

import httpx2 as httpx
import pytest

from dracula import speech
from dracula.config import DEFAULT_SETTINGS, ROOT
from dracula.providers.base import Completion, TextDelta
from dracula.providers.router import Router


def _local_settings() -> dict[str, Any]:
    s = dict(DEFAULT_SETTINGS)
    s["privacy_mode"] = "local"
    s["voice"] = {**DEFAULT_SETTINGS["voice"], "stt_engine": "gemini", "tts_engine": "edge_tts"}
    return s


@pytest.mark.asyncio
async def test_r53_privacy_local_makes_zero_non_loopback_outbound_connections(monkeypatch: pytest.MonkeyPatch) -> None:
    """R5.3: privacy_mode='local' blocks all cloud LLM, STT, and TTS/EdgeTTS outbound sockets."""
    outbound_targets: list[str] = []
    real_create_conn = socket.create_connection

    def _guard_socket(address: tuple[str, int], *args: Any, **kwargs: Any):
        host = str(address[0])
        if host not in ("127.0.0.1", "localhost", "::1"):
            outbound_targets.append(f"socket://{host}:{address[1]}")
            raise AssertionError(f"forbidden non-loopback socket connection: {host}:{address[1]}")
        return real_create_conn(address, *args, **kwargs)

    def _guard_httpx(self: httpx.Client, request: httpx.Request, *args: Any, **kwargs: Any):
        host = request.url.host or ""
        if host not in ("127.0.0.1", "localhost", "::1"):
            outbound_targets.append(str(request.url))
            raise AssertionError(f"forbidden outbound HTTP request: {request.url}")
        raise httpx.ConnectError("mock offline local port", request=request)

    monkeypatch.setattr(socket, "create_connection", _guard_socket)
    monkeypatch.setattr(httpx.Client, "send", _guard_httpx)

    router = Router(_local_settings)
    await router.probe()
    assert router.candidates() == []

    # Cloud STT / TTS / EdgeTTS are all blocked cleanly under privacy_mode="local"
    with pytest.raises(RuntimeError, match="local"):
        speech.transcribe(b"\x00\x00" * 320, "gemini", _local_settings(), language="en")
    with pytest.raises(RuntimeError, match="local|failed"):
        speech.synthesize("Hello", "edge_tts", _local_settings())
    assert outbound_targets == []


@pytest.mark.asyncio
async def test_r54_daily_token_cap_stops_subsequent_calls_deterministically() -> None:
    """R5.4: Router stops subsequent calls with kind='budget' once daily_token_cap is reached."""
    settings = {**DEFAULT_SETTINGS, "privacy_mode": "cloud", "routing": {**DEFAULT_SETTINGS["routing"], "daily_token_cap": 100}}
    call_count = 0

    class _FakeProvider:
        async def stream(self, _model: str, _sys: str, _msgs: list, _tools: list):
            nonlocal call_count
            call_count += 1
            yield TextDelta("ok")
            yield Completion(text="ok", stop="end", input_tokens=60, output_tokens=50)

        async def list_models(self) -> list[str]:
            return ["fake-model"]

        async def aclose(self) -> None:
            pass

    router = Router(
        lambda: settings,
        factory=lambda _s, _k: _FakeProvider(),  # type: ignore[arg-type,return-value]
        key_lookup=lambda _pid: "fake-key",
        daily_token_cap=100,
    )
    from dracula.providers.router import ProviderStatus

    router._status["gemini"] = ProviderStatus(
        id="gemini",
        label="Gemini",
        local=False,
        needs_key=True,
        has_key=True,
        key_help="",
        state="ok",
        model="fake-model",
    )

    # Call 1 succeeds and consumes 110 >= 100 tokens
    events = [ev async for ev in router.stream("sys", [{"role": "user", "content": "hi"}], [])]
    assert any(isinstance(e, Completion) for e in events)
    snap = router.budget_snapshot()
    assert snap["total_tokens"] == 110 and snap["exceeded"] is True

    # Call 2 is refused deterministically BEFORE calling provider
    with pytest.raises(Exception, match="Daily token cap reached") as exc_info:
        _ = [ev async for ev in router.stream("sys", [{"role": "user", "content": "again"}], [])]
    assert getattr(exc_info.value, "kind", "") == "budget"
    assert call_count == 1


def test_r55_local_model_doc_states_latency_accuracy_and_limits() -> None:
    doc = (ROOT / "docs" / "LOCAL_MODEL.md").read_text(encoding="utf-8")
    assert "5.0 s" in doc
    assert "80%" in doc
    assert "7B" in doc
