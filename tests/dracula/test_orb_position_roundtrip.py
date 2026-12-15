"""The orb's position: written, then read back, then obeyed.

`position.py` was fully built and tested - `load`, `clamp`, `default_box`, `moved`, all covered - and
`window.origin` dutifully passed `saved` into `load_box`. The feature still did nothing, because
**nothing ever wrote `orb_position`**: `_saved_orb_position` read it on every start, found `{}`, and
the orb was placed at the default corner as though it had never been moved. `position.moved` had
three passing tests and **no callers**, which is the useful tell for this whole family of defect - a
helper that is tested but never called is usually the missing half of a pair.

These tests close the loop rather than each half: a position written through the real writer, read
back through the real reader, and finally handed to the real placement code. Testing `moved()` alone
is what allowed the gap in the first place.
"""

from __future__ import annotations

import inspect

import pytest

from dracula import __main__ as entry
from dracula.core.orb import position, window
from dracula.gateway import Hub
from dracula.store import Store


class FakePywebviewWindow:
    """Shaped like the parts of `webview.Window` the position code touches."""

    def __init__(self, x: int = 500, y: int = 400, width: int = 118, height: int = 68) -> None:
        self.x, self.y = x, y
        self.width, self.height = width, height
        self.moves: list[tuple[int, int]] = []

    def move(self, x: int, y: int) -> None:
        self.moves.append((x, y))
        self.x, self.y = x, y


class Screen:
    """pywebview reports x/y as the monitor's top-left, which for a left monitor is negative."""

    def __init__(self, x: int = 0, y: int = 0, width: int = 1920, height: int = 1080) -> None:
        self.x, self.y, self.width, self.height = x, y, width, height


def _hub() -> Hub:
    return Hub("t" * 32, store=Store(":memory:"))


# -- the round trip --------------------------------------------------------------------------------


def test_a_position_saved_through_the_writer_is_read_back_by_the_reader():
    """The defect, stated as a test: write one value, read the same one out.

    Every path here is the production one - `_orb_position_writer` is what `__main__` actually gives
    the window, and `_saved_orb_position` is what it actually reads at start-up.
    """
    hub = _hub()
    assert entry._saved_orb_position(hub) is None, "nothing has been saved yet"

    entry._orb_position_writer(hub)(640, 360)

    assert entry._saved_orb_position(hub) == (640, 360)


def test_a_saved_position_is_where_the_orb_is_actually_placed():
    """End to end: store -> reader -> `origin` -> the coordinate the window is moved to."""
    hub = _hub()
    entry._orb_position_writer(hub)(300, 200)

    saved = entry._saved_orb_position(hub)
    placed = window.origin(saved, Screen(), size=(118, 68))

    assert placed == (300, 200), "the orb must start where the user last put it"


def test_the_written_shape_is_the_read_shape():
    """A writer and a reader that disagree about the payload fail silently and always.

    The reader requires `x` and `y` to be `int`; JSON round-trips a float as a float, so a writer that
    stored `640.0` would produce a position the reader silently discards as malformed.
    """
    hub = _hub()
    entry._orb_position_writer(hub)(640.0, 360.0)  # type: ignore[arg-type]

    saved = entry._saved_orb_position(hub)
    assert saved == (640, 360)
    assert all(isinstance(v, int) for v in saved)


def test_a_malformed_saved_value_reads_as_never_moved():
    """Two bad numbers must not stop the window opening - it falls back to the default corner."""
    hub = _hub()
    hub.store.kv("orb_position", {"x": "left", "y": None})

    assert entry._saved_orb_position(hub) is None


def test_a_failing_write_does_not_raise():
    """A database error must not take down the orb; it simply will not be remembered."""
    class Broken:
        def kv(self, *_args, **_kwargs):
            raise RuntimeError("the database is locked")

    entry._orb_position_writer(Broken())(10, 20)  # must not raise


