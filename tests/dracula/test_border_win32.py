"""Tests for Step 4 rotating blood-red target border geometry, Win32 controller, and orchestrator hook."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from dracula.config import ProviderSpec
from dracula.core.orb import border, border_win32
from dracula.orchestrator import Orchestrator
from dracula.outcome_verify import OutcomeVerifier, VerificationResult
from dracula.providers import Completion, ProviderError, Router, ToolCall
from dracula.providers.base import StreamEvent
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
        def __init__(self, spec: ProviderSpec) -> None:
            self.spec = spec

        async def list_models(self) -> list[str]:
            if self.spec.id == "gemini":
                return ["m1"]
            raise ProviderError("down", retryable=True, kind="unreachable")

        async def stream(
            self,
            model: str,
            system: str,
            messages: list[dict[str, Any]],
            tools: list[dict[str, Any]],
        ) -> AsyncIterator[StreamEvent]:
            yield script.pop(0)

        async def aclose(self) -> None:
            pass

    class _FakeVerifier(OutcomeVerifier):
        async def verify(
            self,
            tool_name: str,
            args: dict[str, Any],
            result: Any,
            intent: str | None = None,
        ) -> VerificationResult:
            return VerificationResult(verified=True, confidence=1.0, evidence="ok")

    router = Router(
        store.get_settings,
        factory=lambda spec, _k: _Provider(spec),
        key_lookup=lambda pid: "k" if pid == "gemini" else None,
    )
    await router.probe()

    term = __import__("dracula.tools.terminal_tools", fromlist=["terminal_tools"])
    # Stub the worker: the orchestrator resolves the real registry, and Windows would open a console.
    monkeypatch.setattr(term, "_run", lambda _c: {"command": "ipconfig /all", "output": "ok"})

    fake_border = _FakeBorder()
    orch = Orchestrator(
        store,
        router,
        lambda _m: asyncio.sleep(0),
        verifier=_FakeVerifier(),
        border=fake_border,
    )
    try:
        await orch.submit("open cmd and check my ip")
        assert orch._task is not None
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


@pytest.mark.parametrize("kill", [False, True])
def test_late_attach_does_not_leave_a_border_behind(monkeypatch: pytest.MonkeyPatch, kill: bool) -> None:
    controller = border_win32.Win32BorderController()
    controller.snapshot_windows()
    monkeypatch.setattr(border_win32, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(controller, "_run_loop", lambda stop: stop.wait())
    monkeypatch.setattr(controller, "_foreground_candidate", lambda: 5)
    monkeypatch.setattr(controller, "_visible_windows", lambda: [5])
    if kill:
        controller.clear()
    else:
        controller.schedule_hide(0.1)
    controller.attach_after("apps_open", set())
    time.sleep(0.4)
    assert controller._thread is None


def test_shooting_star_profile_rotates_in_3s_with_head_and_fading_tail() -> None:
    assert border.BORDER_TURN_S == 3.0
    assert border.BORDER_FPS == 60
    prof = border.shooting_star_profile(100, 0.5)
    # Head at index 50 is peak (1.0), trailing tail behind it (e.g. index 40 -> 30) decays, ahead is near 0.
    assert prof[50] == pytest.approx(1.0)
    assert prof[42] > prof[32] > prof[20]
    assert prof[60] < 0.05
    assert np.allclose(prof, border.shooting_star_profile(100, 1.5))

    fields = border.build_strip_fields((100, 100, 300, 220), 12)
    top_buf = border.render_strip_bgra(fields[0], 0.0)
    bot_buf = border.render_strip_bgra(fields[1], 0.0)
    top_arr = np.frombuffer(top_buf, dtype=np.uint8).reshape(fields[0].height, fields[0].width, 4)
    bot_arr = np.frombuffer(bot_buf, dtype=np.uint8).reshape(fields[1].height, fields[1].width, 4)
    assert int(top_arr[..., 3].max()) > int(bot_arr[..., 3].max())


def test_z_order_places_strips_above_target_and_under_foreground_windows() -> None:
    class _FakeUser32:
        def __init__(self, order: list[int], topmost: set[int]) -> None:
            self.order = order  # index 0 is topmost in Win32 Z-order
            self.topmost = topmost

        def GetWindowLongPtrW(self, hwnd: int, _idx: int) -> int:
            return border_win32.WS_EX_TOPMOST if hwnd in self.topmost else 0

        def GetWindow(self, hwnd: int, cmd: int) -> int:
            assert cmd == border_win32.GW_HWNDPREV
            idx = self.order.index(hwnd)
            return self.order[idx - 1] if idx > 0 else 0

    strips = [101, 102, 103, 104]
    own = set(strips)

    # Background target behind an active foreground window -> strips stay directly below `front` (200),
    # skipping existing strip handles and never promoting to HWND_TOPMOST.
    u32_behind = _FakeUser32([900, 200, *strips, 300], topmost={900})
    assert border_win32._z_insert_after(u32_behind, 300, own) == (200, False)
    assert border_win32._strips_above_target(u32_behind, 300, strips) is True

    # Misaligned when another window moves between the strips and target -> triggers re-anchoring.
    u32_occluded = _FakeUser32([900, *strips, 200, 300], topmost={900})
    assert border_win32._strips_above_target(u32_occluded, 300, strips) is False

    # Normal target at top of normal band (only topmost window 900 above it) -> HWND_TOP, not HWND_TOPMOST.
    u32_front = _FakeUser32([900, *strips, 300, 200], topmost={900})
    assert border_win32._z_insert_after(u32_front, 300, own) == (border_win32.HWND_TOP, False)

    # Always-on-top target itself keeps HWND_TOPMOST band parity.
    u32_tm_target = _FakeUser32([*strips, 300, 200], topmost={300})
    assert border_win32._z_insert_after(u32_tm_target, 300, own) == (border_win32.HWND_TOPMOST, True)
    assert border_win32._strips_above_target(u32_tm_target, 300, strips) is False


