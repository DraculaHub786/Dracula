"""Turn gateway events into one orb state, and time the wake-to-first-frame budget (T4.2).

The orb does not decide anything. Every state it shows is emitted by something that knows: the wake
listener knows it is listening, `speech.play` knows it is speaking, the orchestrator knows a run is
thinking. This module is the small state machine that turns those events into a single current state,
because more than one of them can be true at once - a person can talk while a tool is running.

The precedence is the one T4.1 established in `protocol.RUN_STATES`, and reusing it is the point:

    run states (thinking / acting / awaiting_approval)
      > handoff
        > speaking
          > listening
            > idle

A run in flight outranks the microphone, so hearing a background word cannot make the orb claim the
assistant stopped working. Handoff outranks speech because "your turn" is a request the user must
act on, and a spoken sentence finishing must not hide it.

The budget half is what makes T4.2's "appear within 150 ms of the wake event" testable: `on_event`
records the event instant, and `mark_drawn` - called by whoever actually produced a frame - records
the other end. A test can feed fake events through the real code path and read the number, rather
than trusting a comment.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from ...protocol import RUN_STATES
from . import card as card_model
from .spec import OrbState

# The plan's appear budget.
APPEAR_BUDGET_S = 0.15

# Precedence, highest first, after the run states. `RUN_STATES` supplies the three run states so a
# fourth added to the protocol is picked up here rather than needing a second list kept in sync.
_ORDER: tuple[str, ...] = ("handoff", "speaking", "listening")


def precedence(flags: dict[str, object]) -> OrbState:
    """The orb state from the independent inputs, by the order in the module docstring.

    A fault outranks everything, including a run in flight: if the last thing that happened was an
    error, showing "thinking" would be a lie about a run that has already failed. A completed run
    outranks the rest for the same reason - it describes what the last run *did*, and a breathing
    idle face would say "nothing happened" about something that just did. A run in flight then wins
    over the rest, because it is the only group that describes work in progress.
    """
    if flags.get("error"):
        return "error"
    if flags.get("success"):
        return "success"
    run = flags.get("run")
    if isinstance(run, str) and run in RUN_STATES:
        return run  # type: ignore[return-value]
    for name in _ORDER:
        if flags.get(name):
            return name  # type: ignore[return-value]
    return "idle"


@dataclass
class OrbController:
    """The current orb state and the inputs that drive it.

    One object, mutated by `on_event`, read by the window once per frame. Nothing here draws, so the
    whole thing is testable without a display.
    """

    state: OrbState = "hidden"
    level: float = 0.0
    step: tuple[int, int] | None = None
    label: str = ""
    # The approval being waited on, or None. Held as the card rather than as the raw message so the
    # renderer draws what the decision is about, and so nothing downstream can rewrite the arguments
    # between the request arriving and the person answering it.
    pending: card_model.ApprovalCard | None = None

    # The budget: when the wake arrived, and how long until the first drawable frame. Recorded rather
    # than asserted, so the number is available to the HUD and to a test even when it is over budget.
    wake_at: float | None = None
    first_frame_at: float | None = None
    _clock: object = field(default=time.monotonic)

    # Inputs, one flag per thing that can be true independently.
    _run: str = ""          # "", "thinking", "acting", "awaiting_approval"
    _speaking: bool = False
    _listening: bool = False
    _handoff: bool = False
    # A fault, held until something new happens. `spec.LOOKS` draws an `error` face and
    # `window.visible_for` is willing to show it, but neither can matter unless this state machine
    # can reach that state - which, before this flag existed, it could not: the `error` branch below
    # only cleared `_run`, so the orb fell back to `idle` and reported nothing was wrong.
    _error: bool = False
    # The run finished successfully. `spec.LOOKS` draws a `success` face with a check glyph and the
    # label DONE, and `visible_for` would show it - but before this flag existed nothing could ever
    # select it: `precedence` had no branch for it and `on_event` never set it, so a run that worked
    # fell straight back to `idle` and the orb said "nothing to report" about a job well done. The
    # same shape as the `_error` flag two lines up, and found the same way: by asking which producer
    # can reach the state the renderer knows how to draw.
    _success: bool = False

    def on_event(self, message: dict) -> OrbState:
        """Handle one server message. Returns the state after handling.

        Unknown messages are ignored rather than raising: the orb is a viewer, and a message type
        added after it shipped must not take the HUD down. That is the opposite of `protocol.msg`,
        which *does* reject undeclared types on the way out - the sender must be strict, the viewer
        must be forgiving.
        """
        kind = message.get("type")
        now = self._now()

        if kind == "voice.session":
            state = message.get("state")
            if state == "listening":
                self._listening = True
                self._error = False
                self._success = False
                self._arm(now)
            elif state in ("ended", "final"):
                self._listening = False
                self.level = 0.0
            elif state == "handoff":
                # A session that hands over is not still listening for a command.
                self._listening = False
                self._handoff = True
                self._arm(now)
        elif kind == "voice.level":
            self.level = _clamp_level(message.get("level"))
        elif kind == "speech.level":
            self.level = _clamp_level(message.get("level"))
            # Any non-zero level means something is being spoken; zero means it stopped. The gateway
            # emits the zero deliberately at the end of a clip.
            self._speaking = self.level > 0.0
        elif kind == "state":
            # The gateway's own run state. `RUN_STATES` is imported, not re-listed, so a state added
            # to the protocol is a compile-time name here rather than a silent miss.
            run = str(message.get("state") or "")
            self._run = run if run in RUN_STATES else ""
            if self._run:
                self._error = False
                self._success = False
                self._arm(now)
        elif kind == "tool.start":
            self._run = "acting"
            self._error = False
            self._success = False
            self.step = (int(message.get("index") or 0), int(message.get("total") or 1))
            self._arm(now)
        elif kind == "tool.end":
            self.step = None
        elif kind == "approval.request":
            self._run = "awaiting_approval"
            # A request for a decision is new activity, and it outranks a fault from an earlier run.
            self._error = False
            self._success = False
            # A request without an id cannot be answered, and it is not ours to invent one for: the
            # orchestrator's `resolve_approval` looks the id up, so a made-up id would be refused on
            # the way back. The run state is still set - the orb should say "waiting for you" even if
            # the card cannot be drawn.
            try:
                self.pending = card_model.from_request(message)
            except ValueError:
                self.pending = None
            self._arm(now)
        elif kind == "approval.resolved":
            self._run = ""
            resolved = str(message.get("approval_id") or "")
            # Only clear the card that was answered. A stale message for an older request must not
            # dismiss the one now on screen.
            if self.pending is not None and (not resolved or resolved == self.pending.approval_id):
                self.pending = None
        elif kind == "notice" and message.get("kind") == "handoff":
            self._handoff = True
            self._arm(now)
        elif kind == "assistant.done":
            # A run that reaches here succeeded - `error` is a separate message and clears this flag
            # on the way past. Setting it is the whole point: without it the orb fell straight back
            # to `idle` after every successful job, so the check-mark face was never drawn.
            self._run = ""
            self._handoff = False
            self._success = True
            self._arm(now)
        elif kind == "ui.focus":
            reason = str(message.get("reason") or "")
            if reason.startswith("window."):
                return self.state
            self._error = False
            self._success = False
            self._arm(now)
        elif kind == "error":
            # The run is over and it did not succeed. Clearing `_run` alone dropped the orb back to
            # `idle`, which says "nothing to report" about a run that has just failed.
            self._run = ""
            self._handoff = False
            self._error = True
            self._success = False
            self._arm(now)

        self.state = self._resolve()
        return self.state

    def mark_drawn(self, at: float | None = None) -> None:
        """Record that a frame was actually produced, which is what the budget measures.

        Deliberately **not** done inside `on_event`. Stamping the frame time there would make the
        budget the gap between two events - always about zero - and the test would pass without a
        pixel ever being drawn. The renderer calls this after `render()` returns; the first call
        after a wake closes the measurement, later calls are ignored.
        """
        if self.state == "hidden" or self.first_frame_at is not None:
            return
        self.first_frame_at = self._now() if at is None else at

    def hide(self) -> None:
        """Return to hidden and forget the budget for the next summon."""
        self.state = "hidden"
        self.pending = None
        self._run = ""
        self._speaking = False
        self._listening = False
        self._handoff = False
        self._error = False
        self._success = False
        self.level = 0.0
        self.step = None
        self.wake_at = None
        self.first_frame_at = None

    def budget_s(self) -> float | None:
        """Seconds from the wake event to the first drawable frame, or None if not yet measured."""
        if self.wake_at is None or self.first_frame_at is None:
            return None
        return self.first_frame_at - self.wake_at

    def within_budget(self) -> bool | None:
        """Whether the last summon met the 150 ms budget. None when nothing has been measured."""
        budget = self.budget_s()
        return None if budget is None else budget <= APPEAR_BUDGET_S

    def _resolve(self) -> OrbState:
        flags = {
            "error": self._error,
            "success": self._success,
            "run": self._run,
            "handoff": self._handoff,
            "speaking": self._speaking,
            "listening": self._listening,
        }
        return precedence(flags)

    def _arm(self, now: float) -> None:
        """Start a new budget measurement, without restarting one already running.

        A wake is followed by a listening event and then a run; only the first of those is the start
        of the appearance, and re-arming on each would make the measured budget the gap between the
        last two events rather than the real one.
        """
        if self.wake_at is None:
            self.wake_at = now
            self.first_frame_at = None

    def _now(self) -> float:
        clock = self._clock
        return float(clock())  # type: ignore[operator]


def _clamp_level(value: object) -> float:
    try:
        return max(0.0, min(1.0, float(value)))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0.0
