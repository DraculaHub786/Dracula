# path: tests/dracula/test_upgrade_assistant.py
"""Upgrade: contract misses become questions, everyday commands pass, dead tools are reachable."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dracula import tools
from dracula.core.gate import ContractGate
from dracula.orchestrator import Orchestrator, Run
from dracula.providers.anthropic_native import _system_blocks
from dracula.providers.base import ToolCall
from dracula.providers.router import Router
from dracula.store import Store


def _verdict(utterance: str, tool: str):
    gate = ContractGate()
    gate.open_for(utterance)
    return gate.check(tool, tools.effects_for(tool))


@pytest.mark.parametrize("utterance,tool", [
    ("click the save button", "ui_click"),
    ("press ctrl+s", "ui_hotkey"),
    ("scroll down", "ui_hotkey"),
    ("remind me at 6 to call mom", "reminder_set"),
    ("run ipconfig", "terminal_run"),
    ("make a folder called work", "files_mkdir"),
    ("rename report.docx to final.docx", "files_move"),
    ("make it brighter", "brightness_set"),
    ("what is using my cpu", "process_list"),
])
def test_everyday_commands_pass_the_contract(utterance: str, tool: str) -> None:
    assert _verdict(utterance, tool).allowed, (utterance, tool)


@pytest.mark.parametrize("utterance,tool", [
    ("send the report to bob", "email_send"),
    ("delete old.txt", "files_delete"),
    ("save notes to notes.txt", "files_write"),
    ("kill chrome", "process_kill"),
    ("turn off wifi", "wifi_toggle"),
    ("shut down the pc", "power_action"),
])
def test_sensitive_actions_are_askable_never_auto_allowed(utterance: str, tool: str) -> None:
    v = _verdict(utterance, tool)
    assert not v.allowed and v.askable and v.always_confirm


def test_hard_refusals_remain_for_undeclared_effects_and_no_contract() -> None:
    gate = ContractGate()
    gate.open_for("do something")
    assert not gate.check("some_unknown_tool", frozenset()).askable
    assert not ContractGate().check("ui_click", tools.effects_for("ui_click")).askable


@pytest.mark.parametrize("autonomy,tainted,expected", [
    ("trusted", False, "allow"),
    ("trusted", True, "ask"),
    ("guarded", False, "ask"),
    ("guarded", True, "ask"),
])
def test_contract_miss_action_matrix(autonomy: str, tainted: bool, expected: str) -> None:
    run = Run(conversation_id="1", id="r")
    run.autonomy, run.tainted = autonomy, tainted
    miss = _verdict("open notepad", "ui_type")  # needs `type`, which "open notepad" does not grant
    assert not miss.allowed and miss.askable
    assert Orchestrator._contract_miss_action(run, miss) == expected


def test_always_confirm_is_asked_even_in_trusted_mode_on_a_clean_run() -> None:
    run = Run(conversation_id="1", id="r")
    run.autonomy, run.tainted = "trusted", False
    assert Orchestrator._contract_miss_action(run, _verdict("clean up", "files_delete")) == "ask"


def test_mcp_tools_get_effects_so_the_gate_stops_refusing_them() -> None:
    from dracula.tools.registry import register_effects

    register_effects("demo_mcp_tool", {"read"})
    assert tools.effects_for("demo_mcp_tool") == frozenset({"read"})


def test_restricted_tools_offered_only_through_extra_and_shell_is_opt_in(tmp_path: Path) -> None:
    store = Store(tmp_path / "u.db")
    orch = Orchestrator(store, Router(store.get_settings), lambda _m: None)  # type: ignore[arg-type]
    run = Run(conversation_id=store.new_conversation(), id="r")
    run.gate.open_for("hello")
    granted = orch._granted_tools(run)
    assert {"files_write", "process_kill"} <= granted and "shell_run" not in granted
    run.shell_enabled = True
    assert "shell_run" in orch._granted_tools(run)


def test_parallel_safe_only_for_plain_reads() -> None:
    for name in ("process_list", "weather_get", "web_search", "calendar_list"):
        assert Orchestrator._parallel_safe(ToolCall(id="1", name=name, args={})), name
    for name in ("ui_click", "ui_snapshot", "browser_read", "screen_capture", "files_delete", "email_send",
                 "no_such_tool"):
        assert not Orchestrator._parallel_safe(ToolCall(id="1", name=name, args={}))


def test_untrusted_content_tools_taint_the_run() -> None:
    for name in ("file_extract", "screen_ocr"):
        assert tools.REGISTRY[name].taints, name


def test_anthropic_system_prompt_is_split_so_the_clock_stays_out_of_the_cache() -> None:
    blocks = _system_blocks("STATIC RULES\n\nContext: 10:42, Windows")
    assert blocks[0]["text"] == "STATIC RULES" and blocks[0]["cache_control"] == {"type": "ephemeral"}
    assert "10:42" in blocks[1]["text"] and "cache_control" not in blocks[1]


@pytest.mark.asyncio
async def test_an_out_of_contract_call_reaches_the_approval_card(tmp_path: Path) -> None:
    store = Store(tmp_path / "ask.db")
    async def noop(_m: dict) -> None:
        return None

    orch = Orchestrator(store, Router(store.get_settings), noop)
    run = Run(conversation_id=store.new_conversation(), id="r-ask")
    run.gate.open_for("tidy my desktop")
    seen: list[str] = []

    async def deny(run_, call_, tool_name_, tier_, summary_, reason_, *a, **k):
        seen.append(str(reason_ if reason_ else summary_))
        return "deny", False

    orch._ask = deny  # type: ignore[method-assign]
    out = await orch._execute(run, ToolCall(id="c", name="files_delete", args={"path": str(tmp_path / "x")}))
    assert seen, "the person was never asked"
    assert out["is_error"] is True and "error" in json.loads(out["content"])


@pytest.mark.asyncio
async def test_adjacent_reads_overlap_but_a_read_never_overtakes_an_earlier_write(tmp_path: Path) -> None:
    import asyncio

    from dracula.providers.base import Completion
    from dracula.providers.router import Route

    store = Store(tmp_path / "par.db")
    log: list[tuple[str, str]] = []

    class _R(Router):
        def __init__(self) -> None:
            super().__init__(store.get_settings)
            self.turn = 0

        async def stream(self, *_a, **_k):
            self.turn += 1
            yield Route("fake", "m")
            if self.turn == 1:
                yield Completion(text="", stop="tool_use", tool_calls=[
                    ToolCall("a", "process_list", {}), ToolCall("b", "system_status", {}),
                    ToolCall("c", "timer_set", {"duration": "60s", "label": "Tea"}),
                    ToolCall("d", "timer_list", {}),
                ])
            else:
                yield Completion(text="done", tool_calls=[], stop="end")

    async def broadcast(m: dict) -> None:
        if m.get("type") in ("tool.start", "tool.end"):
            log.append((m["type"], m["call_id"]))

    orch = Orchestrator(store, _R(), broadcast)
    await orch.submit("list processes, check status, set a timer and list timers")
    for _ in range(200):
        if not orch.busy:
            break
        await asyncio.sleep(0.05)
    assert not orch.busy
    pos = {entry: n for n, entry in enumerate(log)}
    assert pos[("tool.start", "b")] < pos[("tool.end", "a")], "adjacent reads a and b did not overlap"
    assert pos[("tool.end", "c")] < pos[("tool.start", "d")], "timer_list started before timer_set finished"
    assert [e for e in log if e[0] == "tool.start"] == [("tool.start", x) for x in "abcd"]
