"""Every state the renderer can draw must be selectable by something.

Five defects of one shape were found in T4.4, and not one of them was a broken renderer:

| Symptom | What was actually wrong |
|---|---|
| the error face never appeared | `on_event` cleared the run on `error`, so the orb fell back to `idle` |
| the DONE face never appeared | `controller.py` never mentioned `success` at all - no flag, no branch |
| the approval card never appeared | `render_card` had no production caller |
| the orb never left the screen | `OrbHost.dismiss` had no caller |
| the orb never appeared on the wake word | `hub.summon` was bound to `bring_forward` alone |

Each one drew correctly. What was missing was a *producer* - the wiring that selects the state. The
tests that passed were the ones driving the code directly, so an entire layer could be absent while
the suite stayed green.

This file closes the class rather than the instances: it walks `spec.LOOKS` and asserts every
drawable state is reachable through real code. A face added to the renderer and forgotten in the
state machine fails here on the day it is added, when it is still cheap to fix.
"""

from __future__ import annotations

import pytest

from dracula.dracula.orb import controller, spec, window

# One message sequence per state, using only messages the gateway really emits. A sequence rather
# than a single event, because a state is usually reached by what came before it - `success` needs a
# run to have finished, `error` needs one to have failed.
REACHABLE_BY: dict[str, list[dict]] = {
    "listening": [{"type": "voice.session", "state": "listening"}],
    "thinking": [{"type": "state", "state": "thinking"}],
    "acting": [{"type": "tool.start", "index": 0, "total": 2}],
    "speaking": [{"type": "speech.level", "level": 0.5}],
    "awaiting_approval": [{
        "type": "approval.request",
        "approval_id": "a1",
        "tool": "files_write",
        "summary": "Create the file",
        "args": {"path": "notes.txt"},
        "tier": 2,
        "reason": "needs approval",
    }],
    "handoff": [{"type": "voice.session", "state": "handoff"}],
    "success": [{"type": "assistant.done"}],
    "error": [{"type": "error", "message": "boom"}],
}

# Two states are not selected by a gateway message at all, so a message probe cannot reach them and
# an empty probe would be worse than none - the loop would never run and the assertion would compare
# against `""`, passing while proving nothing. They are asserted through their real producers below,
# and this set is itself asserted so a failing state cannot be quietly moved into it.
_NOT_MESSAGE_DRIVEN = frozenset({"hidden", "idle"})


class _RecordingWindow:
    """The minimum `OrbHost` needs. Only `appear` is exercised here, which draws nothing."""

    def render(self, state, *, level=0.0, step=None, reduced_motion=False, t=0.0) -> None:
        pass

    def render_card(self, approval) -> None:
        pass

    def reposition(self, screen) -> None:
        pass


def _message_driven_states() -> list[str]:
    return sorted(set(spec.LOOKS) - _NOT_MESSAGE_DRIVEN)


def test_the_exclusions_are_exactly_the_two_states_with_other_producers():
    """Keeps the exclusion honest: nothing can be moved out of the message probes to hide a bug."""
    assert _NOT_MESSAGE_DRIVEN == {"hidden", "idle"}


def test_every_message_driven_state_has_a_probe():
    """The guard on the guard: a tenth face added to `spec.LOOKS` fails here until it has a probe."""
    missing = [s for s in _message_driven_states() if s not in REACHABLE_BY]
    assert not missing, (
        f"{missing} are drawn by spec.LOOKS but have no probe here. Add one - or, if nothing can "
        f"select them, they are the sixth defect of this shape and should be fixed, not listed."
    )


def test_no_probe_refers_to_a_face_the_renderer_no_longer_draws():
    """A probe for a dropped state is dead weight that would hide a rename."""
    stale = [s for s in REACHABLE_BY if s not in spec.LOOKS]
    assert not stale, f"{stale} are probed here but spec.LOOKS no longer draws them"


@pytest.mark.parametrize("state", _message_driven_states())
def test_the_state_machine_can_reach_every_face_the_renderer_draws(state):
    """The defect this file exists for: a face that draws perfectly and can never be selected.

    Driven through the real `OrbController`, not a fake, because in all five recorded cases the
    broken layer was the wiring between the messages and the state - never the drawing.
    """
    orb = controller.OrbController()
    reached = ""

    for message in REACHABLE_BY[state]:
        reached = orb.on_event(message)

    assert reached == state, (
        f"spec.LOOKS draws {state!r} but the controller settles on {reached!r} after the messages "
        f"that should produce it, so that face can never appear on screen"
    )


def test_idle_is_produced_by_summoning_a_cold_orb():
    """`idle` comes from `OrbHost.appear`, not from a message - the orb is awake but has no news."""
    host = window.OrbHost(_RecordingWindow())
    host.appear()
    assert host.controller.state == "idle"


def test_hidden_is_produced_by_dismissing_the_orb():
    """`hidden` comes from `dismiss`, which is also the only thing that takes the orb off screen."""
    host = window.OrbHost(_RecordingWindow())
    host.appear()
    host.dismiss()
    assert host.controller.state == "hidden"


@pytest.mark.parametrize("state", sorted(spec.LOOKS))
def test_every_drawable_state_is_one_the_window_will_actually_show(state):
    """The other direction: a reachable state the window suppresses fails the same way, inverted."""
    assert window.visible_for(state) == (state != "hidden"), (
        f"window.visible_for({state!r}) disagrees with whether it should be on screen"
    )
