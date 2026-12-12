"""The fast-path matcher must only ever name tools that can actually run.

`fast_path.match` short-circuits the LLM, so a wrong tool name is not a loud failure:
the orchestrator looks the name up, gets nothing, falls through, and the user's simple
command quietly becomes a model turn. The inherited table had four such names, which is
why this test exists rather than a comment.

Two invariants:
  1. every emitted name is registered;
  2. every emitted name is *offered* - a Restricted tool is never resolvable without a
     contract grant, so matching one is the same bug wearing a different hat.
"""

from __future__ import annotations

import pytest

from dracula import fast_path, tools

EMITTED = sorted({tool for _, tool, _, _ in fast_path._PATTERNS})


def test_patterns_are_not_empty():
    # 18 live patterns. Asserted so an accidental truncation of the table is a failure
    # rather than a quietly smaller fast path.
    assert len(fast_path._PATTERNS) >= 15


@pytest.mark.parametrize("name", EMITTED)
def test_every_emitted_tool_is_registered(name):
    assert name in tools.REGISTRY, f"fast_path emits {name!r}, which is not registered"


@pytest.mark.parametrize("name", EMITTED)
def test_every_emitted_tool_is_offered(name):
    assert name in tools.default_allowlist(), (
        f"fast_path emits {name!r}, which is not in the allowlist and so can never resolve"
    )


@pytest.mark.parametrize("text,expected", [
    ("open notepad", "apps_open"),
    ("launch spotify", "apps_open"),
    ("close calculator", "window_close"),
    ("lock", "power_lock"),
    ("lock the screen", "power_lock"),
    ("mute", "volume_set"),
    ("volume 50", "volume_set"),
    ("play", "media_control"),
    ("paste", "clipboard_read"),
    ("what time is it?", "system_status"),
])
def test_common_commands_match(text, expected):
    found = fast_path.match(text)
    assert found is not None, f"{text!r} matched nothing"
    assert found.tool == expected


@pytest.mark.parametrize("text", [
    "open notepad",
    "close calculator",
    "volume 50",
    "mute",
    "play",
    "lock the screen",
])
def test_matched_arguments_validate_against_the_tool(text):
    """A matched call must survive the tool's own pydantic model, or it fails at execution."""
    found = fast_path.match(text)
    assert found is not None
    spec = tools.REGISTRY[found.tool]
    spec.validate(found.args)  # raises pydantic.ValidationError if the shape is wrong


def test_sleep_is_not_matched_because_no_such_tool_is_offered():
    # There is no sleep tool in the allowlist. Matching it would have produced a call
    # that could never run; falling through to the model is the honest behaviour.
    assert fast_path.match("sleep") is None


@pytest.mark.parametrize("text", ["screenshot", "weather", "set a timer for 5 minutes", "stopwatch"])
def test_commands_whose_modules_are_not_yet_offered_fall_through(text):
    """Appendix A keeps these modules unreviewed, so matching them would resolve to nothing.

    They go to the model instead. When a module is reviewed into `OFFERED`, its pattern
    is added back and this list shrinks - the parametrised registration test above is
    what stops the reverse mistake.
    """
    assert fast_path.match(text) is None


def test_empty_and_overlong_input_are_rejected():
    assert fast_path.match("") is None
    assert fast_path.match("   ") is None
    assert fast_path.match("open " + "x" * 300) is None