def test_the_entry_point_actually_hands_the_writer_to_the_window():
    """The gap every other test in this file would miss, which is why it is here.

    `_orb_position_writer` works and `_saved_orb_position` works, and the tests above prove both.
    **Deleting the one line in `main()` that gives the writer to the window leaves all of them
    passing and the feature still dead** - which is precisely the shape of the ten defects recorded
    in STATUS.md: a component that is correct, tested, and never connected.

    `main()` builds a server, a tray icon and a web view, so it cannot be called from a test.
    Asserting the wiring in the source is the honest option and there is precedent for it in this
    tree: `test_start_at_login.py` reads its module's source to prove no `HKEY_LOCAL_MACHINE` write
    exists. It is a weaker check than running the line - it proves the assignment is present, not
    that it runs - and it is recorded as such rather than overstated.
    """
    source = inspect.getsource(entry.main) + "\n" + inspect.getsource(entry._run_core)
    assert "orb_window.on_move = _orb_position_writer(hub)" in source, (
        "main() no longer gives the position writer to the orb window, so a moved orb will never "
        "be remembered no matter how well the reader and writer work in isolation"
    )


# -- OrbWindow.remember ----------------------------------------------------------------------------


def _orb(pw: FakePywebviewWindow, saved: tuple[int, int] | None = None) -> tuple[window.OrbWindow, list]:
    orb = window.OrbWindow("Dracula")
    orb.window = pw
    orb.available = True
    orb._saved = saved
    written: list[tuple[int, int]] = []
    orb.on_move = lambda x, y: written.append((x, y))
    return orb, written


def test_remember_reports_a_real_move():
    pw = FakePywebviewWindow(x=500, y=400)
    orb, written = _orb(pw, saved=(100, 100))

    assert orb.remember() == (500, 400)
    assert written == [(500, 400)]


def test_remember_ignores_a_click_that_moved_nothing():
    """A click is a zero-pixel drag. Saving it would overwrite a deliberate position."""
    pw = FakePywebviewWindow(x=500, y=400)
    orb, written = _orb(pw, saved=(500, 400))

    assert orb.remember() is None
    assert written == []


def test_remember_ignores_a_one_pixel_wobble():
    """Some window managers report a 1 px move on a double-click, which is not a drag."""
    pw = FakePywebviewWindow(x=501, y=401)
    orb, written = _orb(pw, saved=(500, 400))

    assert orb.remember() is None
    assert written == []


def test_remember_saves_the_first_position_when_nothing_was_ever_stored():
    """The first move must be kept even though there is no previous point to compare against."""
    pw = FakePywebviewWindow(x=42, y=42)
    orb, written = _orb(pw, saved=None)

    assert orb.remember() == (42, 42)
    assert written == [(42, 42)]


def test_remember_is_inert_without_a_writer():
    """`on_move` is None before `__main__` injects it, and that must not raise."""
    pw = FakePywebviewWindow()
    orb = window.OrbWindow("Dracula")
    orb.window = pw
    orb.available = True

    assert orb.remember() is None


def test_remember_is_inert_without_a_window():
    orb = window.OrbWindow("Dracula")
    orb.on_move = lambda x, y: pytest.fail("must not be called")
    assert orb.remember() is None


def test_a_failing_writer_does_not_raise_out_of_remember():
    pw = FakePywebviewWindow(x=700, y=700)
    orb, _ = _orb(pw, saved=(100, 100))

    def explode(_x: int, _y: int) -> None:
        raise RuntimeError("the disk is full")

    orb.on_move = explode
    assert orb.remember() is None


# -- reset -----------------------------------------------------------------------------------------


def test_reset_returns_the_orb_to_the_default_corner_and_keeps_it():
    """The escape hatch: a remembered position that clamps somewhere useless would otherwise be
    unrecoverable, because dragging is not implemented to move it back."""
    pw = FakePywebviewWindow(x=10, y=10)
    orb, written = _orb(pw, saved=(10, 10))
    screen = Screen()

    moved_to = orb.reset_position(screen)

    expected = position.default_box(window.screen_rect(screen), 118, 68)
    assert moved_to == expected
    assert pw.moves == [expected]
    assert written == [expected], "the reset must be remembered, or it comes back next start"


def test_reset_is_inert_without_a_screen():
    pw = FakePywebviewWindow()
    orb, written = _orb(pw)
    assert orb.reset_position(None) is None
    assert written == []


# -- dragging -------------------------------------------------------------------------------------


