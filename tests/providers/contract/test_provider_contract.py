"""Parametrised provider contract suite (Phase C3.3).

Every built-in Provider adapter (`OpenAICompatProvider`, `AnthropicProvider`,
`GeminiNativeProvider`) must satisfy the same 12 contract cases using recorded HTTP fixtures
via `httpx2.MockTransport`.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx2 as httpx
import pytest

from dracula.config import PROVIDER_BY_ID
from dracula.providers.anthropic_native import AnthropicProvider
from dracula.providers.base import Completion, ProviderError, TextDelta
from dracula.providers.gemini_native import GeminiNativeProvider
from dracula.providers.openai_compat import OpenAICompatProvider

TOOLS = [
    {
        "name": "open_app",
        "description": "Open an application by name.",
        "parameters": {
            "type": "object",
            "properties": {"app": {"type": "string"}},
            "required": ["app"],
        },
    },
    {
        "name": "set_volume",
        "description": "Set system volume.",
        "parameters": {
            "type": "object",
            "properties": {"percent": {"type": "integer"}},
            "required": ["percent"],
        },
    },
]


def _sse(events: list[tuple[str | None, Any]]) -> bytes:
    lines: list[str] = []
    for ev_name, payload in events:
        if ev_name:
            lines.append(f"event: {ev_name}")
        data = payload if isinstance(payload, str) else json.dumps(payload)
        lines.append(f"data: {data}")
        lines.append("")
    return "\n".join(lines).encode("utf-8")


def _build_provider(kind: str, handler: Callable[[httpx.Request], httpx.Response]):
    transport = httpx.MockTransport(handler)
    if kind == "openai":
        return OpenAICompatProvider(
            PROVIDER_BY_ID["openai"],
            "sk-test-openai-123456",
            http_client=httpx.AsyncClient(transport=transport),
        )
    if kind == "anthropic":
        return AnthropicProvider(
            PROVIDER_BY_ID["anthropic"],
            "sk-ant-test-123456",
            http_client=httpx.AsyncClient(transport=transport),
        )
    if kind == "gemini_native":
        return GeminiNativeProvider(
            PROVIDER_BY_ID["gemini"],
            "AIzaSyTestKey1234567890",
            transport=transport,
        )
    raise AssertionError(f"Unknown provider kind: {kind}")


def _ok_sse_response(kind: str, case: str) -> httpx.Response:
    if kind == "openai":
        if case == "plain_text":
            body = _sse([
                (None, {"choices": [{"delta": {"content": "Hello"}, "finish_reason": None}]}),
                (None, {"choices": [{"delta": {}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 5, "completion_tokens": 2}}),
                (None, "[DONE]"),
            ])
        elif case == "streamed_text":
            body = _sse([
                (None, {"choices": [{"delta": {"content": "One "}, "finish_reason": None}]}),
                (None, {"choices": [{"delta": {"content": "Two"}, "finish_reason": None}]}),
                (None, {"choices": [{"delta": {}, "finish_reason": "stop"}]}),
                (None, "[DONE]"),
            ])
        elif case == "one_tool_call":
            body = _sse([
                (None, {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call_1", "type": "function", "function": {"name": "open_app", "arguments": '{"app":"chrome"}'}}]}, "finish_reason": "tool_calls"}]}),
                (None, "[DONE]"),
            ])
        elif case == "two_parallel_tool_calls":
            body = _sse([
                (None, {"choices": [{"delta": {"tool_calls": [
                    {"index": 0, "id": "c1", "type": "function", "function": {"name": "open_app", "arguments": '{"app":"chrome"}'}},
                    {"index": 1, "id": "c2", "type": "function", "function": {"name": "set_volume", "arguments": '{"percent":40}'}},
                ]}, "finish_reason": "tool_calls"}]}),
                (None, "[DONE]"),
            ])
        elif case == "tool_error_round_trip":
            body = _sse([
                (None, {"choices": [{"delta": {"content": "Handled tool error."}, "finish_reason": "stop"}]}),
                (None, "[DONE]"),
            ])
        elif case == "refusal":
            body = _sse([
                (None, {"choices": [{"delta": {"content": ""}, "finish_reason": "content_filter"}]}),
                (None, "[DONE]"),
            ])
        elif case == "truncated_stream":
            body = b'data: {"choices":[{"delta":{"content":"Partial'
        elif case == "invalid_json_args":
            body = _sse([
                (None, {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "c_bad", "type": "function", "function": {"name": "open_app", "arguments": "{not valid json"}}]}, "finish_reason": "tool_calls"}]}),
                (None, "[DONE]"),
            ])
        else:
            raise AssertionError(case)
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body)

    if kind == "anthropic":
        def msg_start():
            return ("message_start", {
                "type": "message_start",
                "message": {
                    "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-sonnet-4-5",
                    "content": [], "stop_reason": None, "stop_sequence": None,
                    "usage": {"input_tokens": 10, "output_tokens": 0},
                },
            })

        if case == "plain_text":
            body = _sse([
                msg_start(),
                ("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}),
                ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Hello"}}),
                ("content_block_stop", {"type": "content_block_stop", "index": 0}),
                ("message_delta", {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 3}}),
                ("message_stop", {"type": "message_stop"}),
            ])
        elif case == "streamed_text":
            body = _sse([
                msg_start(),
                ("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}),
                ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "One "}}),
                ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Two"}}),
                ("content_block_stop", {"type": "content_block_stop", "index": 0}),
                ("message_delta", {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 4}}),
                ("message_stop", {"type": "message_stop"}),
            ])
        elif case == "one_tool_call":
            body = _sse([
                msg_start(),
                ("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "tool_use", "id": "tu_1", "name": "open_app", "input": {}}}),
                ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "input_json_delta", "partial_json": '{"app":"chrome"}'}}),
                ("content_block_stop", {"type": "content_block_stop", "index": 0}),
                ("message_delta", {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 8}}),
                ("message_stop", {"type": "message_stop"}),
            ])
        elif case == "two_parallel_tool_calls":
            body = _sse([
                msg_start(),
                ("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "tool_use", "id": "tu_1", "name": "open_app", "input": {}}}),
                ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "input_json_delta", "partial_json": '{"app":"chrome"}'}}),
                ("content_block_stop", {"type": "content_block_stop", "index": 0}),
                ("content_block_start", {"type": "content_block_start", "index": 1, "content_block": {"type": "tool_use", "id": "tu_2", "name": "set_volume", "input": {}}}),
                ("content_block_delta", {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": '{"percent":40}'}}),
                ("content_block_stop", {"type": "content_block_stop", "index": 1}),
                ("message_delta", {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 12}}),
                ("message_stop", {"type": "message_stop"}),
            ])
        elif case == "tool_error_round_trip":
            body = _sse([
                msg_start(),
                ("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}),
                ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Handled tool error."}}),
                ("content_block_stop", {"type": "content_block_stop", "index": 0}),
                ("message_delta", {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 3}}),
                ("message_stop", {"type": "message_stop"}),
            ])
        elif case == "refusal":
            body = _sse([
                msg_start(),
                ("message_delta", {"type": "message_delta", "delta": {"stop_reason": "refusal"}, "usage": {"output_tokens": 0}}),
                ("message_stop", {"type": "message_stop"}),
            ])
        elif case == "truncated_stream":
            body = b'event: message_start\ndata: {"type":"message_start"\n'
        elif case == "invalid_json_args":
            # Anthropic SDK itself raises ValueError / JSONDecodeError when input_json_delta is invalid JSON;
            # simulate truncated/invalid JSON delta inside SSE stream so adapter translates cleanly or errors.
            body = _sse([
                msg_start(),
                ("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "tool_use", "id": "tu_bad", "name": "open_app", "input": {}}}),
                ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "input_json_delta", "partial_json": "{not valid json"}}),
                ("content_block_stop", {"type": "content_block_stop", "index": 0}),
                ("message_delta", {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 2}}),
                ("message_stop", {"type": "message_stop"}),
            ])
        else:
            raise AssertionError(case)
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body)

    if kind == "gemini_native":
        if case == "plain_text":
            body = _sse([
                (None, {
                    "candidates": [{"content": {"parts": [{"text": "Hello"}]}, "finishReason": "STOP"}],
                    "usageMetadata": {"promptTokenCount": 6, "candidatesTokenCount": 2},
                }),
            ])
        elif case == "streamed_text":
            body = _sse([
                (None, {"candidates": [{"content": {"parts": [{"text": "One "}]}}]}),
                (None, {
                    "candidates": [{"content": {"parts": [{"text": "Two"}]}, "finishReason": "STOP"}],
                    "usageMetadata": {"promptTokenCount": 7, "candidatesTokenCount": 3},
                }),
            ])
        elif case == "one_tool_call":
            body = _sse([
                (None, {"candidates": [{"content": {"parts": [{"functionCall": {"name": "open_app", "args": {"app": "chrome"}}}]}, "finishReason": "STOP"}]}),
            ])
        elif case == "two_parallel_tool_calls":
            body = _sse([
                (None, {"candidates": [{"content": {"parts": [
                    {"functionCall": {"name": "open_app", "args": {"app": "chrome"}}},
                    {"functionCall": {"name": "set_volume", "args": {"percent": 40}}},
                ]}, "finishReason": "STOP"}]}),
            ])
        elif case == "tool_error_round_trip":
            body = _sse([
                (None, {"candidates": [{"content": {"parts": [{"text": "Handled tool error."}]}, "finishReason": "STOP"}]}),
            ])
        elif case == "refusal":
            body = _sse([
                (None, {"promptFeedback": {"blockReason": "SAFETY"}}),
            ])
        elif case == "truncated_stream":
            body = b'data: {"candidates":[{"content":{"parts":[{"text":"Partial'
        elif case == "invalid_json_args":
            body = _sse([
                (None, {"candidates": [{"content": {"parts": [{"functionCall": {"name": "open_app", "args": "{not valid json"}}]}, "finishReason": "STOP"}]}),
            ])
        else:
            raise AssertionError(case)
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body)

    raise AssertionError(kind)


@pytest.mark.parametrize("kind", ["openai", "anthropic", "gemini_native"])
@pytest.mark.asyncio
async def test_provider_contract_core_cases(kind: str) -> None:
    seen_payloads: list[dict[str, Any]] = []

    def make_handler(case: str):
        def handler(request: httpx.Request) -> httpx.Response:
            if request.content:
                try:
                    seen_payloads.append(json.loads(request.content.decode("utf-8")))
                except ValueError:
                    pass
            return _ok_sse_response(kind, case)
        return handler

    # 1. Plain text
    p = _build_provider(kind, make_handler("plain_text"))
    try:
        events = [e async for e in p.stream("test-model", "sys", [{"role": "user", "content": "hi"}], [])]
        assert isinstance(events[-1], Completion)
        assert events[-1].text == "Hello"
        assert events[-1].stop == "end"
    finally:
        await p.aclose()

    # 2. Streamed text (deltas + final)
    p = _build_provider(kind, make_handler("streamed_text"))
    try:
        events = [e async for e in p.stream("test-model", "sys", [{"role": "user", "content": "hi"}], [])]
        deltas = [e.text for e in events if isinstance(e, TextDelta)]
        assert "".join(deltas) == "One Two"
        assert isinstance(events[-1], Completion) and events[-1].text == "One Two"
    finally:
        await p.aclose()

    # 3. One tool call
    p = _build_provider(kind, make_handler("one_tool_call"))
    try:
        events = [e async for e in p.stream("test-model", "sys", [{"role": "user", "content": "open chrome"}], TOOLS)]
        comp = events[-1]
        assert isinstance(comp, Completion) and comp.stop == "tool_use"
        assert len(comp.tool_calls) == 1
        assert comp.tool_calls[0].name == "open_app" and comp.tool_calls[0].args == {"app": "chrome"}
    finally:
        await p.aclose()

    # 4. Two parallel tool calls
    p = _build_provider(kind, make_handler("two_parallel_tool_calls"))
    try:
        events = [e async for e in p.stream("test-model", "sys", [{"role": "user", "content": "do both"}], TOOLS)]
        comp = events[-1]
        assert isinstance(comp, Completion) and len(comp.tool_calls) == 2
        assert [c.name for c in comp.tool_calls] == ["open_app", "set_volume"]
    finally:
        await p.aclose()

    # 5. Tool error round-trip
    seen_payloads.clear()
    p = _build_provider(kind, make_handler("tool_error_round_trip"))
    try:
        history = [
            {"role": "user", "content": "open app"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "name": "open_app", "args": {"app": "chrome"}}]},
            {"role": "tool", "tool_call_id": "c1", "name": "open_app", "is_error": True, "content": '{"error": "denied"}'},
        ]
        events = [e async for e in p.stream("test-model", "sys", history, TOOLS)]
        assert isinstance(events[-1], Completion) and events[-1].text == "Handled tool error."
        assert seen_payloads, "expected serialized wire payload"
    finally:
        await p.aclose()

    # 6. Refusal
    p = _build_provider(kind, make_handler("refusal"))
    try:
        events = [e async for e in p.stream("test-model", "sys", [{"role": "user", "content": "bad"}], [])]
        assert isinstance(events[-1], Completion) and events[-1].stop == "refusal"
    finally:
        await p.aclose()


@pytest.mark.parametrize("kind", ["openai", "anthropic", "gemini_native"])
@pytest.mark.asyncio
async def test_provider_contract_error_and_edge_cases(kind: str) -> None:
    # 7. Truncated stream (never raises raw JSONDecodeError / KeyError)
    p = _build_provider(kind, lambda _r: _ok_sse_response(kind, "truncated_stream"))
    try:
        try:
            events = [e async for e in p.stream("test-model", "sys", [{"role": "user", "content": "hi"}], [])]
            assert isinstance(events[-1], Completion)
        except ProviderError as exc:
            assert exc.retryable
    finally:
        await p.aclose()

    # 8. HTTP 429 with Retry-After
    p = _build_provider(
        kind,
        lambda _r: httpx.Response(
            429,
            headers={"retry-after": "3", "content-type": "application/json"},
            json={"error": {"message": "rate limited", "type": "rate_limit_error"}},
        ),
    )
    try:
        with pytest.raises(ProviderError) as exc_info:
            async for _ in p.stream("test-model", "sys", [{"role": "user", "content": "hi"}], []):
                pass
        assert exc_info.value.kind == "rate_limit" and exc_info.value.retryable
        assert exc_info.value.retry_after_s == pytest.approx(3.0)
    finally:
        await p.aclose()

    # 9. HTTP 5xx
    p = _build_provider(
        kind,
        lambda _r: httpx.Response(503, json={"error": {"message": "overloaded", "type": "api_error"}}),
    )
    try:
        with pytest.raises(ProviderError) as exc_info:
            async for _ in p.stream("test-model", "sys", [{"role": "user", "content": "hi"}], []):
                pass
        assert exc_info.value.kind == "server" and exc_info.value.retryable
    finally:
        await p.aclose()

    # 10. Timeout
    def timeout_handler(_r: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    p = _build_provider(kind, timeout_handler)
    try:
        with pytest.raises(ProviderError) as exc_info:
            async for _ in p.stream("test-model", "sys", [{"role": "user", "content": "hi"}], []):
                pass
        assert exc_info.value.kind == "timeout" and exc_info.value.retryable
    finally:
        await p.aclose()

    # 11. Invalid JSON arguments (either parse_error set on ToolCall or clean ProviderError — never crash)
    p = _build_provider(kind, lambda _r: _ok_sse_response(kind, "invalid_json_args"))
    try:
        try:
            events = [e async for e in p.stream("test-model", "sys", [{"role": "user", "content": "open"}], TOOLS)]
            comp = events[-1]
            assert isinstance(comp, Completion) and comp.tool_calls
            assert comp.tool_calls[0].parse_error
        except ProviderError:
            pass
    finally:
        await p.aclose()

    # 12. Oversize context (400 bad_request, non-retryable)
    p = _build_provider(
        kind,
        lambda _r: httpx.Response(
            400,
            json={"error": {"message": "context length exceeded", "type": "invalid_request_error"}},
        ),
    )
    try:
        with pytest.raises(ProviderError) as exc_info:
            async for _ in p.stream("test-model", "sys", [{"role": "user", "content": "x" * 100}], []):
                pass
        assert exc_info.value.kind == "bad_request" and not exc_info.value.retryable
    finally:
        await p.aclose()
