"""Native Google Gemini API adapter via `generativelanguage.googleapis.com/v1beta` (Phase C3.2)."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx2 as httpx

from ..config import ProviderSpec
from .base import Completion, Message, ProviderError, StreamEvent, TextDelta, ToolCall, ToolSchema

_NON_CHAT_HINTS = (
    "embed",
    "imagen",
    "image",
    "nano-banana",
    "veo",
    "aqa",
    "tts",
    "audio",
    "robotics",
    "deep-research",
    "lyria",
    "computer-use",
    "antigravity",
)
_REFUSAL_REASONS = frozenset({"SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII"})


def _parse_retry_after(headers: httpx.Headers | None) -> float | None:
    if not headers:
        return None
    raw = headers.get("retry-after")
    if not raw:
        return None
    try:
        return max(0.0, float(raw.strip()))
    except ValueError:
        return None


_STRIP_SCHEMA_KEYS = frozenset({"$schema", "additionalProperties", "title", "default"})


def _clean_schema(schema: Any) -> Any:
    """Normalise JSON Schema into Gemini `v1beta` Schema without dropping property names like `title`."""
    if isinstance(schema, list):
        return [_clean_schema(item) for item in schema]
    if not isinstance(schema, dict):
        return schema

    # Collapse Pydantic Optional[T] (`anyOf: [T, {"type": "null"}]`) to Gemini's `nullable: True`.
    raw_any_of = schema.get("anyOf")
    if isinstance(raw_any_of, list):
        non_null = [
            branch for branch in raw_any_of
            if not (isinstance(branch, dict) and branch.get("type") == "null" and len(branch) <= 2)
        ]
        if len(non_null) == 1 and isinstance(non_null[0], dict):
            merged = dict(non_null[0])
            for k, v in schema.items():
                if k != "anyOf" and k not in merged:
                    merged[k] = v
            merged["nullable"] = True
            return _clean_schema(merged)

    cleaned: dict[str, Any] = {}
    for k, v in schema.items():
        if k in _STRIP_SCHEMA_KEYS:
            continue
        if k == "properties" and isinstance(v, dict):
            cleaned["properties"] = {
                prop_name: _clean_schema(prop_schema)
                for prop_name, prop_schema in v.items()
            }
            continue
        cleaned[k] = _clean_schema(v)
    return cleaned


def _to_gemini_contents(messages: list[Message]) -> list[dict[str, Any]]:
    contents: list[dict[str, Any]] = []
    for m in messages:
        role = m["role"]
        if role == "user":
            contents.append({"role": "user", "parts": [{"text": str(m.get("content") or "")}]})
        elif role == "assistant":
            raw = (m.get("raw") or {}).get("gemini")
            if isinstance(raw, dict) and raw.get("parts"):
                contents.append({"role": "model", "parts": raw["parts"]})
                continue
            parts: list[dict[str, Any]] = []
            if m.get("content"):
                parts.append({"text": str(m["content"])})
            for c in m.get("tool_calls") or []:
                parts.append({"functionCall": {"name": c["name"], "args": dict(c.get("args") or {})}})
            if parts:
                contents.append({"role": "model", "parts": parts})
        elif role == "tool":
            raw_content = m.get("content", "")
            try:
                parsed = json.loads(raw_content) if isinstance(raw_content, str) else raw_content
            except ValueError:
                parsed = {"result": str(raw_content)}
            if not isinstance(parsed, dict):
                parsed = {"result": parsed}
            part = {
                "functionResponse": {
                    "name": str(m.get("name") or "tool"),
                    "response": {"error": parsed.get("error", parsed)} if m.get("is_error") else parsed,
                }
            }
            if contents and contents[-1]["role"] == "user" and all(
                "functionResponse" in p for p in contents[-1].get("parts", [])
            ):
                contents[-1]["parts"].append(part)
            else:
                contents.append({"role": "user", "parts": [part]})
    return contents


def _translate_http(status: int, body: str, headers: httpx.Headers | None = None) -> ProviderError:
    retry_after = _parse_retry_after(headers)
    if status in (401, 403):
        return ProviderError("Gemini rejected the API key.", retryable=True, kind="auth")
    if status == 404:
        return ProviderError("Gemini: model or endpoint not found.", retryable=True, kind="bad_request")
    if status == 429:
        return ProviderError("Gemini rate limit reached.", retryable=True, kind="rate_limit", retry_after_s=retry_after)
    if status >= 500:
        return ProviderError(f"Gemini server error ({status}).", retryable=True, kind="server")
    return ProviderError(f"Gemini rejected the request ({status}): {body[:240]}", retryable=False, kind="bad_request")


class GeminiNativeProvider:
    """Native Google Gemini REST streaming adapter."""

    def __init__(
        self,
        spec: ProviderSpec,
        api_key: str | None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.spec = spec
        base = (spec.base_url or "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
        base = base.removesuffix("/openai")
        self._base = base
        self._api_key = api_key or ""
        self._http = httpx.AsyncClient(
            base_url=self._base,
            headers={"x-goog-api-key": self._api_key} if self._api_key else {},
            timeout=httpx.Timeout(120.0, connect=8.0),
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def list_models(self) -> list[str]:
        try:
            resp = await self._http.get("/models", timeout=10.0)
        except httpx.TimeoutException as exc:
            raise ProviderError("Gemini timed out.", retryable=True, kind="timeout") from exc
        except httpx.HTTPError as exc:
            raise ProviderError("Gemini is not reachable.", retryable=True, kind="unreachable") from exc
        if resp.status_code >= 400:
            raise _translate_http(resp.status_code, resp.text, resp.headers)
        try:
            data = resp.json()
        except ValueError as exc:
            raise ProviderError("Gemini returned invalid model metadata.", retryable=True, kind="error") from exc
        ids: list[str] = []
        for entry in data.get("models") or []:
            if not isinstance(entry, dict):
                continue
            methods = entry.get("supportedGenerationMethods") or []
            if "generateContent" not in methods:
                continue
            name = str(entry.get("name") or "").removeprefix("models/")
            if name and not any(h in name.lower() for h in _NON_CHAT_HINTS):
                ids.append(name)
        return sorted(set(ids))

    async def stream(
        self, model: str, system: str, messages: list[Message], tools: list[ToolSchema]
    ) -> AsyncIterator[StreamEvent]:
        body: dict[str, Any] = {
            "contents": _to_gemini_contents(messages),
        }
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        if tools:
            body["tools"] = [
                {
                    "functionDeclarations": [
                        {
                            "name": t["name"],
                            "description": t["description"],
                            "parameters": _clean_schema(t["parameters"]),
                        }
                        for t in tools
                    ]
                }
            ]

        text_parts: list[str] = []
        tool_calls: list[ToolCall] = []
        raw_parts: list[dict[str, Any]] = []
        finish_reason = ""
        usage_in = 0
        usage_out = 0

        attempt_body = body
        try:
            for _attempt in range(2):
                async with self._http.stream(
                    "POST",
                    f"/models/{model}:streamGenerateContent",
                    params={"alt": "sse"},
                    json=attempt_body,
                ) as resp:
                    if resp.status_code >= 400:
                        raw_err = (await resp.aread()).decode("utf-8", errors="replace")
                        if (
                            _attempt == 0
                            and resp.status_code == 400
                            and "systemInstruction" in attempt_body
                            and "Developer instruction is not enabled" in raw_err
                        ):
                            merged = dict(attempt_body)
                            merged.pop("systemInstruction", None)
                            contents = list(merged.get("contents") or [])
                            if contents and contents[0].get("role") == "user":
                                first = dict(contents[0])
                                first["parts"] = [{"text": f"[System]\n{system}"}, *list(first.get("parts") or [])]
                                contents[0] = first
                            else:
                                contents.insert(0, {"role": "user", "parts": [{"text": f"[System]\n{system}"}]})
                            merged["contents"] = contents
                            attempt_body = merged
                            continue
                        raise _translate_http(resp.status_code, raw_err, resp.headers)

                    async for line in resp.aiter_lines():
                        stripped = line.strip()
                        if not stripped or not stripped.startswith("data:"):
                            continue
                        payload_raw = stripped[5:].strip()
                        if payload_raw == "[DONE]":
                            break
                        try:
                            chunk = json.loads(payload_raw)
                        except ValueError:
                            continue
                        usage = chunk.get("usageMetadata") or {}
                        if usage:
                            usage_in = int(usage.get("promptTokenCount") or usage_in)
                            usage_out = int(usage.get("candidatesTokenCount") or usage_out)
                        candidates = chunk.get("candidates") or []
                        if not candidates:
                            prompt_fb = chunk.get("promptFeedback") or {}
                            if prompt_fb.get("blockReason"):
                                finish_reason = str(prompt_fb["blockReason"])
                            continue
                        cand = candidates[0]
                        if cand.get("finishReason"):
                            finish_reason = str(cand["finishReason"])
                        content = cand.get("content") or {}
                        for part in content.get("parts") or []:
                            if not isinstance(part, dict):
                                continue
                            raw_parts.append(part)
                            if part.get("text"):
                                delta = str(part["text"])
                                text_parts.append(delta)
                                yield TextDelta(delta)
                            elif "functionCall" in part and isinstance(part["functionCall"], dict):
                                fc = part["functionCall"]
                                name = str(fc.get("name") or "")
                                raw_args = fc.get("args", {})
                                err = None
                                if isinstance(raw_args, str):
                                    try:
                                        parsed = json.loads(raw_args)
                                        args = parsed if isinstance(parsed, dict) else {}
                                        if not isinstance(parsed, dict):
                                            err = "arguments must be a JSON object"
                                    except json.JSONDecodeError as exc:
                                        args = {}
                                        err = f"arguments were not valid JSON ({exc.msg})"
                                elif isinstance(raw_args, dict):
                                    args = raw_args
                                else:
                                    args = {}
                                    err = "arguments must be a JSON object"
                                if name:
                                    tool_calls.append(ToolCall(f"gemini_{uuid.uuid4().hex[:10]}", name, args, err))
                    break
        except ProviderError:
            raise
        except httpx.TimeoutException as exc:
            raise ProviderError("Gemini timed out.", retryable=True, kind="timeout") from exc
        except httpx.HTTPError as exc:
            raise ProviderError("Gemini connection dropped.", retryable=True, kind="unreachable") from exc

        if finish_reason in _REFUSAL_REASONS:
            stop = "refusal"
            tool_calls = []
        elif finish_reason == "MAX_TOKENS":
            stop = "max_tokens"
            tool_calls = []
        elif tool_calls:
            stop = "tool_use"
        else:
            stop = "end"

        yield Completion("".join(text_parts), tool_calls, stop, {"parts": raw_parts}, usage_in, usage_out)
