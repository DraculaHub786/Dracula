"""Persistent stdio JSON-lines worker allowing the Rust backend to call Python tools safely.

Launched by `dracula-tools::py_bridge` (`python -m dracula.rust_bridge`).
Stdout carries strictly one JSON object per line; all Python logging is routed to stderr.

Security invariants (AGENTS.md §3):
- Only tools in `dracula.tools.registry.OFFERED` (or `RESTRICTED` when explicitly listed in
  the request's `granted` array by Rust's ContractGate) can ever execute.
- Arguments are validated against each tool's Pydantic `args_model`.
- Argument-level `classify_call` refusals are honoured before running the handler.
- Every call is bounded by `tool.timeout_s`.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
import threading
from typing import Any

# Route all logs to stderr so stdout remains clean JSON-lines IPC.
logging.basicConfig(stream=sys.stderr, level=logging.WARNING, format="%(name)s: %(message)s")

from . import ack, speech
from .core.orb import border as orb_border
from .core.orb.border_win32 import create_border_controller
from .core.playbook_trainer import PlaybookStore
from .tools import OFFERED, REGISTRY, RESTRICTED, ToolError, effects_for

_BORDER = None
_PLAYBOOKS: PlaybookStore | None = None
_SPEECH_STATE: dict[str, Any] = {"active": False, "level": 0.0}
_SPEECH_LOCK = threading.Lock()


def _on_speech_level(active: bool, level: float) -> None:
    with _SPEECH_LOCK:
        _SPEECH_STATE["active"] = bool(active)
        _SPEECH_STATE["level"] = round(max(0.0, min(1.0, float(level))), 3)


speech.set_play_observer(_on_speech_level)


def _playbooks() -> PlaybookStore:
    global _PLAYBOOKS
    if _PLAYBOOKS is None:
        _PLAYBOOKS = PlaybookStore()
    return _PLAYBOOKS


def _border() -> Any:
    global _BORDER
    if _BORDER is None:
        _BORDER = create_border_controller()
    return _BORDER


def _json_safe(value: Any) -> Any:
    """Best-effort JSON-serialisable conversion without losing structured data."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_json_safe(v) for v in value]
    if hasattr(value, "model_dump"):
        return _json_safe(value.model_dump())
    return str(value)


def _list_tools() -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for name in sorted(OFFERED):
        tool = REGISTRY.get(name)
        if tool is None:
            continue
        schema = tool.schema()
        items.append({
            "name": tool.name,
            "description": tool.description,
            "tier": int(tool.tier),
            "effects": sorted(effects_for(tool.name)),
            "sensitive": bool(tool.sensitive),
            "taints": bool(tool.taints),
            "module": "python_bridge",
            "timeout_s": float(tool.timeout_s),
            "parameters": schema.get("parameters", {}),
        })
    return items


async def _handle_call(req: dict[str, Any]) -> dict[str, Any]:
    req_id = req.get("id", "")
    name = str(req.get("tool") or "").strip()
    raw_args = req.get("args")
    if raw_args is None:
        raw_args = {}
    if not isinstance(raw_args, dict):
        return {"id": req_id, "ok": False, "error": "args must be a JSON object"}

    granted = set(req.get("granted") or [])
    if name not in OFFERED and not (name in RESTRICTED and name in granted):
        return {
            "id": req_id,
            "ok": False,
            "error": f"Tool '{name}' is not on the allowlist (or missing contract grant).",
        }

    tool = REGISTRY.get(name)
    if tool is None:
        return {"id": req_id, "ok": False, "error": f"Tool '{name}' is not registered."}

    try:
        validated = tool.validate(raw_args)
    except Exception as exc:
        return {"id": req_id, "ok": False, "error": f"Invalid arguments for '{name}': {exc}"}

    try:
        tier, _reason = tool.classify_call(validated)
    except ToolError as exc:
        return {"id": req_id, "ok": False, "error": str(exc)}

    outline = orb_border.should_outline_tool(name)
    before: set[int] = set()
    if outline:
        try:
            before = _border().snapshot_windows()
        except Exception:
            outline = False

    timeout_s = max(1.0, min(float(tool.timeout_s or 30.0), 120.0))
    try:
        result = await asyncio.wait_for(tool.handler(validated), timeout=timeout_s)
    except TimeoutError:
        return {"id": req_id, "ok": False, "error": f"Tool '{name}' timed out after {timeout_s:.0f}s."}
    except ToolError as exc:
        return {"id": req_id, "ok": False, "error": str(exc)}
    except Exception as exc:
        return {"id": req_id, "ok": False, "error": f"{type(exc).__name__}: {exc}"}

    if outline:
        def _attach() -> None:
            try:
                _border().attach_after(name, before)
                _border().schedule_hide()
            except Exception:
                pass

        threading.Thread(target=_attach, name="dracula-bridge-border", daemon=True).start()

    return {
        "id": req_id,
        "ok": True,
        "result": _json_safe(result),
        "taints": bool(tool.taints),
        "tier": int(tier),
        "effects": sorted(effects_for(tool.name)),
    }


