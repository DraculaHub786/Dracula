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

from .core.orb import border as orb_border
from .core.orb.border_win32 import create_border_controller
from .tools import OFFERED, REGISTRY, RESTRICTED, ToolError, effects_for

_BORDER = None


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

    def _emit(payload: dict[str, Any]) -> None:
        sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
        sys.stdout.flush()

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
            _emit({"id": req_id, "ok": True, "runtime": "python", "offered": len(OFFERED)})
        elif op == "list_tools":
            _emit({"id": req_id, "ok": True, "tools": _list_tools()})
        elif op == "call":
            _emit(await _handle_call(req))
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
