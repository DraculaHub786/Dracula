"""The orb's window and its wiring to the gateway (T4.4).

What can be proved without a display is proved here. What cannot - that the window appears on a real
screen with the right pixels, and that showing it does not steal focus from the app the user is
typing into - was measured against the live window with `PrintWindow` and recorded in `STATUS.md`,
because a test that fakes a web view would only prove the fake works.

One gap that measurement found is pinned here: the window could draw an `error` face that the state
machine could never select, so the orb reported "idle" about a run that had just failed.
"""

from __future__ import annotations

import asyncio

import pytest

from dracula import __main__ as entry
from dracula.dracula.orb import window
from dracula.gateway import Hub
from dracula.store import Store


class Screen:
    """Shaped like pywebview's `Screen`: x/y is the monitor's top-left, not zero."""

    def __init__(self, x: int = 0, y: int = 0, width: int = 1536, height: int = 864) -> None:
        self.x, self.y, self.width, self.height = x, y, width, height


class FakeWindow:
    """Records what the host asked for. The only honest way to test the wiring without a web view."""

    def __init__(self) -> None:
        self.frames: list[tuple[str, float]] = []
        self.moved: list[tuple[int, int]] = []
        self.cards: list[str] = []

    def render(self, state, *, level=0.0, step=None, reduced_motion=False, t=0.0) -> None:
        self.frames.append((state, level))

    def render_card(self, approval) -> None:
        self.cards.append(approval.approval_id)

    def reposition(self, screen) -> None:
        self.moved.append((screen.x, screen.y))


# -- placement -------------------------------------------------------------------------------------


def test_the_window_goes_to_the_bottom_right_and_inside_the_margin():
    """Placed by the window's real width, not the orb's.

    The window is `MIN_WIDTH_PX` wide even when the orb is narrower, so `x` uses that. Using the orb
    size here is what hung the orb off the right edge of a 1920-wide screen.
    """
    x, y = window.origin(None, Screen())
    width, height = window.MIN_WIDTH_PX, window.scaled_size(1.0, "listening")
    assert x == 1536 - width - 24
    assert y == 864 - height - 24
    assert x + width <= 1536 - 24, "the whole window, not just the orb, must be inside the margin"


def test_the_known_window_size_overrides_the_estimate():
    """`reposition` passes the measured size; `origin` must honour it."""
    x, _ = window.origin(None, Screen(width=1920, height=1080), size=(300, 68))
    assert x == 1920 - 300 - 24


@pytest.mark.parametrize("saved", [(99_999, 99_999), (-5_000, -5_000)])
def test_a_remembered_point_off_the_screen_is_pulled_back_on(saved):
    """The bug this prevents: an orb dragged to a monitor that is later unplugged, never seen again."""
    x, y = window.origin(saved, Screen())
    assert 0 <= x <= 1536 and 0 <= y <= 864


def test_a_second_monitor_to_the_left_has_a_negative_origin():
    """A monitor at x=-1920 must place the orb in negative coordinates, not clamp it to the primary."""
    rect = window.screen_rect(Screen(x=-1920, y=0, width=1920, height=1080))
    assert rect.left == -1920 and rect.right == 0


def test_no_screen_yet_is_refused_rather_than_guessed():
    """Before `webview.start` there is no geometry; a guess places the orb somewhere arbitrary."""
    with pytest.raises(ValueError):
        window.origin(None, None)


def test_a_screen_too_small_for_the_margins_still_gets_a_visible_orb():
    x, y = window.origin(None, Screen(width=60, height=60))
    assert 0 <= x < 60 and 0 <= y < 60


def test_the_orb_is_placed_smaller_than_pywebviews_default_minimum_size():
    """Regression: pywebview defaults `min_size` to (200, 100), so an 84 px orb became 200x200.

    Measured, not assumed: the live capture came back 200 px wide and the window had been pushed off
    the bottom-right corner of a 1920x1080 screen. `create` therefore passes `min_size` explicitly,
    and this test pins the arithmetic that makes the default wrong in the first place.
    """
    side = window.scaled_size(1.0, "listening")
    assert side < 200, "the orb is small enough that pywebview's 200 px default would inflate it"
    placed = window.origin(None, Screen(width=1920, height=1080))
    assert placed[0] + 200 > 1920, "a 200 px window at this position would hang off the screen"


