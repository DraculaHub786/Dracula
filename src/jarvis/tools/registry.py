"""Tool registry: every tool has a pydantic args model, a base tier and an async handler."""

from __future__ import annotations

import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict

from ..errors import ToolError
from ..policy import Tier


class Args(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


Classifier = Callable[[Any], tuple[Tier, str]]


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    args_model: type[Args]
    tier: Tier
    handler: Callable[[Any], Awaitable[Any]]
    summary: Callable[[Any], str]
    taints: bool = False  # result is untrusted content (SEC-1)
    classify: Classifier | None = None  # argument-dependent tier/refusal
    sensitive: bool = False  # acts outside the machine or cannot be undone: always needs approval
    raw_schema: dict[str, Any] | None = None  # JSON Schema for tools defined elsewhere (MCP servers)

    def validate(self, raw: dict[str, Any]) -> Any:
        """Parse model-supplied arguments. Raises pydantic.ValidationError for native tools."""
        if self.raw_schema is not None:
            if not isinstance(raw, dict):
                raise ToolError("arguments must be a JSON object")
            return raw  # the owning server validates against its own schema
        return self.args_model.model_validate(raw)

    @staticmethod
    def dump(args: Any) -> dict[str, Any]:
        return args if isinstance(args, dict) else args.model_dump()

    def schema(self) -> dict[str, Any]:
        if self.raw_schema is not None:
            return {"name": self.name, "description": self.description, "parameters": self.raw_schema}
        params = self.args_model.model_json_schema()
        params.pop("title", None)
        for prop in params.get("properties", {}).values():
            prop.pop("title", None)
        return {"name": self.name, "description": self.description, "parameters": params}

    def classify_call(self, args: Any) -> tuple[Tier, str]:
        """May raise ToolError to refuse outright."""
        if self.classify:
            return self.classify(args)
        return self.tier, ""


REGISTRY: dict[str, Tool] = {}

# --- Allowlist (T0.5) --------------------------------------------------------------------------
# Every registered tool stays in REGISTRY so it remains inspectable and so the
# spec keeps a record of what exists, but only these are offered to the model and
# only these resolve for execution. Appendix A of the work order defines the set.
#
# "Restrict" tools are callable only when the caller passes an explicit contract
# grant; they are never offered by default. Anything absent from both sets is
# unreachable: the CDP Chrome tools live there, because Chrome 136 and later
# ignore remote-debugging switches on the default data directory and
# chrome_run_js executes arbitrary page script.

# Appendix A "Keep now".
OFFERED: frozenset[str] = frozenset({
    "system_status", "apps_search", "apps_open",
    "windows_list", "window_focus", "window_set_state", "window_close",
    "web_open",
    "clipboard_read", "clipboard_write",
    "power_lock",
    "volume_set", "media_control",
    "files_list", "files_search", "files_read", "files_open",
    "ui_snapshot", "ui_click", "ui_type", "ui_hotkey",
    # Appendix A "Keep as the separate-profile fallback only". Offered, but the
    # tool descriptions say this is Dracula's own profile, not the user's.
    "browser_open", "browser_snapshot", "browser_read", "browser_click",
    "browser_type", "browser_press", "browser_navigate", "browser_tabs",
})

# Appendix A "Restrict": reachable only under an explicit contract grant.
RESTRICTED: frozenset[str] = frozenset({"files_write", "shell_run", "process_kill"})

# Tools registered after import by something the user has already configured: an
# MCP server they added, or a test fixture standing in for a contract-granted
# tool. A name reaches this set only through register_dynamic(), so a statically
# registered module cannot quietly add itself to the allowlist.
DYNAMIC: set[str] = set()


def register_dynamic(name: str) -> None:
    """Allow a tool that was registered at runtime to be resolved by name.

    Called by the MCP client when a user-configured server offers tools, and by
    test fixtures that exercise policy against a throwaway tool. A statically
    registered tool never calls this, so it stays subject to the allowlist.
    """
    DYNAMIC.add(name)


def unregister_dynamic(name: str) -> None:
    """Forget a runtime grant, used when a server is removed or a fixture ends."""
    DYNAMIC.discard(name)


def default_allowlist() -> frozenset[str]:
    """The tools offered to the model with no contract in force."""
    return OFFERED


def resolve(name: str, granted: frozenset[str] | set[str] = frozenset()) -> Tool | None:
    """The tool a call may execute, or None.

    `granted` are the restricted tools an in-force Task Contract allows. This is
    the only sanctioned way to reach a tool by name at execution time: a name
    that is not in the allowlist resolves to None even though it is registered.
    """
    if name in OFFERED or name in DYNAMIC:
        return REGISTRY.get(name)
    if name in RESTRICTED and name in granted:
        return REGISTRY.get(name)
    return None


def tool(
    name: str, description: str, args: type[Args], tier: Tier, *, summary: Callable[[Any], str],
    taints: bool = False, classify: Classifier | None = None, sensitive: bool = False,
    platforms: tuple[str, ...] | None = None,
) -> Callable[[Callable[[Any], Awaitable[Any]]], Callable[[Any], Awaitable[Any]]]:
    """`platforms` limits a tool to those `sys.platform` values; elsewhere it is not offered to the model."""
    def register(fn: Callable[[Any], Awaitable[Any]]) -> Callable[[Any], Awaitable[Any]]:
        if platforms is not None and sys.platform not in platforms:
            return fn
        if name in REGISTRY:
            raise RuntimeError(f"duplicate tool: {name}")
        REGISTRY[name] = Tool(name, description, args, tier, fn, summary, taints, classify, sensitive)
        return fn
    return register


def schemas() -> list[dict[str, Any]]:
    """The tool schemas offered to the model: the allowlist plus runtime-granted tools."""
    return [t.schema() for t in sorted(REGISTRY.values(), key=lambda t: t.name)
            if t.name in OFFERED or t.name in DYNAMIC]
