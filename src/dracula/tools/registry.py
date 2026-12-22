"""Tool registry: every tool has a pydantic args model, a base tier and an async handler."""

from __future__ import annotations

import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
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
    effects: frozenset[str] = frozenset()  # what it does to the world; see T1.2
    timeout_s: float = 30.0  # hard per-tool default timeout (C2.9)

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
    # T3.2. Appendix A predates this task and does not list it; the work order adds it by name
    # ("`browser_launch_profile` tool"), so it is offered. It launches the user's real Chrome and
    # navigates, nothing more: no debugging port, no click, no type. See profile_tools.py.
    "browser_launch_profile",
    # T10.8 (§7.2 skill expansion in plan priority order: System, Screen, Productivity, Info, Developer).
    "brightness_get", "clip_capture",
    "timer_set", "timer_list",
    "note_add", "note_list",
    "weather_get",
    "git_status",
    # Phase C7 safe capability expansion (read-only search/fetch, unified timers/reminders, calendar, email).
    "web_search", "web_fetch",
    "youtube_play_query", "terminal_run",
    "timer_cancel", "reminder_set", "reminder_list", "reminder_cancel",
    "calendar_list", "calendar_create",
    "email_list", "email_read", "email_draft", "email_send",
    # Appendix A "Keep as the separate-profile fallback only". Offered, but the
    # tool descriptions say this is Dracula's own profile, not the user's.
    "browser_open", "browser_snapshot", "browser_read", "browser_click",
    "browser_type", "browser_press", "browser_navigate", "browser_tabs",
    # Upgrade: file management, screen reading, process/system control. Each has a declared effect set,
    # a tier, and (for the destructive ones) sensitive=True, so a person approves every risky call.
    "files_mkdir", "files_move", "files_delete", "file_extract", "file_convert",
    "screen_capture", "screen_ocr", "process_list",
    "brightness_set", "open_settings", "memory_remember", "memory_recall", "stopwatch",
    "power_action", "wifi_toggle", "bluetooth_toggle",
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


# --- Effects (T1.2) ----------------------------------------------------------------------------
# Every tool states what it does to the world, in the vocabulary the Task Contract is built
# from (`dracula.core.effects`). Declared here as one table rather than as a keyword on each
# of 64 modules: the mapping is a review artefact, and having it in one place is what lets a
# reviewer see the whole surface at once. `tool()` refuses to register an allowlisted tool that
# has no entry, so a new tool cannot be offered without its effects being decided.

_TOOL_EFFECTS: dict[str, frozenset[str]] = {}


def register_effects(name: str, effects: frozenset[str] | set[str]) -> None:
    """Declare what a tool does. May be called before or after the tool is registered.

    The after-case matters for MCP: a server's tool list is known at connect time, which is
    after import, so the `Tool` object already exists. `Tool` is frozen, so it is replaced
    rather than mutated; without this the gate would keep seeing the empty set captured at
    registration and refuse the tool forever.
    """
    declared = frozenset(effects)
    _TOOL_EFFECTS[name] = declared
    existing = REGISTRY.get(name)
    if existing is not None and existing.effects != declared:
        REGISTRY[name] = replace(existing, effects=declared)


def effects_for(name: str) -> frozenset[str]:
    return _TOOL_EFFECTS.get(name, frozenset())


def tools_missing_effects() -> list[str]:
    """Allowlisted tools with no declared effects. Empty is the only acceptable answer."""
    return sorted(n for n in OFFERED if n not in _TOOL_EFFECTS)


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
        REGISTRY[name] = Tool(name, description, args, tier, fn, summary, taints, classify, sensitive,
                              effects=_TOOL_EFFECTS.get(name, frozenset()))
        return fn
    return register


META_DECLARATION_KEYS: frozenset[str] = frozenset({"tier", "brief", "engine", "specialist"})