# -- visibility ------------------------------------------------------------------------------------


def test_only_hidden_is_not_shown():
    shown = ("idle", "listening", "thinking", "acting", "speaking", "awaiting_approval", "handoff",
             "success", "error")
    assert all(window.visible_for(s) for s in shown)
    assert not window.visible_for("hidden")


def test_a_png_becomes_a_data_url_the_web_view_accepts():
    url = window.data_url(b"\x89PNG\r\n")
    assert url.startswith("data:image/png;base64,")
    assert url.isascii()


def test_the_page_exposes_the_entry_points_the_host_calls():
    html = window.page()
    for name in ("window.setFrame", "window.clearFrame", "window.ready"):
        assert name in html
    # The page paints the colour key, not `transparent`: measured, `transparent=True` does not make
    # the Win32 window see-through (see test_orb_transparency.py).
    assert window.TRANSPARENCY_KEY_RGB in html


# -- click-through (DEC-011) -----------------------------------------------------------------------


class FakeNative:
    def __init__(self, hwnd: int = 4242) -> None:
        self.handle = hwnd

    @property
    def Handle(self):
        handle = self.handle
        return type("H", (), {"ToInt32": lambda _self: handle})()


class FakeUser32:
    """A window style register the click-through calls can set and clear."""

    def __init__(self, style: int = 0) -> None:
        self.style = style

    def GetWindowLongPtrW(self, _hwnd, _index):
        return self.style

    def SetWindowLongPtrW(self, _hwnd, _index, value):
        self.style = value


def test_click_through_sets_the_transparent_style_bit(monkeypatch):
    import ctypes

    fake = FakeUser32(window.WS_EX_LAYERED)
    monkeypatch.setattr(window.sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "windll", type("W", (), {"user32": fake}), raising=False)

    assert window.set_click_through(4242, True)
    assert fake.style & window.WS_EX_TRANSPARENT
    assert fake.style & window.WS_EX_LAYERED, "must preserve the bits it did not mean to change"


def test_click_through_can_be_cleared_again(monkeypatch):
    import ctypes

    fake = FakeUser32(window.WS_EX_LAYERED | window.WS_EX_TRANSPARENT)
    monkeypatch.setattr(window.sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "windll", type("W", (), {"user32": fake}), raising=False)

    assert window.set_click_through(4242, False)
    assert not fake.style & window.WS_EX_TRANSPARENT


def test_the_orb_is_click_through_and_the_card_is_not(monkeypatch):
    """The whole point: the orb must not block the desktop, the card must receive the click.

    Asserting only the style helper would let the decision be made in the wrong place and never
    reach the window. This drives the real `render` and `render_card` on a fake window.
    """
    calls: list[bool] = []

    class NativeWindow(FakeWindow):
        native = FakeNative()

        def set_click_through(self, enabled: bool) -> bool:
            calls.append(enabled)
            return True

        def resize(self, _width, _height) -> None:
            pass

        def evaluate_js(self, _script) -> None:
            pass

        def show(self) -> None:
            pass

    fake = NativeWindow()
    orb = window.OrbWindow("Dracula")
    orb.window = fake
    orb.available = True
    monkeypatch.setattr(window, "data_url", lambda png: "data:,")
    monkeypatch.setattr(orb, "_frame", lambda *a, **k: b"")
    # Both render paths ask *the orb* to set the style; the orb delegates to the native window.
    # Recording the orb's own method is the contract being tested - replacing `render_card` would
    # have tested nothing.
    monkeypatch.setattr(orb, "set_click_through", lambda enabled: calls.append(enabled) or True)
    orb.render("idle")
    orb.render_card(_approval_card())

    assert calls == [True, False], "the orb must be click-through and the card must not be"


def test_click_through_is_inert_off_windows(monkeypatch):
    monkeypatch.setattr(window.sys, "platform", "linux")
    assert not window.set_click_through(4242, True)


# -- the host loop ---------------------------------------------------------------------------------