def test_a_drag_moves_the_window_by_the_pointers_screen_delta():
    """The delta is from the pointer's screen position, not the moving window.

    A page-relative delta would include the window's own movement, so the orb would accelerate away
    from the cursor. The fake window moves itself on `move`, which is exactly the feedback that
    makes a client-coordinate implementation run away.
    """
    pw = FakePywebviewWindow(x=500, y=400)
    orb, _written = _orb(pw, saved=(500, 400))

    assert orb.begin_drag(900, 700)
    assert orb.drag_to(950, 730)
    assert orb.drag_to(1000, 800)

    assert pw.moves == [(550, 430), (600, 500)]


def test_a_drag_saves_once_on_release_and_not_during_the_drag():
    pw = FakePywebviewWindow(x=500, y=400)
    orb, written = _orb(pw, saved=(500, 400))

    orb.begin_drag(900, 700)
    orb.drag_to(950, 730)
    orb.drag_to(1000, 800)
    assert written == [], "the store must see the result of the drag, not its path"

    assert orb.end_drag()
    assert written == [(600, 500)]


def test_ending_a_drag_that_never_started_does_nothing():
    pw = FakePywebviewWindow()
    orb, written = _orb(pw, saved=(500, 400))

    assert not orb.end_drag()
    assert written == []


def test_a_click_that_moved_nothing_is_not_remembered():
    """mousedown then mouseup without a move is a click, not a drag."""
    pw = FakePywebviewWindow(x=500, y=400)
    orb, written = _orb(pw, saved=(500, 400))

    orb.begin_drag(900, 700)
    orb.end_drag()

    assert written == []


def test_a_one_pixel_wobble_is_not_remembered():
    pw = FakePywebviewWindow(x=500, y=400)
    orb, written = _orb(pw, saved=(500, 400))

    orb.begin_drag(900, 700)
    orb.drag_to(901, 701)
    orb.end_drag()

    assert written == []


def test_a_drag_cannot_start_without_a_window():
    orb = window.OrbWindow("Dracula")
    orb.on_move = lambda x, y: pytest.fail("must not be called")

    assert not orb.begin_drag(1, 2)
    assert not orb.drag_to(3, 4)
    assert not orb.end_drag()


# -- the js_api surface ---------------------------------------------------------------------------


def test_the_page_drives_the_bridge_in_screen_coordinates():
    html = window.page()

    for call in ("api.begin_drag(e.screenX,e.screenY)", "api.drag_to(e.screenX,e.screenY)",
                 "api.end_drag()", "api.reset_position()"):
        assert call in html, f"the page must call {call}"
    assert "e.clientX" not in html, "page-relative coordinates would feed the window's motion back"


def test_the_js_bridge_exposes_only_the_drag_surface():
    """Passing the whole window to `js_api` would let the page call `destroy` or `create`."""
    pw = FakePywebviewWindow(x=500, y=400)
    orb, _written = _orb(pw, saved=(500, 400))
    api = window.OrbDragApi(orb)

    assert api.begin_drag(900, 700)
    assert api.drag_to(950, 730)
    assert api.end_drag()
    assert not hasattr(api, "destroy")
    assert not hasattr(api, "hide")


def test_the_bridge_double_click_resets_to_the_default_corner(monkeypatch):
    pw = FakePywebviewWindow(x=500, y=400)
    orb, written = _orb(pw, saved=(500, 400))
    api = window.OrbDragApi(orb)
    monkeypatch.setattr(window, "primary_screen", lambda: Screen())

    assert api.reset_position()
    assert written == [position.default_box(window.screen_rect(Screen()), 118, 68)]


def test_creating_the_window_passes_the_drag_bridge(monkeypatch):
    """A `js_api` omitted at creation leaves `window.pywebview.api` undefined - no drag at all.

    The page's handler is only as connected as this argument. Asserting the page has the calls is
    not enough: with no bridge every call is a silent no-op behind the `if(!api)return` guard.
    """
    captured: dict = {}

    class FakeWebview:
        @staticmethod
        def create_window(*_args, **kwargs):
            captured.update(kwargs)
            return FakePywebviewWindow()

    monkeypatch.setattr(window.sys, "platform", "darwin")
    monkeypatch.setitem(__import__("sys").modules, "webview", FakeWebview)
    orb = window.OrbWindow("Dracula")

    assert orb.create(Screen())
    assert isinstance(captured.get("js_api"), window.OrbDragApi)
