"""Acceptance tests for Upgrade Steps 0-5 (voice, multi-step NLU, YouTube, visible terminal, border).

Run one step:  uv run pytest tests/dracula/test_upgrade_plan.py -k Step1 -v -p no:randomly
No test opens an app, a browser or the network.
"""

from __future__ import annotations

import importlib

import pytest
from pydantic import ValidationError

from dracula import fast_path, tools
from dracula.config import DEFAULT_SETTINGS
from dracula.core import nlu
from dracula.core.contract import build_contract
from dracula.orchestrator import is_simple_request

LONG_COMMANDS = [
    "open chrome search for youtube and search the song and play it",
    "open chrome and search youtube for believer and play first video",
    "open cmd and do network search",
    "open cmd and run a network scan",
    "open cmd and check my network",
]


def shortcut(text: str):
    return nlu.match(text, "en") or fast_path.match(text)


def allowed(utterance: str, name: str) -> bool:
    assert name in tools.registry.OFFERED, f"{name} is not offered to the model"
    return build_contract(utterance).permits_tool(name, tools.REGISTRY[name].effects)


class TestStep0Voice:
    def test_replies_are_spoken_by_default(self):
        assert DEFAULT_SETTINGS["voice"]["speak"] is True


class TestStep1Shortcuts:
    @pytest.mark.parametrize("text", LONG_COMMANDS)
    def test_long_command_reaches_the_model(self, text):
        assert shortcut(text) is None

    @pytest.mark.parametrize("text,tool", [
        ("open notepad", "apps_open"),
        ("open chrome and search kimi", "browser_launch_profile"),
        ("mute", "volume_set"),
    ])
    def test_short_commands_still_use_shortcuts(self, text, tool):
        found = shortcut(text)
        assert found is not None and found.tool == tool


class TestStep2YouTube:
    @pytest.mark.parametrize("text", [
        "play believer on youtube",
        "open chrome and search youtube for believer and play first video",
    ])
    def test_tool_is_allowed(self, text):
        assert allowed(text, "youtube_play_query")

    @pytest.fixture
    def yt(self, monkeypatch):
        mod = importlib.import_module("dracula.tools.youtube_tools")
        calls = {"opened": [], "pressed": 0}
        monkeypatch.setattr(mod, "_search", lambda q, n: [
            {"title": "Believer", "url": "https://www.youtube.com/watch?v=abc123"}])
        monkeypatch.setattr(mod, "_open_in_chrome", calls["opened"].append, raising=False)
        monkeypatch.setattr(mod, "PLAY_WAIT_S", 0, raising=False)

        def press():
            calls["pressed"] += 1

        monkeypatch.setattr(mod, "_press_play", press, raising=False)
        return mod, calls, monkeypatch

    async def run(self, mod, statuses, monkeypatch):
        states = iter(statuses)
        monkeypatch.setattr(mod, "_playback_status", lambda title: next(states), raising=False)
        tool = tools.REGISTRY["youtube_play_query"]
        return await tool.handler(tool.validate({"query": "believer"}))

    async def test_opens_the_watch_page_not_search_results(self, yt):
        mod, calls, mp = yt
        result = await self.run(mod, ["playing"], mp)
        assert calls["opened"] == ["https://www.youtube.com/watch?v=abc123"]
        assert result["playing"] is True and calls["pressed"] == 0

    async def test_presses_play_when_autoplay_is_blocked(self, yt):
        mod, calls, mp = yt
        result = await self.run(mod, ["paused", "playing"], mp)
        assert result["playing"] is True and calls["pressed"] == 1

    async def test_never_claims_success_if_still_paused(self, yt):
        mod, _, mp = yt
        with pytest.raises(tools.ToolError):
            await self.run(mod, ["paused", "paused"], mp)

    async def test_unknown_state_does_not_toggle_the_player(self, yt):
        mod, calls, mp = yt
        result = await self.run(mod, ["unknown"], mp)
        assert result["playing"] is None and calls["pressed"] == 0


class TestStep3Terminal:
    @pytest.mark.parametrize("text", LONG_COMMANDS[2:])
    def test_tool_is_allowed(self, text):
        assert allowed(text, "terminal_run")

    @pytest.fixture
    def term(self):
        return importlib.import_module("dracula.tools.terminal_tools")

    @pytest.mark.parametrize("bad", ["format c:", "ip; del *", "shutdown", ""])
    def test_rejects_anything_outside_the_list(self, term, bad):
        tool = tools.REGISTRY["terminal_run"]
        with pytest.raises((ValidationError, tools.ToolError)):
            tool.validate({"command_id": bad})

    async def test_opens_a_visible_console(self, term, monkeypatch):
        seen = []
        monkeypatch.setattr(term, "IS_WINDOWS", True)
        monkeypatch.setattr(term.subprocess, "Popen", lambda argv, **kw: seen.append((argv, kw)))
        monkeypatch.setattr(term, "_read_output", lambda path: "IPv4 Address: 192.168.1.5")
        tool = tools.REGISTRY["terminal_run"]
        result = await tool.handler(tool.validate({"command_id": "ip"}))
        argv, kw = seen[0]
        assert argv[0] == "powershell" and "-NoExit" in argv and "ipconfig /all" in argv[-1]
        assert "creationflags" in kw
        assert "192.168.1.5" in result["output"]

    def test_output_is_treated_as_untrusted(self, term):
        assert tools.REGISTRY["terminal_run"].taints is True


class TestStep4Border:
    @pytest.fixture
    def border(self):
        return importlib.import_module("dracula.core.orb.border")

    def test_four_strips_sit_outside_the_window(self, border):
        strips = border.strip_rects((100, 100, 900, 700), 12)
        assert sorted(strips) == sorted([
            (88, 88, 912, 100), (88, 700, 912, 712),
            (88, 100, 100, 700), (900, 100, 912, 700)])

    def test_colors_are_blood_red_and_rotate(self, border):
        a = border.gradient_colors(360, 0.0)
        assert a.shape == (360, 3)
        assert (a[:, 0] >= 0x8A).all() and (a[:, 1:] <= 0x1A).all()
        assert (a != border.gradient_colors(360, 0.25)).any()
        assert (a == border.gradient_colors(360, 1.0)).all()

    def test_picks_the_new_window(self, border):
        assert border.pick_window({1, 2}, [3, 1, 2], foreground=1) == 3

    def test_falls_back_to_foreground_when_window_is_reused(self, border):
        assert border.pick_window({1, 2}, [1, 2], foreground=2) == 2


class TestStep5MultiStep:
    @pytest.mark.parametrize("text", LONG_COMMANDS)
    def test_multi_step_uses_the_smart_model(self, text):
        assert not is_simple_request(text)

    def test_single_step_stays_fast(self):
        assert is_simple_request("open notepad")