def test_a_hidden_start_draws_one_transparent_frame_and_moves_the_window(monkeypatch):
    monkeypatch.setattr(window, "primary_screen", Screen)
    fake = FakeWindow()
    host = window.OrbHost(fake)
    host.run_forever(max_seconds=0.05)
    assert fake.frames[0][0] == "hidden"
    assert fake.moved == [(0, 0)]


def test_a_listening_event_reaches_the_window_with_its_level():
    fake = FakeWindow()
    host = window.OrbHost(fake)
    host.on_event({"type": "voice.session", "state": "listening"})
    host.on_event({"type": "voice.level", "level": 0.42})
    host.tick()
    assert fake.frames[-1] == ("listening", 0.42)


def test_an_unchanged_state_is_not_redrawn_every_frame():
    """At 60 fps a redraw per tick would re-encode a PNG 60 times a second for nothing."""
    fake = FakeWindow()
    host = window.OrbHost(fake)
    host.tick(force=True)
    drawn = len(fake.frames)
    for _ in range(10):
        host.tick()
    assert len(fake.frames) == drawn


def test_summoning_shows_idle_without_claiming_the_microphone_is_open():
    fake = FakeWindow()
    host = window.OrbHost(fake)
    host.appear()
    host.tick()
    assert host.controller.state == "idle"
    assert fake.frames[-1][0] == "idle"


def test_appearing_writes_no_frame_by_itself():
    """`appear` runs on the hotkey thread; drawing there would have two threads on one window."""
    fake = FakeWindow()
    host = window.OrbHost(fake)
    host.tick(force=True)
    drawn = len(fake.frames)
    host.appear()
    assert len(fake.frames) == drawn
    host.tick()
    assert len(fake.frames) == drawn + 1


def test_dismissing_returns_to_hidden():
    fake = FakeWindow()
    host = window.OrbHost(fake)
    host.appear()
    host.tick()
    host.dismiss()
    host.tick()
    assert fake.frames[-1][0] == "hidden"


# -- the gateway wiring ----------------------------------------------------------------------------


def test_the_orb_observer_is_called_even_with_no_hud_open():
    """The normal case for a background assistant: no browser tab, but the orb must still work.

    This is the wiring test. `Hub.broadcast` returns early when no client is connected, so an
    observer called after that return would silently never fire - the failure T1.7 shipped once.
    """
    hub = Hub("t" * 32, store=Store(":memory:"))
    seen: list[dict] = []
    hub.on_message = seen.append
    hub.clients.clear()

    asyncio.run(hub.broadcast({"type": "voice.session", "state": "listening", "text": ""}))
    assert seen and seen[0]["state"] == "listening"


def test_a_broken_observer_does_not_stop_a_broadcast():
    hub = Hub("t" * 32, store=Store(":memory:"))

    def explode(_message: dict) -> None:
        raise RuntimeError("the orb window is gone")

    hub.on_message = explode
    asyncio.run(hub.broadcast({"type": "notice", "level": "info", "message": "hi"}))  # must not raise


# -- the approval card reaching the screen ----------------------------------------------------------


def _approval(approval_id: str = "a1") -> dict:
    return {
        "type": "approval.request",
        "approval_id": approval_id,
        "tool": "files_write",
        "summary": "Create the file",
        "args": {"path": "notes.txt"},
        "tier": 2,
        "reason": "needs approval",
    }


def _approval_card():
    from dracula.dracula.orb.card import from_request

    return from_request(_approval())


def test_a_pending_approval_is_drawn_as_a_card_not_as_an_orb():
    """The regression this test exists for: `render_card` had **no production caller at all**.

    The card was drawn by `test_approval_card.py` and by `scripts/card_states.py`, so every card
    check passed while the running app showed a 56 px orb instead of the decision a person was
    being asked to make. Asserting the *wiring* is the only thing that catches that: the renderer
    was never the broken part.
    """
    fake = FakeWindow()
    host = window.OrbHost(fake)
    host.on_event(_approval())

    host.tick()

    assert fake.cards == ["a1"], "a pending approval must reach render_card"
    assert fake.frames == [], "the orb must not be drawn in place of the card"


