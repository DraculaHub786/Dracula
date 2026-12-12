"""Drive the real orb window through every state, for a person to watch (T4.5).

T4.5 is "Stage 4 end to end, **watched by a person**". No test can satisfy it: the pixels have been
captured and measured with `PrintWindow`, and the wiring is asserted, but nobody has yet seen the
orb appear over their own desktop and react. This script makes that check take two minutes instead
of an investigation.

    uv run python scripts/orb_live_check.py

It builds the **real** `OrbWindow` and `OrbHost` - not a fake, not a rendering - starts a real
pywebview loop, and runs actual frames while walking the states on a timer, printing what to look
for before each one. The person watching is the assertion; this only removes the setup.

Three things it asks about that a capture cannot answer:

* **Transparency.** Whether the space around the orb is genuinely see-through *on this desktop* is
  the one question a captured frame cannot settle - the capture sees the key colour, the eye sees
  the wallpaper.
* **Focus.** `Window.show()` takes focus even with `focus=False` (measured). The check asks the
  person to start typing first, so they can feel whether it is stolen.
* **The three faces that were unreachable** - `success`, `error` and the 8 s dismissal. They are
  called out by name in the output, because a plain circle there means a fix did not take.

Exit code is 0 when the person confirms everything, 1 when they report a problem, so the result can
be recorded in STATUS.md honestly rather than as a claim.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from dracula.dracula.orb import window as orb_module
from dracula.dracula.orb.window import FRAME_INTERVAL_S, OrbHost, OrbWindow

# Each step: the state label, the messages that produce it, what the person should see, and how long
# to hold it. The durations are generous on purpose - this is a check for a human eye, not a
# benchmark, and an orb that changes while somebody is still reading the instructions is useless.
STEPS: list[tuple[str, list[dict], str, float]] = [
    ("idle", [],
     ("A black circle with a thin white border, bottom-right. Around it must be YOUR WALLPAPER - "
      "not a green or black square."), 4.0),
    ("listening", [{"type": "voice.session", "state": "listening"},
                   {"type": "voice.level", "level": 0.7}],
     "The orb grows. An outer ring pulses with the level. Still no coloured box behind it.", 4.0),
    ("thinking", [{"type": "state", "state": "thinking"}],
     "A bright arc orbits the border.", 4.0),
    ("acting", [{"type": "tool.start", "index": 1, "total": 3}],
     "The arc slows and a step counter '1/3' appears inside the orb.", 4.0),
    ("speaking", [{"type": "state", "state": "idle"}, {"type": "speech.level", "level": 0.8}],
     "Concentric ripples move outward from the centre.", 4.0),
    ("handoff", [{"type": "voice.session", "state": "handoff"}],
     "A slow pulse and a 'your turn' label.", 4.0),
    ("success", [{"type": "assistant.done"}],
     ("A soft pulse and a CHECK MARK. This face was unreachable until this week - a plain "
      "breathing circle here means the fix did not take."), 4.0),
    ("error", [{"type": "error", "message": "live check"}],
     "A short horizontal shake and a CROSS. Also unreachable until this week.", 4.0),
]

# The events that return the controller to a quiet, dismissable state. **Load-bearing, and the reason
# this exists as a named constant.** The controller clears `_speaking` only when a zero `speech.level`
# arrives, and `_listening` only on a session `ended`/`final` - both are emitted by the gateway at the
# end of the real thing. A sequence that sets those flags and never ends them leaves the orb on
# `speaking`, which is deliberately **not** dismissable, so the dismissal check below would fail on
# the script's own stimulus and tell the person the app was broken. Found by tracing the controller's
# flags before anyone ran it. `tests/dracula/test_orb_live_check.py` replays this exact list through
# the real controller, so the mistake cannot come back.
#
# A fault is the awkward one. `_error` outranks everything and a plain `state: idle` does **not**
# clear it - only real activity does (`voice.session listening`, a run state, `tool.start`,
# `approval.request`). So digging out of the `error` step takes a run starting and stopping, which is
# what the `thinking` entry is for. Measured, not assumed: with only the first two events the orb
# stayed on the error face and the dismissal step failed on its own stimulus.
QUIET_EVENTS: list[dict] = [
    {"type": "speech.level", "level": 0.0},
    {"type": "voice.session", "state": "ended"},
    {"type": "state", "state": "thinking"},
    {"type": "state", "state": "idle"},
]

# Held past the 8 s dismissal so the person can watch it leave by itself.
DISMISS_HOLD_S = orb_module.IDLE_DISMISS_S + 4.0

APPROVAL = {
    "type": "approval.request", "approval_id": "live-check", "tool": "files_write",
    "summary": "Create the file notes.txt", "args": {"path": "notes.txt"}, "tier": 2,
    "reason": "This always needs your approval",
}


def _ask(question: str) -> bool:
    """Yes/no from the person. Enter alone counts as yes, so the happy path is one keypress."""
    try:
        answer = input(f"{question} [Y/n] ").strip().lower()
    except EOFError:
        return True  # not interactive: do not block a piped run
    return answer in ("", "y", "yes")


def _run_frames(host: OrbHost, seconds: float, *, force_first: bool = False) -> None:
    """Be the frame loop for `seconds`, the way `OrbHost.run_forever` is while the app runs.

    **This is not decoration.** `on_event` and `appear` only record state; `tick` is the only thing
    that draws a frame and the only thing that arms the 8 s dismissal. An earlier version of this
    script set state and then slept, so it would have shown the person a blank window and then
    reported that every state looked wrong - the worst possible outcome for a check that gets run
    once, by a human. Found by reading `run_forever` before handing it over.
    """
    if force_first:
        host.tick(force=True)
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        host.tick()
        time.sleep(FRAME_INTERVAL_S)


def run_sequence(host: OrbHost, *, pause: float) -> int:
    """Walk the states. Runs on the webview's own thread, which is where drawing must happen."""
    problems: list[str] = []

    print("\nLook at the bottom-right of your screen.\n")
    host.appear()
    _run_frames(host, 0.5 * pause, force_first=True)

    for name, events, expect, hold in STEPS:
        print(f"--- {name.upper()} ---")
        print(f"  You should see: {expect}")
        for event in events:
            host.on_event(event)
        _run_frames(host, hold * pause)
        if not _ask(f"  Did {name} look right?"):
            problems.append(name)

    # Quiet the orb the way the gateway really ends things, so the card below is the only thing on
    # screen. Without this the orb is stuck on `error`, which outranks everything.
    for event in QUIET_EVENTS:
        host.on_event(event)

    print("--- APPROVAL CARD ---")
    print("  You should see a 320 px card: the exact action, the path, dark background.")
    print("  Its rounded corners may show a THIN GREEN FRINGE - a known, recorded cost of the")
    print("  colour key (DEC-010), not a new bug. Everything else should be on the card.")
    host.on_event(APPROVAL)
    _run_frames(host, 3.0 * pause)
    if not _ask("  Did the card look right?"):
        problems.append("approval card")

    print("--- CARD ANSWERED ---")
    print("  The orb should return at its normal small size, not a stretched card.")
    host.on_event({"type": "approval.resolved", "approval_id": "live-check"})
    _run_frames(host, 2.0 * pause)
    if not _ask("  Did the orb come back correctly?"):
        problems.append("card answered")

    print(f"--- DISMISSAL ({DISMISS_HOLD_S:.0f} s, please watch) ---")
    print("  The orb is idle. After about 8 s of nothing happening it should shrink away on its")
    print("  own and leave your desktop clean. Nobody should have to press anything.")
    # Quiet it again rather than sending a bare `state: idle`: `approval.resolved` clears the run but
    # touches nothing else, and this way the dismissal provably starts from a state that is allowed
    # to dismiss, whatever the steps above left behind.
    for event in QUIET_EVENTS:
        host.on_event(event)
    # Real frames for the whole wait: `tick` is what notices the 8 s of quiet and hides the window.
    _run_frames(host, DISMISS_HOLD_S * pause)
    went_hidden = host.controller.state == "hidden"
    print(f"  The controller reports: {host.controller.state}")
    if not went_hidden:
        problems.append("dismissal did not fire")
    if not _ask("  Did it disappear by itself?"):
        problems.append("dismissal (looked wrong)")

    print("\n" + "=" * 70)
    if problems:
        print(f"REPORTED: {', '.join(problems)}")
        print("These are real findings. Record them rather than dismissing them.")
    else:
        print("Everything looked right, including the three faces that were unreachable:")
        print("  success, error, and the 8 s dismissal. That is T4.5's manual check.")
    print("=" * 70)
    return 1 if problems else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Watch every orb state in the real window (T4.5)")
    parser.add_argument("--pause", type=float, default=1.0,
                        help="multiply every hold time, for a slower read (default 1.0)")
    parser.add_argument("--dry-run", action="store_true",
                        help="print the walkthrough without opening a window")
    args = parser.parse_args()

    if args.dry_run:
        for name, _events, expect, hold in STEPS:
            print(f"{name:<18} {hold * args.pause:>4.1f}s  {expect[:64]}")
        print(f"{'approval card':<18} {3.0 * args.pause:>4.1f}s  exact action, path, two buttons")
        print(f"{'dismissal':<18} {DISMISS_HOLD_S * args.pause:>4.1f}s  shrinks away on its own")
        return 0

    print("Before this starts: click into a text editor and start typing. The orb must NOT steal")
    print("your focus when it appears. If the cursor jumps, that is a finding.\n")

    try:
        import webview
    except ImportError:
        print("pywebview is not installed, so the real window cannot be opened.", file=sys.stderr)
        return 1

    orb = OrbWindow("Dracula")
    if not orb.create(None):
        print("The orb window could not be created on this machine.", file=sys.stderr)
        return 1
    host = OrbHost(orb)
    outcome = {"code": 1}

    def on_start() -> None:
        # Everything needing the running loop - knowing the screen, drawing - happens here, the same
        # way `OrbHost.run_forever` does it. This is why the sequence cannot be an ordinary script.
        screen = orb_module.primary_screen()
        if screen is not None:
            orb.reposition(screen)
        time.sleep(1.2)  # let the first frame and the transparency key land before anyone looks
        try:
            outcome["code"] = run_sequence(host, pause=args.pause)
        finally:
            try:
                webview.windows[0].destroy()
            except Exception:
                pass  # the check's result matters more than a clean teardown

    webview.start(on_start)
    return outcome["code"]


if __name__ == "__main__":
    raise SystemExit(main())