async def _serve_loop() -> int:
    # Ensure stdout uses UTF-8 on Windows so Devanagari/emoji arguments round-trip cleanly.
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    loop = asyncio.get_running_loop()

    def _emit(payload: dict[str, Any]) -> bool:
        try:
            sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
            sys.stdout.flush()
            return True
        except (BrokenPipeError, OSError):
            return False

    while True:
        raw_line = await loop.run_in_executor(None, sys.stdin.readline)
        if not raw_line:
            return 0
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError as exc:
            _emit({"id": "", "ok": False, "error": f"Invalid JSON request: {exc}"})
            continue

        req_id = req.get("id", "")
        op = req.get("op", "")
        if op == "ping":
            if not _emit({"id": req_id, "ok": True, "runtime": "python", "offered": len(OFFERED)}):
                return 0
        elif op == "list_tools":
            if not _emit({"id": req_id, "ok": True, "tools": _list_tools()}):
                return 0
        elif op == "call":
            if not _emit(await _handle_call(req)):
                return 0
        elif op == "speak":
            text = str(req.get("text") or "").strip()
            settings = req.get("settings") if isinstance(req.get("settings"), dict) else {}
            reply_language = str(req.get("reply_language") or "")
            voice_name = str((settings.get("voice") or {}).get("tts_voice") or "")
            if text:
                try:
                    speech.say(
                        text,
                        settings,
                        lambda t=text, v=voice_name: ack.speak(t, v),
                        reply_language=reply_language,
                    )
                except Exception as exc:
                    _emit({"id": req_id, "ok": False, "error": f"speak failed: {exc}"})
                    continue
            _emit({"id": req_id, "ok": True})
        elif op == "stop_speech":
            try:
                speech.stop()
            except Exception:
                pass
            _on_speech_level(False, 0.0)
            _emit({"id": req_id, "ok": True})
        elif op == "list_voices":
            try:
                voices = ack.list_voices()
                default = ack.default_voice()
                _emit({"id": req_id, "ok": True, "voices": voices, "default_voice": default})
            except Exception as exc:
                _emit({"id": req_id, "ok": False, "error": str(exc), "voices": [], "default_voice": ""})
        elif op == "speech_status":
            with _SPEECH_LOCK:
                snap = dict(_SPEECH_STATE)
            _emit({"id": req_id, "ok": True, "active": snap["active"], "level": snap["level"]})
        elif op == "playbook_hints":
            query = str(req.get("query") or "")
            try:
                hints = _playbooks().format_prompt_hints(query, limit=int(req.get("limit") or 3))
                _emit({"id": req_id, "ok": True, "hints": hints})
            except Exception as exc:
                _emit({"id": req_id, "ok": False, "error": str(exc)})
        elif op == "playbook_record":
            utterance = str(req.get("utterance") or "")
            tools = [str(t) for t in (req.get("tools") or []) if str(t).strip()]
            try:
                pb = _playbooks().record_verified_trace(utterance, tools, source="live")
                _emit({"id": req_id, "ok": True, "recorded": pb is not None, "id_pb": pb.id if pb else None})
            except Exception as exc:
                _emit({"id": req_id, "ok": False, "error": str(exc)})
        elif op == "border_clear":
            if _BORDER is not None:
                try:
                    _BORDER.clear()
                except Exception:
                    pass
            _emit({"id": req_id, "ok": True})
        elif op == "shutdown":
            if _BORDER is not None:
                try:
                    _BORDER.clear()
                except Exception:
                    pass
            _emit({"id": req_id, "ok": True})
            return 0
        else:
            _emit({"id": req_id, "ok": False, "error": f"Unknown bridge op: {op!r}"})


def main() -> int:
    return asyncio.run(_serve_loop())


if __name__ == "__main__":
    raise SystemExit(main())