def test_a_card_is_drawn_once_rather_than_every_frame():
    """A card repainted 60 times a second is a flicker and a wasted PNG encode per frame."""
    fake = FakeWindow()
    host = window.OrbHost(fake)
    host.on_event(_approval())

    host.tick()
    host.tick()
    host.tick()

    assert fake.cards == ["a1"]


def test_a_second_approval_is_drawn_after_the_first():
    """Two questions in one run are two cards. Comparing by id rather than `is not None` matters."""
    fake = FakeWindow()
    host = window.OrbHost(fake)
    host.on_event(_approval("a1"))
    host.tick()

    host.on_event({"type": "approval.resolved", "approval_id": "a1"})
    host.on_event(_approval("a2"))
    host.tick()

    assert fake.cards == ["a1", "a2"]


def test_answering_the_approval_redraws_the_orb_at_once():
    """The window was resized to the card, so the orb must be drawn again in the orb's own size.

    Without this the next state (a `success` or an `error` face) would be squeezed into a rectangle
    the shape of a question that has already been answered.
    """
    fake = FakeWindow()
    host = window.OrbHost(fake)
    host.on_event(_approval())
    host.tick()
    assert fake.cards == ["a1"] and fake.frames == []

    host.on_event({"type": "approval.resolved", "approval_id": "a1"})
    host.tick()

    assert fake.frames, "the orb must be drawn again once the card is answered"


def test_a_failed_run_shows_the_error_face_rather_than_idle():
    """Regression, found by capturing the live window: `error` was unreachable.

    `spec.LOOKS` draws it and `visible_for` would show it, but `on_event` handled `kind == "error"`
    by clearing `_run` alone, so the orb fell back to `idle` - "nothing to report" about a run that
    had just failed.
    """
    fake = FakeWindow()
    host = window.OrbHost(fake)
    host.appear()
    host.on_event({"type": "state", "state": "thinking"})
    host.on_event({"type": "error", "message": "the tool crashed"})
    assert host.controller.state == "error"
    host.tick()
    assert fake.frames[-1][0] == "error"


def test_an_error_outranks_a_run_still_in_flight():
    """A fault is about the run that just ended, so a stale run flag must not mask it."""
    fake = FakeWindow()
    host = window.OrbHost(fake)
    host.on_event({"type": "state", "state": "thinking"})
    host.on_event({"type": "error", "message": "boom"})
    assert host.controller.state == "error"


def test_new_activity_clears_the_error_face():
    """An error is not sticky forever: the next real thing that happens replaces it."""
    fake = FakeWindow()
    host = window.OrbHost(fake)
    host.on_event({"type": "error", "message": "boom"})
    assert host.controller.state == "error"
    host.on_event({"type": "voice.session", "state": "listening"})
    assert host.controller.state == "listening"


def test_a_successful_run_shows_the_check_mark_rather_than_idle():
    """Regression: `success` was unreachable, so a run that worked said "nothing happened".

    `spec.LOOKS` draws a `success` face - a check glyph and the label DONE - and `visible_for` would
    have shown it. But `precedence` had no branch for it and `on_event` never set a flag, so
    `assistant.done` cleared the run and the orb fell back to breathing `idle`. The same defect as
    `error` had, found the same way: by asking which producer can reach the state the renderer knows
    how to draw.
    """
    fake = FakeWindow()
    host = window.OrbHost(fake)
    host.on_event({"type": "state", "state": "thinking"})
    host.on_event({"type": "assistant.done"})

    assert host.controller.state == "success"
    host.tick()
    assert fake.frames[-1][0] == "success"


def test_a_failure_after_a_success_shows_the_failure_not_the_check_mark():
    """Success must not be sticky: it describes one run, not the assistant's mood."""
    fake = FakeWindow()
    host = window.OrbHost(fake)
    host.on_event({"type": "assistant.done"})
    assert host.controller.state == "success"

    host.on_event({"type": "error", "message": "the next run failed"})
    assert host.controller.state == "error"


def test_new_activity_clears_the_success_face():
    """A stale check mark must not survive into the next run."""
    fake = FakeWindow()
    host = window.OrbHost(fake)
    host.on_event({"type": "assistant.done"})
    assert host.controller.state == "success"

    host.on_event({"type": "state", "state": "thinking"})
    assert host.controller.state == "thinking"


