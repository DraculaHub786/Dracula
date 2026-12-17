"""Tests for Step 4 rotating blood-red target border geometry, Win32 controller, and orchestrator hook."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from dracula import tools
from dracula.core.orb import border, border_win32
from dracula.orchestrator import Orchestrator
from dracula.providers import Completion, ProviderError, Router, ToolCall
from dracula.store import Store


def test_strip_rects_inside_for_maximized_windows_has_no_overlap() -> None:
    rects = border.strip_rects((0, 0, 1920, 1080), 14, inside=True)
    assert rects == [
        (0, 0, 1920, 14),
        (0, 1066, 1920, 1080),
        (0, 14, 14, 1066),
        (1906, 14, 1920, 1066),
    ]


def test_glow_alpha_is_solid_for_first_3px_and_decays() -> None:
    alphas = border.glow_alpha(np.array([0, 1, 2, 3, 7, 13]))
    assert list(alphas[:4]) == [255, 255, 255, 255]
    assert alphas[3] > alphas[4] > alphas[5] >= 0


def test_build_strip_fields_and_render_premultiplied_bgra() -> None:
    fields = border.build_strip_fields((100, 100, 300, 220), 14)
    assert len(fields) == 4
    for field in fields:
        buf = border.render_strip_bgra(field, 0.25)
        assert len(buf) == field.width * field.height * 4
        arr = np.frombuffer(buf, dtype=np.uint8).reshape(field.height, field.width, 4)
        # Alpha premultiplication invariant: B, G, R <= A at every pixel
        assert (arr[..., 0] <= arr[..., 3]).all()
        assert (arr[..., 1] <= arr[..., 3]).all()
        assert (arr[..., 2] <= arr[..., 3]).all()


def test_should_outline_tool_covers_window_and_browser_tools() -> None:
    for name in (
        "apps_open",
        "browser_launch_profile",
        "web_open",
        "youtube_play_query",
        "terminal_run",
        "window_focus",
        "ui_click",
        "ui_type",
        "browser_open",
        "browser_click",
    ):
        assert border.should_outline_tool(name) is True
    for name in ("time_now", "system_status", "file_read"):
        assert border.should_outline_tool(name) is False


@pytest.mark.asyncio
async def test_orchestrator_hooks_border_on_target_tools_and_clears_on_kill(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[tuple[str, object]] = []

    class _FakeBorder(border_win32.BorderController):
        def snapshot_windows(self) -> set[int]:
            events.append(("snapshot", None))
            return {10}

        def attach_after(self, tool_name: str, before: set[int]) -> int:
            events.append(("attach", (tool_name, frozenset(before))))
            return 42

        def schedule_hide(self, delay_s: float = border.BORDER_LINGER_S) -> None:
            events.append(("schedule_hide", delay_s))

        def clear(self) -> None:
            events.append(("clear", None))

    store = Store(tmp_path / "border_hook.db")
    store.update_settings({"models": {"gemini": "m1"}})
    script = [
        Completion("", [ToolCall("c1", "terminal_run", {"command_id": "ip"})], "tool_use"),
        Completion("Done."),
    ]

    class _Provider:
        def __init__(self, spec):
            self.spec = spec

        async def list_models(self) -> list[str]:
            if self.spec.id == "gemini":
                return ["m1"]
            raise ProviderError("down", retryable=True, kind="unreachable")

        async def stream(self, model, system, messages, tools_):
            yield script.pop(0)

        async def aclose(self) -> None:
            pass

    router = Router(
        store.get_settings,
        factory=lambda spec, _k: _Provider(spec),
        key_lookup=lambda pid: "k" if pid == "gemini" else None,
    )
    await router.probe()

    term = __import__("dracula.tools.terminal_tools", fromlist=["terminal_tools"])
    monkeypatch.setattr(tools, "REGISTRY", {**tools.REGISTRY, "terminal_run": SimpleNamespace(
        name="terminal_run",
        args_model=term.TerminalArgs,
        tier=tools.REGISTRY["terminal_run"].tier,
        effects=tools.REGISTRY["terminal_run"].effects,
        sensitive=False,
        taints=True,
        timeout_s=5.0,
        validate=tools.REGISTRY["terminal_run"].validate,
        dump=tools.REGISTRY["terminal_run"].dump,
        classify_call=tools.REGISTRY["terminal_run"].classify_call,
        summary=tools.REGISTRY["terminal_run"].summary,
        handler=lambda _a: asyncio.sleep(0, result={"command": "ipconfig /all", "output": "ok"}),
    )})

    fake_border = _FakeBorder()
    orch = Orchestrator(
        store,
        router,
        lambda _m: asyncio.sleep(0),
        verifier=SimpleNamespace(verify=lambda *_a, **_k: asyncio.sleep(0, result=SimpleNamespace(verified=True, evidence="ok"))),
        border=fake_border,
    )
    try:
        await orch.submit("open cmd and check my ip")
        await asyncio.wait_for(orch._task, timeout=3.0)
        if orch._border_task is not None:
            await asyncio.wait_for(orch._border_task, timeout=3.0)
        assert ("snapshot", None) in events
        assert ("attach", ("terminal_run", frozenset({10}))) in events
        assert any(kind == "schedule_hide" for kind, _ in events)

        events.clear()
        await orch.cancel("Stopped by kill switch.")
        assert ("clear", None) in events
    finally:
        store.close()


def test_terminal_run_cleans_up_temp_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from dracula.tools import terminal_tools

    created = tmp_path / "dracula-term-clean"
    created.mkdir()
    monkeypatch.setattr(terminal_tools, "IS_WINDOWS", True)
    monkeypatch.setattr(terminal_tools.tempfile, "mkdtemp", lambda prefix="": str(created))
    monkeypatch.setattr(terminal_tools.subprocess, "Popen", lambda *_a, **_k: None)
    monkeypatch.setattr(terminal_tools, "_read_output", lambda _p: "arp output")

    res = terminal_tools._run("devices")
    assert res == {"command": "arp -a", "output": "arp output"}
    assert not created.exists()

