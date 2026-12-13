"""Push-to-talk: hold a key, speak, release, and the utterance is sent (T7.1).

**Why this is not an extension of `hotkeys.py`.** `RegisterHotKey` - what the summon and kill
shortcuts use - reports a *press* and nothing else. It cannot express "held" or "released", so it
cannot express hold-to-talk: the listener would open on press and never know when to stop, and the
only workarounds are a fixed timer (which cuts long commands off) or a second press (which is the
dictation-app pattern `wake_keys` already implements, not this one). Push-to-talk therefore needs
the key's *state*, which means polling `GetAsyncKeyState` rather than waiting for an event.

**Why the decision logic lives in a pure class.** The part that can be wrong - did the chord go
down, is it still down, should this release count as an utterance or as a mistaken tap - is worth
testing properly, and testing it through a polled keyboard is not possible. `PushToTalk` takes key
states and returns actions; `KeyStatePoller` supplies the states. The platform code is the half
that cannot be unit-tested, so it is kept as small as possible.

**Why a minimum hold.** A tap of the chord is not an utterance, and treating one as an utterance
sends a fraction of a second of room noise to the recogniser, which will sometimes return words.
Anything shorter than `min_hold_s` is discarded, and the caller is told why rather than left with
a mystery empty transcription.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

log = logging.getLogger(__name__)

# The states a caller cares about. `started` opens the microphone, `finished` closes it and hands
# the audio to the recogniser, `too_short` closes it and drops the audio.
Action = Literal["started", "finished", "too_short"]

# How long a hold must last to count. Below this, a human is tapping the chord by accident or
# testing whether it is bound; above it, they mean to speak. 250 ms is short enough that a quick
# "mute" still registers and long enough that a stray keypress does not.
MIN_HOLD_S = 0.25


@dataclass(frozen=True)
class Transition:
    """What one poll of the key state means, and how long the hold had been running."""

    action: Action
    held_s: float = 0.0


class PushToTalk:
    """Turns a stream of "is the chord down?" samples into start/finish actions.

    Fed by `KeyStatePoller` in production and directly by tests. Deliberately has no clock: the
    caller passes `now`, so a test can simulate a two-second hold in a microsecond and the
    production path has one time source rather than two that can disagree.
    """

    def __init__(self, min_hold_s: float = MIN_HOLD_S) -> None:
        if min_hold_s < 0:
            raise ValueError("min_hold_s cannot be negative")
        self.min_hold_s = min_hold_s
        self._down_at: float | None = None

    @property
    def held(self) -> bool:
        """Whether a qualifying hold is currently open (the microphone should be recording)."""
        return self._down_at is not None

    def held_for(self, now: float) -> float:
        """How long the current hold has been running, or 0.0 when nothing is held."""
        return 0.0 if self._down_at is None else max(0.0, now - self._down_at)

    def poll(self, down: bool, now: float) -> Transition | None:
        """One sample. Returns a Transition on a state change, None while nothing changes.

        Returning None for "still held" matters: the caller runs this at poll rate (about 20 Hz),
        and a transition per sample would open the microphone twenty times a second.
        """
        if down and self._down_at is None:
            self._down_at = now
            return Transition("started")
        if not down and self._down_at is not None:
            held = max(0.0, now - self._down_at)
            self._down_at = None
            if held < self.min_hold_s:
                return Transition("too_short", held)
            return Transition("finished", held)
        return None

    def reset(self) -> None:
        """Forget any open hold. Used when the setting is switched off mid-hold.

        Without this, turning push-to-talk off while the key is held would leave `_down_at` set,
        and the next press after switching it back on would be measured from the old timestamp -
        reporting a hold of minutes and sending whatever the microphone heard in between.
        """
        self._down_at = None


def chord_matches(keys: frozenset[str], chord: frozenset[str]) -> bool:
    """Whether every key of `chord` is currently down.

    A superset is accepted on purpose: pressing ctrl+shift+space while the chord is ctrl+space
    should start listening, not be ignored because an extra modifier happened to be held. The
    reverse - the chord being a superset of what is down - is a normal not-yet-pressed state.
    """
    return bool(chord) and chord <= keys


class KeyStatePoller(threading.Thread):
    """Polls a key chord's state and drives a `PushToTalk`.

    Windows only, for the same reason the rest of this class exists: there is no portable way to
    ask "is this key down right now" that does not require a window, Accessibility permission, or
    a display server. On other platforms `available()` reports false and the caller leaves the
    push-to-talk setting off rather than appearing to work and doing nothing.
    """

    POLL_S = 0.05  # 20 Hz: imperceptible latency for a human, negligible CPU

    def __init__(self, chord: frozenset[str], on_action: Callable[[Transition], None],
                 min_hold_s: float = MIN_HOLD_S) -> None:
        super().__init__(name="dracula-ptt", daemon=True)
        from . import keystate  # local: keystate reaches into ctypes and is platform-specific

        self._keystate = keystate
        self._codes = keystate.codes_for(chord)
        self._machine = PushToTalk(min_hold_s)
        self._on_action = on_action
        self._stop = threading.Event()

    def run(self) -> None:
        from time import monotonic

        while not self._stop.is_set():
            try:
                down = self._keystate.all_down(self._codes)
                transition = self._machine.poll(down, monotonic())
                if transition is not None:
                    self._on_action(transition)
            except Exception:
                # A polling failure must not kill the thread silently: the user would hold the
                # key and nothing would happen, with no log line to explain it.
                log.exception("push-to-talk poll failed")
                return
            self._stop.wait(self.POLL_S)

    def stop(self) -> None:
        self._stop.set()
        self._machine.reset()