def test_dismissing_clears_a_success_so_the_next_summon_is_clean():
    fake = FakeWindow()
    host = window.OrbHost(fake)
    host.on_event({"type": "assistant.done"})
    host.dismiss()
    host.appear()
    host.tick()
    assert host.controller.state == "idle"


def test_dismissing_clears_an_error_so_the_next_summon_is_clean():
    fake = FakeWindow()
    host = window.OrbHost(fake)
    host.on_event({"type": "error", "message": "boom"})
    host.dismiss()
    host.appear()
    host.tick()
    assert host.controller.state == "idle"


# -- the orb leaves the screen again ---------------------------------------------------------------


class Clock:
    """A clock a test can move, so the 8 s rule is proved without an 8 s sleep.

    `OrbHost` takes its clock from `time.monotonic` in the app and never overrides it, so nothing
    about production timing is faked here - only the test's view of it.
    """

    def __init__(self, at: float = 1000.0) -> None:
        self.at = at

    def __call__(self) -> float:
        return self.at

    def advance(self, seconds: float) -> None:
        self.at += seconds


def _host_at(clock: Clock) -> tuple[window.OrbHost, FakeWindow]:
    fake = FakeWindow()
    host = window.OrbHost(fake)
    host._clock = clock
    return host, fake


def test_a_finished_orb_leaves_the_screen_after_eight_seconds_of_quiet():
    """Regression: `OrbHost.dismiss` had **no caller**, so the orb never went away by itself.

    The plan's follow-up window is explicit - it scales away after 8 s of inactivity. Nothing
    implemented that, so summoning the orb put a permanent widget over whatever the user was doing,
    dismissable only by a hotkey nobody had told them about.
    """
    clock = Clock()
    host, fake = _host_at(clock)
    host.appear()
    host.tick()
    assert fake.frames[-1][0] == "idle"

    clock.advance(window.IDLE_DISMISS_S + 0.1)
    host.tick()

    assert host.controller.state == "hidden"


def test_the_dismissed_orb_is_actually_drawn_as_hidden():
    """Changing the state is not enough: the window must be told, or the orb stays on screen."""
    clock = Clock()
    host, fake = _host_at(clock)
    host.appear()
    host.tick()

    clock.advance(window.IDLE_DISMISS_S + 0.1)
    host.tick()

    assert fake.frames[-1][0] == "hidden", "the window must be told to stop drawing the orb"


def test_the_orb_stays_before_the_eight_seconds_are_up():
    """The rule is a timeout, not an immediate hide: 7.9 s of quiet must still show the orb."""
    clock = Clock()
    host, _ = _host_at(clock)
    host.appear()
    host.tick()

    clock.advance(window.IDLE_DISMISS_S - 0.1)
    host.tick()

    assert host.controller.state == "idle"


def test_the_quiet_timer_restarts_when_a_new_dismissable_state_appears():
    """8 s of quiet, not 8 s since the summon. A second face earns its own 8 s.

    Both states here must be dismissable, or the test proves nothing: an earlier version used
    `thinking`, which is *never* dismissed, and failed - correctly. `error` is chosen because it is
    the state where an 8 s timeout is most useful: the user has seen the failure and the orb should
    get out of the way.
    """
    clock = Clock()
    host, _ = _host_at(clock)
    host.appear()
    host.tick()

    clock.advance(6.0)
    host.on_event({"type": "error", "message": "boom"})
    host.tick()
    clock.advance(6.0)  # 12 s since the summon, but only 6 s of `error`
    host.tick()
    assert host.controller.state == "error"

    clock.advance(3.0)  # 9 s of quiet error
    host.tick()
    assert host.controller.state == "hidden"