def strip_declaration_meta(decls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Strip internal booking keys from tool schemas before sending to Gemini/OpenAI (ULTRON pattern)."""
    cleaned: list[dict[str, Any]] = []
    for decl in decls:
        if any(k in decl for k in META_DECLARATION_KEYS):
            cleaned.append({k: v for k, v in decl.items() if k not in META_DECLARATION_KEYS})
        else:
            cleaned.append(decl)
    return cleaned


def schemas(extra: frozenset[str] | set[str] = frozenset()) -> list[dict[str, Any]]:
    """The tool schemas offered to the model: the allowlist, runtime-granted tools, and any
    restricted tool named in `extra` (those are approval-gated per call by the orchestrator)."""
    return strip_declaration_meta([
        t.schema() for t in sorted(REGISTRY.values(), key=lambda t: t.name)
        if t.name in OFFERED or t.name in DYNAMIC or (t.name in RESTRICTED and t.name in extra)
    ])


# --- The effects table (T1.2) -----------------------------------------------------------------
# It lives HERE, not in a separate module, so there is no import ordering to get wrong: every
# tool module imports this one, so the table is populated before any @tool decorator runs.
# An earlier version put it in `tools/effects_table.py` and relied on importing that first;
# a `ruff --fix` import-sort silently moved it below the tool block and 26 tests failed.
#
# One table, deliberately. Appendix A says tools are added "one at a time" after review, and
# this is the artefact that review produces. `tools_missing_effects()` turns "was this tool
# reviewed" into a test rather than a promise.

_R = frozenset({"read"})                                    # looks, changes nothing
_N = frozenset({"read", "navigate"})                        # opens or moves; reversible
_T = frozenset({"read", "navigate", "type"})                # puts text in a visible field
_C = frozenset({"read", "navigate", "click"})               # activates a control
_S = frozenset({"read", "system_change"})                   # changes a machine setting
_UI = frozenset({"read", "click", "type"})                  # drives an app's own controls

_EFFECTS: dict[str, frozenset[str]] = {
    # Appendix A "Keep now": observe
    "system_status": _R,
    "windows_list": _R,
    "files_list": _R,
    "files_search": _R,
    "files_read": _R,          # taints: file contents may be hostile
    "clipboard_read": _R,      # taints: clipboard text may be hostile
    "ui_snapshot": _R,         # taints: the screen may show hostile text
    # Appendix A "Keep now": open, focus, close
    "apps_search": _R,         # searches the installed-app list; launches nothing
    "apps_open": _N,
    "window_focus": _N,
    "window_set_state": _S,
    "window_close": _S,
    "web_open": _N,
    "files_open": _N,
    # Appendix A "Keep now": machine state
    "power_lock": _S,
    "volume_set": _S,
    "media_control": _S,
    # Appendix A "Keep now": an app's own controls
    "clipboard_write": _S,
    # `click` only: a click does not type. The old `_UI` (click+type) made "click the save button"
    # fail the contract, because the sentence never said "type".
    "ui_click": frozenset({"read", "click"}),
    # `type`, not `_UI`: typing into a field may focus it internally, but the user's
    # sentence says type and nothing else. Declaring `click` here refused
    # "open notepad and type hello", which is precisely what the tool is for.
    "ui_type": _T,
    # "press ctrl+s" grants `click` (press). Dangerous combos (alt+f4, ctrl+w, delete) are raised to a
    # higher tier by _classify_hotkey, so they still ask; they no longer dead-end at the contract.
    "ui_hotkey": frozenset({"read", "click"}),
    # T3.2: starts the user's own Chrome on a profile and hands it a URL. `navigate` and nothing
    # else - it cannot click, type, or script the page, which is what the no-debugging-port rule
    # and T3.4's "exactly one launch call, click or type is refused" both depend on.
    "browser_launch_profile": _N,
    # T10.8 (§7.2 skill expansion): audited effects matching each tool's Tier and sensitive=False.
    "brightness_get": _R,
    "clip_capture": _S,
    "timer_set": _S,
    "timer_list": _R,
    "note_add": _S,
    "note_list": _R,
    "weather_get": _R,
    "git_status": _R,
    # Phase C7 capability expansion: reviewed effects matching Tier, sensitive flag, and Contract rules.
    "web_search": _R,
    "youtube_play_query": frozenset({"read", "navigate"}),
    "terminal_run": frozenset({"read", "navigate"}),
    "web_fetch": _R,
    "timer_cancel": _S,
    "reminder_set": _S,
    "reminder_list": _R,
    "reminder_cancel": _S,
    "calendar_list": _R,
    "calendar_create": _S,
    "email_list": _R,
    "email_read": _R,
    "email_draft": _S,
    "email_send": frozenset({"read", "send_external"}),
    # Appendix A browser fallback: Dracula's own profile, never the user's
    "browser_open": _N,
    "browser_navigate": _N,
    "browser_snapshot": _R,
    "browser_read": _R,        # taints: page text may be hostile
    "browser_tabs": _R,
    "browser_click": _C,
    "browser_type": _T,
    "browser_press": _C,
    # Appendix A "Restrict": under a contract grant only
    "files_write": frozenset({"read", "delete"}),      # can replace content irrecoverably (T3 on overwrite)
    # Arbitrary code: it can delete, install, change the system and send data outward.
    # Declaring only `system_change` left it looking auto-runnable while `sensitive=True`
    # still called it sensitive - the disagreement the effects test exists to catch.
    "shell_run": frozenset({"read", "system_change", "delete", "install", "send_external"}),
    "process_kill": frozenset({"read", "delete"}),
    # --- Upgrade: reviewed tools that existed but were unreachable (see DRACULA_REPORT.md) ---
    "files_mkdir": _S,                                   # T1, reversible
    "files_move": _S,                                    # T2, never overwrites; classify raises risky moves
    "files_delete": frozenset({"read", "delete"}),       # T3, sensitive, goes to Trash; always asks
    "file_extract": _R,                                  # reads PDF/DOCX/XLSX/...; taints
    "file_convert": _S,                                  # writes a converted copy
    "screen_capture": _R,
    "screen_ocr": _R,                                    # taints: the screen may show hostile text
    "process_list": _R,
    "brightness_set": _S,
    "open_settings": _N,
    "memory_remember": _S,
    "memory_recall": _R,
    "stopwatch": _S,
    "power_action": frozenset({"read", "disrupt"}),      # T3 + sensitive: always asks (30 s cancel window)
    "wifi_toggle": frozenset({"read", "disrupt"}),       # T2 + sensitive: always asks
    "bluetooth_toggle": frozenset({"read", "disrupt"}),  # T2 + sensitive: always asks
}

for _effect_name, _effect_set in _EFFECTS.items():
    register_effects(_effect_name, _effect_set)


def audited_tools() -> frozenset[str]:
    """Every tool whose effects have been decided. Should equal OFFERED | RESTRICTED."""
    return frozenset(_EFFECTS)
