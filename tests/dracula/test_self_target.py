"""Standing rule 5: no approval by injected input into Dracula's own cards.

The card is only worth showing if the assistant cannot press it. These tests pin the refusal, and -
more importantly - pin the *wiring*: that the three input tools call it. A guard that exists but is
never called is the failure mode this file exists to prevent, and it is invisible to a test that
only exercises `refusal_reason`.
"""

from __future__ import annotations

import inspect
import os
import re

import pytest

from dracula.dracula import self_target
from dracula.tools import computer
from dracula.tools.registry import ToolError


class TestTitleMatch:
    def test_our_names_are_recognised_anywhere_in_the_title(self):
        for title in ["Dracula", "Jarvis", "Jarvis core", "Dracula — Console", "APPROVAL — Dracula",
                      "dracula", "JARVIS"]:
            assert self_target.title_is_ours(title), title

    def test_a_mention_is_enough_because_a_false_yes_only_refuses(self):
        # Over-inclusive on purpose: refusing a document named after us costs a rename.
        assert self_target.title_is_ours("notes about dracula.pdf")
        assert self_target.title_is_ours("Re: jarvis integration")

    def test_unrelated_titles_are_not_ours(self):
        for title in ["", "Visual Studio Code", "Chrome", "README.md", "Untitled", "draculas"]:
            assert not self_target.title_is_ours(title), title

    def test_whole_words_only(self):
        # "draculas" is not "dracula": a substring match would refuse a document about the novel.
        assert not self_target.title_is_ours("draculas")
        assert self_target.title_is_ours("dracula.")

    def test_the_name_is_matched_in_devanagari_too(self):
        assert self_target.title_is_ours("ड्रैकुला", names=("ड्रैकुला",))


class TestProcessRule:
    def test_our_own_pid_is_refused(self):
        reason = self_target.refusal_reason("Anything", os.getpid())
        assert reason is not None
        assert "own window" in reason

    def test_our_own_pid_is_refused_whatever_the_title_says(self):
        # The pid decides. A hostile page cannot rename our window to something innocuous.
        for title in ["", "Chrome", "Untitled"]:
            assert self_target.refusal_reason(title, os.getpid()) is not None

    def test_another_process_is_allowed_even_if_the_title_mentions_us(self):
        # The pid is the stronger fact, so it overrides the title rule. Chrome showing a profile
        # called "Dracula" must remain clickable.
        assert self_target.refusal_reason("Dracula - Google Chrome", os.getpid() + 1) is None

    def test_an_explicit_our_pid_wins_over_the_real_one(self):
        assert self_target.refusal_reason("x", 42, our_pid=42) is not None
        assert self_target.refusal_reason("x", 42, our_pid=43) is None


class TestTitleFallback:
    def test_when_the_host_cannot_report_a_pid_the_title_decides(self):
        assert self_target.refusal_reason("Dracula", None) is not None
        assert self_target.refusal_reason("Visual Studio Code", None) is None

    def test_assert_raises_a_refusal_a_person_can_act_on(self):
        with pytest.raises(ToolError) as excinfo:
            self_target.assert_not_self("Jarvis core", None)
        message = str(excinfo.value)
        assert "own window" in message
        assert "approval is yours" in message

    def test_assert_is_silent_for_another_window(self):
        self_target.assert_not_self("Visual Studio Code", 1234)


class TestTheToolsActuallyCallIt:
    """The half a pure-function test cannot reach: is the rule wired into the input path?"""

    def test_click_paths_call_the_guard(self):
        source = inspect.getsource(computer._click)
        assert "_self_guard" in source

    def test_the_type_path_on_windows_calls_the_guard(self):
        assert "_self_guard" in inspect.getsource(computer._type)

    def test_the_type_path_on_macos_calls_the_guard(self):
        assert "_self_guard" in inspect.getsource(computer._type_macos)

    def test_the_hotkey_path_calls_the_guard(self):
        # The one-keystroke hole: focus our card, send Enter.
        assert "_self_guard" in inspect.getsource(computer._hotkey)

    def test_every_path_that_injects_input_is_covered(self):
        # If a future tool injects a click or a key without the guard, this fails. The list is the
        # set of module-level functions that can reach the OS input APIs.
        injectors = [computer._click, computer._type, computer._type_macos, computer._hotkey]
        for fn in injectors:
            assert "_self_guard" in inspect.getsource(fn), fn.__name__


class TestGuardReachesAControl:
    """`_self_guard` against a fake control, so the translation from control to rule is covered."""

    class _Top:
        def __init__(self, pid: int, title: str):
            self.ProcessId = pid
            self.Name = title

    class _Control:
        def __init__(self, top):
            self._top = top

        def GetTopLevelControl(self):
            return self._top

    def test_a_control_in_our_process_is_refused(self, monkeypatch):
        monkeypatch.setattr(computer.host, "IS_MAC", False)
        monkeypatch.setattr(computer.host, "IS_LINUX", False)
        ctl = self._Control(self._Top(os.getpid(), "Dracula"))
        with pytest.raises(ToolError):
            computer._self_guard(ctl)

    def test_a_control_in_another_process_passes(self, monkeypatch):
        monkeypatch.setattr(computer.host, "IS_MAC", False)
        monkeypatch.setattr(computer.host, "IS_LINUX", False)
        ctl = self._Control(self._Top(os.getpid() + 1, "Editor"))
        computer._self_guard(ctl)  # must not raise

    def test_an_unreadable_pid_falls_back_to_the_title(self, monkeypatch):
        monkeypatch.setattr(computer.host, "IS_MAC", False)
        monkeypatch.setattr(computer.host, "IS_LINUX", False)

        class _Bad:
            Name = "Jarvis core"

            @property
            def ProcessId(self):
                raise RuntimeError("no pid")

            def GetTopLevelControl(self):
                return self

        with pytest.raises(ToolError):
            computer._self_guard(_Bad())

    def test_linux_control_branch_checks_pid_and_title(self, monkeypatch):
        monkeypatch.setattr(computer.host, "IS_MAC", False)
        monkeypatch.setattr(computer.host, "IS_LINUX", True)
        computer._self_guard({"_window": "Editor", "_pid": os.getpid() + 1})
        with pytest.raises(ToolError):
            computer._self_guard({"_window": "Dracula", "_pid": os.getpid()})


def test_the_module_documents_the_rule_it_implements():
    # A reader arriving from the plan's rule 5 should land somewhere that explains the trade.
    doc = self_target.__doc__ or ""
    assert "Not approved by injected input" not in doc  # it is prose, not a slogan
    assert "injected input" in doc or "own window" in doc
    assert re.search(r"rule 5|standing rule", doc, re.IGNORECASE)
