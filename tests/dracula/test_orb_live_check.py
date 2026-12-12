"""The live check must produce the states it claims, or it is worse than useless (T4.5).

`scripts/orb_live_check.py` exists for exactly one reason: a person is going to run it once, watch
their screen, and tell us whether the orb works. If its stimulus is wrong, that single run produces
a *false* failure - the person reports that speaking looks broken when what they actually saw was the
acting face, and a real feature gets "fixed" for no reason.

Writing the script the obvious way produced three such mistakes, all found by tracing the controller
rather than by running the script (which needs a screen and a human):

1. It set state and slept, never calling `tick`. `on_event` only records state; `tick` is the only
   thing that draws. The window would have been blank for every step.
2. It never ended speech or the voice session, so `_speaking` stayed set - and `speaking` is
   deliberately **not** in `DISMISSABLE`, so the 8 s dismissal could never fire and the script would
   have reported "dismissal did not fire" against a working feature.
3. It claimed "speaking" and "handoff" while `_run` still held `acting`, and `RUN_STATES` outranks
   both. The person would have watched the acting face while being told it was speaking.

These tests replay the script's own `STEPS` through the **real** `OrbController`, so a future edit to
the walkthrough that does not reach the state it names fails here instead of costing the one manual
run. They assert the stimulus is right; they cannot and do not claim the orb was seen working.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "orb_live_check.py"

sys.path.insert(0, str(REPO_ROOT / "src"))

from dracula.dracula.orb.controller import OrbController
from dracula.dracula.orb.window import DISMISSABLE


@pytest.fixture(scope="module")
def live_check():
    """The script as a module, loaded by path - `scripts/` is not a package."""
    spec = importlib.util.spec_from_file_location("orb_live_check", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _replay(controller: OrbController, events: list[dict]) -> str:
    state = controller.state
    for event in events:
        state = controller.on_event(event)
    return state


def test_every_step_reaches_the_state_it_is_named_for(live_check):
    """Walk `STEPS` exactly as `run_sequence` does. Each label must be the controller's state.

    This is the test that would have caught the `acting`-outranks-`speaking` mistake: the old step
    list produced `acting` for a step called "speaking", and nothing in the script noticed because a
    label is just a string.
    """
    controller = OrbController()
    controller.state = "idle"  # `OrbHost.appear()` does this before the first step
    assert controller.state == "idle"

    for name, events, _expect, _hold in live_check.STEPS:
        reached = _replay(controller, events)
        assert reached == name, (
            f"step {name!r} produces {reached!r}. The live check would tell the person to look for "
            f"{name!r} while the orb shows {reached!r}."
        )


def test_the_steps_cover_every_face_that_was_unreachable(live_check):
    """`success` and `error` are called out in the script's own output, so they must be in the list.

    Both were unreachable until they were fixed this week, and both are named in the printed
    instructions - a person reading "a CHECK MARK" and seeing a plain circle is the evidence we are
    asking for. If either step disappears, the check silently stops testing the thing it exists for.
    """
    names = [name for name, _events, _expect, _hold in live_check.STEPS]
    assert "success" in names
    assert "error" in names


def test_quiet_events_return_a_faulted_orb_to_a_dismissable_idle(live_check):
    """The sequence has to come back to `idle` before the card, and again before the dismissal.

    A fault outranks everything and a plain `state: idle` does not clear it - `_error` is only reset
    by real activity. So this asserts the listed events genuinely dig the orb out of an error, which
    is what the script relies on to show the card and then watch it dismiss. Without it the dismissal
    step would fail on the script's own leftover state.
    """
    controller = OrbController()
    controller.state = "idle"
    for _name, events, _expect, _hold in live_check.STEPS:
        _replay(controller, events)
    assert controller.state == "error"

    assert _replay(controller, live_check.QUIET_EVENTS) == "idle"
    assert "idle" in DISMISSABLE


def test_the_approval_request_puts_a_real_card_on_screen(live_check):
    """The card step must actually set `pending`, or the person is asked to judge an orb.

    `approval.request` is the only message that fills `OrbHost.tick`'s card branch. A request with a
    missing `approval_id` is caught by `card.from_request` and leaves `pending` None, so the step
    would show a small orb instead of a card and the person would report the card as broken.
    """
    controller = OrbController()
    controller.state = "idle"
    state = controller.on_event(live_check.APPROVAL)

    assert state == "awaiting_approval"
    assert controller.pending is not None, "the card step must produce a drawable card"
    assert controller.pending.approval_id == live_check.APPROVAL["approval_id"]
    assert controller.pending.target == "notes.txt", "the card must show the exact target"


def test_answering_the_card_and_quieting_again_leaves_a_dismissable_orb(live_check):
    """After the card is answered the orb must be back to something that can dismiss.

    `approval.resolved` clears the run but touches nothing else, so the script quiets the orb again.
    Without that second `QUIET_EVENTS` pass the dismissal step would be measuring a state that is
    not allowed to dismiss.
    """
    controller = OrbController()
    controller.state = "idle"
    controller.on_event(live_check.APPROVAL)
    controller.on_event(
        {"type": "approval.resolved", "approval_id": live_check.APPROVAL["approval_id"]})
    assert controller.pending is None

    assert _replay(controller, live_check.QUIET_EVENTS) == "idle"
    assert controller.state in DISMISSABLE


def test_the_hold_times_are_long_enough_to_read(live_check):
    """A human has to read the instruction *and* look at the orb inside one hold.

    Four seconds is the floor: every step prints two lines of prose before it starts. A step trimmed
    to a fraction of a second would be unjudgeable and the answer would default to "yes" without
    anybody having seen anything.
    """
    for name, _events, expect, hold in live_check.STEPS:
        assert hold >= 4.0, f"step {name!r} holds for {hold}s, too short to read"
        assert expect.strip(), f"step {name!r} must say what to look for"
    assert live_check.DISMISS_HOLD_S > 8.0, "the dismissal needs watching past the 8 s mark"
