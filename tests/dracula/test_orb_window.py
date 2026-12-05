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

from jarvis.dracula.orb import window
from jarvis.gateway import Hub
from jarvis.store import Store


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


# -- the host loop ---------------------------------------------------------------------------------


def test_a_hidden_start_draws_one_transparent_frame_and_moves_the_window():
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


def test_dismissing_clears_an_error_so_the_next_summon_is_clean():
    fake = FakeWindow()
    host = window.OrbHost(fake)
    host.on_event({"type": "error", "message": "boom"})
    host.dismiss()
    host.appear()
    host.tick()
    assert host.controller.state == "idle"