@pytest.mark.parametrize("event,expected", [
    ({"type": "voice.session", "state": "listening"}, "listening"),
    ({"type": "state", "state": "thinking"}, "thinking"),
    ({"type": "tool.start", "index": 0, "total": 2}, "acting"),
    ({"type": "voice.session", "state": "handoff"}, "handoff"),
    ({"type": "notice", "kind": "handoff"}, "handoff"),
])
def test_work_in_progress_and_a_request_for_the_user_are_never_dismissed(event, expected):
    """Only an orb with nothing left to say may leave.

    `handoff` is the important one: it means "your turn", and hiding it after 8 s would take the
    prompt away from the person it is addressed to. The working states are the same argument - a
    thinking or listening orb that vanished mid-task would look like a crash.
    """
    clock = Clock()
    host, _ = _host_at(clock)
    host.on_event(event)
    host.tick()

    clock.advance(window.IDLE_DISMISS_S * 10)
    host.tick()

    assert host.controller.state == expected


def test_an_approval_is_never_dismissed_however_long_the_person_takes():
    """The one that matters most: a decision left unanswered must stay on screen.

    Dismissing it would clear `pending` (`OrbController.hide` does) and take away both the question
    and the arguments it was asking about, while the run waited for an answer forever.
    """
    clock = Clock()
    host, fake = _host_at(clock)
    host.on_event(_approval())
    host.tick()

    clock.advance(window.IDLE_DISMISS_S * 100)
    host.tick()

    assert host.controller.state == "awaiting_approval"
    assert host.controller.pending is not None
    assert fake.cards == ["a1"], "the card must not be redrawn or replaced"


def test_a_hidden_orb_does_not_dismiss_itself_repeatedly():
    """`hidden` is not in `DISMISSABLE`, so the rule is inert once it has fired."""
    clock = Clock()
    host, fake = _host_at(clock)
    host.appear()
    host.tick()
    clock.advance(window.IDLE_DISMISS_S + 0.1)
    host.tick()
    drawn = len(fake.frames)

    clock.advance(window.IDLE_DISMISS_S * 5)
    host.tick()

    assert len(fake.frames) == drawn, "a hidden orb has nothing left to dismiss"


# -- the summon path reaches the orb ---------------------------------------------------------------


def _recorder(calls: list[str], name: str):
    def step() -> None:
        calls.append(name)
    return step


def test_a_summon_brings_the_hud_forward_and_shows_the_orb():
    """**The regression.** `hub.summon` was bound straight to `bring_forward`.

    So hearing the wake word - the gesture the whole orb exists for - raised the HUD and left the
    orb hidden. Only the global hotkey ever called `OrbHost.appear`, and no orb test could see it
    because every one of them drives `OrbHost` directly instead of the path a user takes. The broken
    thing was a binding in the entry point, which is why the seam here is a module-level function.
    """
    calls: list[str] = []

    entry.summon_actions(bring_forward=_recorder(calls, "hud"),
                         show_orb=_recorder(calls, "orb"))()

    assert calls == ["hud", "orb"], "a summon must do both, not just raise the HUD"


def test_a_summon_with_no_orb_window_still_brings_the_hud_forward():
    """`--no-window` has no orb, and the orb window may have failed to create.

    A missing half must not stop the other: an assistant that refuses to come forward because a
    garnish failed to draw is worse than one with no orb.
    """
    calls: list[str] = []

    entry.summon_actions(bring_forward=_recorder(calls, "hud"), show_orb=None)()

    assert calls == ["hud"]


def test_a_summon_with_no_hud_window_still_shows_the_orb():
    """The reverse case: the HUD window is gone, but the orb must still appear."""
    calls: list[str] = []

    entry.summon_actions(bring_forward=None, show_orb=_recorder(calls, "orb"))()

    assert calls == ["orb"]


def test_a_summon_with_nothing_available_is_silent():
    """Both halves missing is a real state - `--no-window` in development. It must not raise."""
    entry.summon_actions(bring_forward=None, show_orb=None)()


def test_a_failing_half_is_not_swallowed():
    """An exception propagates rather than being hidden.

    Swallowing is tempting and wrong here: `bring_forward` already logs and contains its own
    failures, so an exception reaching this point is a bug - and hiding it would recreate exactly
    the class of problem these tests exist for: something not happening, quietly.
    """
    def explode() -> None:
        raise RuntimeError("the window manager refused")

    with pytest.raises(RuntimeError):
        entry.summon_actions(bring_forward=explode, show_orb=None)()
