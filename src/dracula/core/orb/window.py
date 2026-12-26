"""The orb's window: the small always-on-top widget that draws what `orb.compose()` returns (T4.4).

T4.2 built the orb as four pieces that need no display, precisely so their behaviour could be tested
without one, and left the window to this task. The split is kept here: everything that can be decided
without a screen - where the orb sits, whether it should be visible for a state, how a PNG becomes a
data URL the web view accepts - is a pure function at the top of this file, and the class at the
bottom is the thin part that talks to pywebview.

**Three traps this file exists to avoid, all of them found by running things rather than reading.**

1. *`show()` steals focus even with `focus=False`.* Measured on pywebview 6.2.1 / WebView2: passing
   `focus=False` to `create_window` does not stop `Window.show()` from activating the window. An
   assistant that pulls focus out of what you are typing into, every time you say its name, is worse
   than no orb. So `show()` records the foreground window first and puts it back afterwards. What is
   deliberately **not** done is calling `ShowWindow` directly: `shell.py` already records that doing
   so leaves the embedded WebView2 unpainted (a black window), and pywebview's own path is the one
   that resizes and repaints the control.

2. *The window is a rectangle and the orb is a circle.* A 56 px black square with square corners over
   your desktop is not the design. `transparent=True` does **not** deliver this on Windows (measured -
   see `TRANSPARENCY_KEY_RGB`), so the page paints one exact colour and `apply_transparency_key` has
   Windows punch that colour out. The orb's own PNG still carries alpha for its own edge.

3. *A hidden window still costs a window creation to show.* The plan's appear budget is 150 ms, and
   creating a web view inside that is not plausible. The window is created once, hidden, at start-up,
   and `hidden` is a real orb state that draws a fully transparent frame - so appearing is a repaint
   and a `show()`, not a construction.

What is *not* here: any decision about which state to show. That is `controller.OrbController`, and
this class only renders what it is told.
"""

from __future__ import annotations

import base64
import logging
import math
import sys
import time
from typing import Any

from . import live3d, motion
from . import position as placement
from .controller import OrbController
from .layered import DragHandleController, announce_state, os_reduced_motion
from .spec import LISTEN_SCALE, OrbState, look, scaled_size

# `compose` and `compose_card` live in the package `__init__`, which imports its submodules before
# defining them - so importing either at module level here would be a circular import. They are
# imported inside the two methods that use them instead, which is the same pattern
# `OrbWindow.render_card` already needed.

log = logging.getLogger("dracula.orb")

# How often the orb repaints while it is on screen. The plan asks for 60 fps; 16 ms is that.
FRAME_INTERVAL_S = 1 / 60

# The plan's follow-up window: an orb that has finished something scales away after 8 s of quiet.
# Only terminal states dismiss. `listening`, `thinking`, `acting` and `speaking` are work in progress,
# and `awaiting_approval` and `handoff` are waiting on a person - hiding any of those would take the
# screen away mid-task or while somebody is deciding, which is the opposite of helpful.
IDLE_DISMISS_S = 8.0
DISMISSABLE: frozenset[OrbState] = frozenset({"idle", "success", "error"})

# The web view's own scale. `screens[0].dpi` is available, but 1.0 matches what the renderer assumes
# unless something better is known; a wrong DPI makes the orb blurry, not wrong-sized.
DEFAULT_DPI = 1.0

# The narrowest a frameless window actually gets on Windows, measured rather than assumed: asking
# pywebview for a 68x68 window produced one 118 logical px wide and 68 tall, and `resizable` made no
# difference either way (so it is not the caption buttons). The height is honoured exactly; the width
# is not. Placement uses this so the window's right edge stays on screen, and the page letterboxes the
# orb so the circle is not stretched across the extra width.
MIN_WIDTH_PX = 118

# The colour the window punches through, as `#rrggbb`, and its Win32 `COLORREF` (0x00BBGGRR).
#
# **`transparent=True` alone does not make this window transparent on Windows, and that was measured.**
# pywebview only sets WebView2's `DefaultBackgroundColor = Transparent`, which lets the *page* paint
# see-through but does nothing to the top-level form: reading the created window's extended style
# returned `0x8050008` - NOACTIVATE, APPWINDOW, CONTROLPARENT, TOPMOST, and **no** `WS_EX_LAYERED`.
# Windows will only composite a top-level window against the desktop per-pixel through a layered
# window, so the rectangle behind the orb was opaque black whatever the CSS said. A colour key is the
# other way to get the same effect and works on an ordinary window: `SetLayeredWindowAttributes` with
# `LWA_COLORKEY` makes every pixel of one exact colour disappear.
#
# **The key colour has to be one the orb never draws, and the obvious choice was wrong.** Magenta
# looked safe against a blue-grey palette; sampling every state across four animation phases showed
# `thinking` produces exactly one `#ff00ff` pixel, which the key would have punched into a hole. Lime
# was checked the same way - 2,291 distinct colours drawn across those frames, lime not among them -
# and sits far from every hue in the palette. `test_orb_transparency.py` re-runs that check so a new
# look cannot quietly introduce the key colour.
#
# The page's background is set to the same value below; the two must agree or the hole will not be
# where the page is empty.
#
# **This is a trade, and the cost is on the card.** A colour key is exact-match: a pixel is either
# the key colour or it is not. The orb's frame is drawn on a fully transparent canvas, so keying it
# is lossless. The approval card is not - `card_render` draws a 12 px rounded rectangle on that same
# transparent canvas, so its corners and its 1 px border are antialiased blends between the card and
# the background. Under per-pixel alpha those blends are correct; under a key they land on lime,
# leaving a green fringe around the card. The alternative is an opaque black rectangle behind the
# orb, which is worse and is what the window actually had. Recorded in STATUS.md rather than hidden.
TRANSPARENCY_KEY_RGB = "#00ff00"
TRANSPARENCY_KEY_COLORREF = 0x0000FF00  # 0x00BBGGRR, so B=0x00, G=0xFF, R=0x00
WS_EX_LAYERED = 0x00080000
# DEC-011: the orb is click-through while it is showing the orb, and not while it is showing the
# approval card. Without this the invisible 118x68 rectangle around the circle is a dead zone over
# whatever is beneath it; with it set unconditionally the card's Approve button would never see a
# mouse click. Toggled by `OrbWindow.set_click_through`, which is what the host calls on each surface
# change. The orb itself becomes unclickable while it is set - which also means dragging only works
# while the card is up; see DEC-011 for the trade and its escape hatch.
WS_EX_TRANSPARENT = 0x00000020
GWL_EXSTYLE = -20
LWA_COLORKEY = 0x00000001


def data_url(png: bytes) -> str:
    """A PNG as a data URL the web view will draw. Base64 of the bytes, ASCII only."""
    return "data:image/png;base64," + base64.b64encode(png).decode("ascii")


def page() -> str:
    """The document the orb window shows: one image on a transparent page, and the two entry points
    the host calls.

    `setFrame` is given a data URL for every frame. `ready` reports the document's load state, so a
    caller can wait for the page rather than racing it and losing the first frame - which matters
    because the first frame is the one T4.2's 150 ms budget measures.

    Dragging is a pointer handler here, not pywebview's `easy_drag`: that helper moves a transparent
    frameless window in visible jumps on Windows. The page reports screen coordinates to
    `OrbDragApi`, and the window moves by the delta from where the drag started - never from its own
    moving client origin, which would feed the window's motion back into the next delta and make the
    drag accelerate.
    """
    return (
        "<!doctype html><meta charset=utf-8><title>Dracula</title>"
        "<style>"
        # `html,body{height:100%}` is load-bearing. Without it a percentage height on the image does
        # not resolve, so `height:100%` fell back to the PNG's intrinsic size and the orb rendered
        # 119 px square inside a 68 px tall window - clipped, not scaled. Measured from
        # `getBoundingClientRect`, which returned {"width":119.2,"height":119.2} for a 118x68 window.
        # The page paints the transparency key, not `transparent`. A colour key is matched against
        # the pixels Windows actually gets, so "empty" has to be a real colour for the key to find.
        # `background:transparent` here would leave the WebView2 default behind the page, which is
        # not the key, and nothing would be punched out.
        f"html,body{{margin:0;padding:0;height:100%;background:{TRANSPARENCY_KEY_RGB};overflow:hidden;"
        "user-select:none;-webkit-user-select:none;cursor:default}"
        # `object-fit:contain`, not a stretch: the window is not square (a frameless WinForms window
        # keeps a minimum width of ~118 px even at 68 px tall), so filling it would draw an ellipse.
        # Containing keeps the circle a circle and leaves the spare width transparent.
        "#orb{display:block;width:100%;height:100%;object-fit:contain;pointer-events:auto}"
        "</style>"
        '<img id="orb" alt="" draggable="false">'
        "<script>"
        "window.ready = function () { return document.readyState; };"
        "window.setFrame = function (url) { document.getElementById('orb').src = url; return true; };"
        "window.clearFrame = function () { document.getElementById('orb').removeAttribute('src'); };"
        # Dragging. `screenX/screenY` are the pointer's screen coordinates, not coordinates in this
        # page: the window moves under the pointer, so a client-relative delta would include the
        # window's own movement and accelerate. The bridge is `window.pywebview.api`, injected by
        # pywebview when the page is given a `js_api` object; the guard makes the page harmless if
        # it is ever opened without one.
        "(function(){"
        "var orb=document.getElementById('orb'),dragging=false;"
        "function bridge(){return window.pywebview&&window.pywebview.api;}"
        "orb.addEventListener('mousedown',function(e){"
        "if(e.button!==0)return;var api=bridge();if(!api)return;"
        "var r=orb.getBoundingClientRect();"
        "var edge=e.offsetX<6||(r.width-e.offsetX)<6||e.offsetY<6||(r.height-e.offsetY)<6;"
        "if((e.altKey||edge)&&api.set_drag_modifier){api.set_drag_modifier(true);}"
        "dragging=true;api.begin_drag(e.screenX,e.screenY);e.preventDefault();});"
        "window.addEventListener('keydown',function(e){"
        "if(e.altKey){var api=bridge();if(api&&api.set_drag_modifier)api.set_drag_modifier(true);}});"
        "window.addEventListener('keyup',function(e){"
        "if(!e.altKey){var api=bridge();if(api&&api.set_drag_modifier)api.set_drag_modifier(false);}});"
        "window.addEventListener('mousemove',function(e){"
        "if(!dragging)return;var api=bridge();if(!api)return;"
        "api.drag_to(e.screenX,e.screenY);});"
        "window.addEventListener('mouseup',function(e){"
        "if(!dragging)return;dragging=false;var api=bridge();if(!api)return;"
        "api.end_drag();});"
        "orb.addEventListener('dblclick',function(e){"
        "var api=bridge();if(!api)return;api.reset_position();e.preventDefault();});"
        "})();"
        "</script>"
    )


def apply_transparency_key(hwnd: int) -> bool:
    """Punch the page's background out of the window so the desktop shows through.

    Returns whether Windows accepted it. False on any non-Windows platform, on a zero handle, or if
    either call fails, and every caller treats that as "no transparency" rather than as an error: a
    rectangular orb is still a usable orb, and the assistant must not fail to start over a garnish.

    `WS_EX_LAYERED` is set **before** `SetLayeredWindowAttributes`, which fails with
    `ERROR_INVALID_PARAMETER` on a window that is not layered. Both are idempotent, so re-applying
    after a skin change is harmless.
    """
    if sys.platform != "win32" or not hwnd:
        return False
    try:
        import ctypes

        user32 = ctypes.windll.user32
        # The pointer-sized getter, so the style is not truncated on 64-bit Windows.
        #
        # **Not `getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)`.** A `getattr`
        # default is evaluated eagerly, so that form touches `GetWindowLongW` on every call and
        # raises on any object that has only the pointer-sized pair - which is how this was found,
        # against a fake. Two lookups, no eager evaluation.
        get_long = getattr(user32, "GetWindowLongPtrW", None) or user32.GetWindowLongW
        set_long = getattr(user32, "SetWindowLongPtrW", None) or user32.SetWindowLongW
        get_long.restype = ctypes.c_ssize_t
        set_long.restype = ctypes.c_ssize_t
        style = get_long(hwnd, GWL_EXSTYLE)
        set_long(hwnd, GWL_EXSTYLE, style | WS_EX_LAYERED)
        ok = user32.SetLayeredWindowAttributes(
            hwnd, ctypes.c_uint32(TRANSPARENCY_KEY_COLORREF), 0, LWA_COLORKEY)
    except Exception:
        log.debug("the transparency key could not be applied", exc_info=True)
        return False
    return bool(ok)


def set_click_through(hwnd: int, enabled: bool) -> bool:
    """Set or clear `WS_EX_TRANSPARENT` on the window. DEC-011.

    Returns whether Windows accepted it; False on non-Windows, a zero handle, or a failed call.
    Idempotent, and separate from `apply_transparency_key` because the two style changes answer
    different questions: one makes pixels disappear, the other makes clicks pass through.

    `WS_EX_TRANSPARENT` makes the *whole* window transparent to the mouse, which is why it cannot
    be left on while a card is shown. Per-pixel hit testing would need a `WM_NCHITTEST` handler
    that owns the window's message loop; the card shares this window, so turning the style off for
    the card is the smaller, safer answer.
    """
    if sys.platform != "win32" or not hwnd:
        return False
    try:
        import ctypes

        user32 = ctypes.windll.user32
        get_long = getattr(user32, "GetWindowLongPtrW", None) or user32.GetWindowLongW
        set_long = getattr(user32, "SetWindowLongPtrW", None) or user32.SetWindowLongW
        # Real ctypes functions take `restype`; a fake bound method does not, and the helper must
        # stay testable with one.
        if hasattr(get_long, "restype"):
            get_long.restype = ctypes.c_ssize_t
        if hasattr(set_long, "restype"):
            set_long.restype = ctypes.c_ssize_t
        style = get_long(hwnd, GWL_EXSTYLE)
        updated = (style | WS_EX_TRANSPARENT) if enabled else (style & ~WS_EX_TRANSPARENT)
        set_long(hwnd, GWL_EXSTYLE, updated)
    except Exception:
        log.debug("the window's click-through style could not be changed", exc_info=True)
        return False
    return True


def visible_for(state: OrbState) -> bool:
    """Whether the window should be on screen for this state.

    `hidden` is the only state that is not shown. It is a real state rather than the absence of one
    (T4.2's `spec.LOOKS` draws a transparent frame for it) because "hide" must not destroy the
    window, or the next appearance pays a window creation inside the 150 ms budget.
    """
    return state != "hidden"


def screen_rect(screen: Any) -> placement.Rect:
    """Adapt a pywebview `Screen` to the rectangle `position.py` clamps against.

    pywebview reports a screen as x/y/width/height with x/y being the *top-left of the monitor*, so
    the right/bottom edges have to be computed. A second monitor to the left of the primary has a
    negative x, which is why the edges are added rather than assumed to start at zero.
    """
    left = int(getattr(screen, "x", 0) or 0)
    top = int(getattr(screen, "y", 0) or 0)
    width = int(getattr(screen, "width", 0) or 0)
    height = int(getattr(screen, "height", 0) or 0)
    return placement.Rect(left=left, top=top, right=left + width, bottom=top + height)


def origin(saved: tuple[int, int] | None, screen: Any, *, dpi: float = DEFAULT_DPI,
           size: tuple[int, int] | None = None) -> tuple[int, int]:
    """Where to put the window: the remembered point clamped to this screen, or the default corner.

    The remembered value is never trusted as-is - `position.load_box` clamps it - because a point
    saved on a wide monitor is off-screen on a narrow one, and an invisible orb has no drag handle
    to recover it with.

    `size` is the window's real (width, height) in logical pixels when it is known. It is not
    decoration: the window is wider than the orb (`MIN_WIDTH_PX`), so clamping by the orb size alone
    leaves the right edge past the screen edge. That was measured as the orb hanging off the
    bottom-right corner of a 1920x1080 screen. At creation the window does not exist yet, so the
    orb's own size is used and `reposition` re-places it once the real size is readable.
    """
    if screen is None:
        raise ValueError("no screen is known yet")
    side = scaled_size(dpi, "listening")  # the largest the orb gets, so growth is never clipped
    width, height = size if size is not None else (side, side)
    return placement.load_box(saved, screen_rect(screen), max(width, MIN_WIDTH_PX), height)


def primary_screen() -> Any | None:
    """The screen to place the orb on, or None before pywebview has begun.

    On Windows and Linux the native overlay probes the display directly without pywebview.
    """
    if sys.platform == "win32":
        from .win32_overlay import primary_screen as win32_primary_screen

        return win32_primary_screen()
    if sys.platform.startswith("linux"):
        from .linux_overlay import primary_screen as linux_primary_screen

        return linux_primary_screen()
    try:
        import webview

        screens = list(webview.screens)
    except Exception:
        return None
    return screens[0] if screens else None


class OrbDragApi:
    """The small surface the page's drag handler can call, and nothing else.

    `js_api` exposes every public method of the object it is given, so passing `OrbWindow` itself
    would let the page call `destroy`, `hide` or `create`. This adapter is deliberately four methods:
    start a drag, move it, end it, and put the orb back. The orb's own page is local HTML and the
    bridge is not a security boundary, but a narrow surface is easier to reason about and test.
    """

    def __init__(self, orb: OrbWindow) -> None:
        self._orb = orb

    def begin_drag(self, x: float, y: float) -> bool:
        return self._orb.begin_drag(x, y)

    def drag_to(self, x: float, y: float) -> bool:
        return self._orb.drag_to(x, y)

    def end_drag(self) -> bool:
        return self._orb.end_drag()

    def reset_position(self) -> bool:
        return self._orb.reset_position(primary_screen()) is not None

    def set_drag_modifier(self, held: bool) -> bool:
        return self._orb.set_drag_modifier(bool(held))


class OrbWindow:
    """The orb's window. Owns one pywebview window and nothing else.

    Constructed before `webview.start()` (pywebview requires every window to exist before the loop
    runs), hidden, and shown on summon. Every method is safe to call before `create` - the caller
    does not have to sequence start-up exactly right - and a failure to create the window leaves
    `available` False rather than raising into the start-up path, because an orb that cannot be drawn
    must not stop the assistant from running.
    """

    def __init__(self, name: str = "Dracula", *, dpi: float = DEFAULT_DPI) -> None:
        self.name = name
        self.dpi = dpi
        self.window: Any = None
        self.available = False
        self.state: OrbState = "hidden"
        self._saved: tuple[int, int] | None = None
        # Where to report a position worth keeping. Injected rather than imported so this class
        # stays free of the database - the entry point supplies the writer. **Without this the
        # remembered-position feature did nothing at all**: every read path was built and tested,
        # and nothing ever wrote `orb_position`, so `load_box` always received `None` and placed
        # the orb at the default corner as if it had never been moved. `position.moved` had three
        # tests and no callers, which was the tell.
        self.on_move: Any = None
        # Drag state. `_drag_origin` is the pointer's screen position when the button went down;
        # `_drag_window` is where the window was then. Both are needed: a drag delta is a change in
        # the pointer, and a window moving under the pointer must not alter the next delta.
        self._drag_origin: tuple[int, int] | None = None
        self._drag_window: tuple[int, int] | None = None
        self._dragging = False
        self._drag_handle = DragHandleController()
        self._linux_overlay: Any = None
        self._win32_overlay: Any = None
        self._overlay_mode: str = ""
        self.on_card_action: Any = None
        self._showing_card: bool = False
        self._motion_ctx: dict[str, Any] = {}

    # -- lifecycle ------------------------------------------------------------------------------

    def create(self, screen: Any, *, saved: tuple[int, int] | None = None) -> bool:
        """Create the window, hidden. Returns whether it exists.

        `on_top` is unconditional: the orb must be visible over a maximised browser, which is exactly
        where a person is when they ask it something. On Linux uses native GTK3 ARGB/LayerShell
        instead of pywebview.
        """
        self._saved = saved
        side = scaled_size(self.dpi, "listening")
        try:
            x, y = origin(saved, screen, dpi=self.dpi)
        except ValueError:
            x, y = None, None  # placed by `reposition` once the loop knows the screen

        if sys.platform == "win32":
            from .win32_overlay import Win32LayeredOverlay

            overlay = Win32LayeredOverlay(self.name, drag_controller=self._drag_handle)
            if not overlay.create(side, side, x, y):
                self._win32_overlay = None
                self._overlay_mode = "unavailable"
                self.window = None
                self.available = False
                return False
            overlay.on_move = lambda *_pos: self.remember() if not self._showing_card else None
            overlay.on_reset = lambda: self.reset_position(primary_screen())
            overlay.on_card_action = self._handle_card_action
            self._win32_overlay = overlay
            self._overlay_mode = "win32_layered"
            self.window = overlay
            self.available = True
            return True

        if sys.platform.startswith("linux"):
            from .linux_overlay import GtkOrbOverlay

            overlay = GtkOrbOverlay(self.name, drag_controller=self._drag_handle)
            if not overlay.create(side, side, x, y):
                self._linux_overlay = None
                self._overlay_mode = overlay.mode
                self.window = None
                self.available = False
                return False
            overlay.on_move = lambda *_pos: self.remember()
            self._linux_overlay = overlay
            self._overlay_mode = overlay.mode
            self.window = overlay
            self.available = True
            return True

        try:
            import webview
        except ImportError:  # pragma: no cover - pywebview is a hard dependency, belt and braces
            log.warning("pywebview is not installed, so there is no orb window")
            return False
        try:
            self.window = webview.create_window(
                # `min_size` is passed explicitly because pywebview's default is (200, 100): an 84 px
                # orb was silently inflated to 200x200, and placing a 200 px window at the bottom-right
                # then ran it off the screen edge. Measured from a capture, not guessed.
                #
                # `hidden=False` even though this window starts hidden. Measured on pywebview 6.2.1 /
                # WebView2: with both `hidden=True` and `transparent=True`, the window is shown and
                # hidden without pywebview's transparent-window hack, and the embedded WebView2 never
                # paints - screen captures of the window's rectangle came back byte-identical to the
                # empty desktop while `evaluate_js` reported the image loaded. pywebview's own comment
                # calls that show/hide pair "a hack to make transparent window work", and it only runs
                # when the window is created visible. So it is created visible and hidden on the first
                # frame instead: `hide()` here would raise, because `Window.hide` waits for the window
                # to be shown and `webview.start` has not run yet (`WebViewException: Main window
                # failed to start`). The window is transparent and holds no image until the first
                # frame, so being briefly "visible" shows nothing.
                self.name, html=page(), width=side, height=side, x=x, y=y, min_size=(side, side),
                frameless=True, transparent=True, on_top=True, focus=False, hidden=False,
                resizable=False, easy_drag=False, shadow=False, text_select=False,
                # The drag handler in `page()` reports to this object. Without it the page's
                # `window.pywebview.api` is undefined and the orb cannot be moved at all.
                js_api=OrbDragApi(self),
            )
        except Exception:
            log.exception("the orb window could not be created")
            self.window = None
            self.available = False
            return False
        self.available = self.window is not None
        return self.available

    # -- dragging -------------------------------------------------------------------------------

    def begin_drag(self, x: float, y: float) -> bool:
        """Start a drag from the pointer's screen position. False if there is no window to move.

        The window's own position is captured now, not read during the drag: a move can fail or be
        clamped by the window manager, and reading it back mid-drag would accumulate that error
        into every later delta.
        """
        if not self.available:
            return False
        try:
            self._drag_origin = (int(x), int(y))
            self._drag_window = (int(self.window.x), int(self.window.y))
        except Exception:
            log.debug("the orb drag could not start", exc_info=True)
            self._drag_origin = self._drag_window = None
            self._dragging = False
            return False
        self._dragging = True
        return True

    def drag_to(self, x: float, y: float) -> bool:
        """Move the window by the pointer's change since `begin_drag`. False if not dragging.

        `x`/`y` are screen coordinates for exactly that reason: the window moves beneath the
        pointer, so a page-relative position would contain the window's own movement and the orb
        would run away from the cursor.
        """
        if not self._dragging or self._drag_origin is None or self._drag_window is None:
            return False
        dx = int(x) - self._drag_origin[0]
        dy = int(y) - self._drag_origin[1]
        try:
            self.window.move(self._drag_window[0] + dx, self._drag_window[1] + dy)
        except Exception:
            log.debug("the orb window could not be dragged", exc_info=True)
            return False
        return True

    def end_drag(self) -> bool:
        """Finish the drag and remember the position. False if no drag was in progress.

        `remember()` is the only caller that writes, and it is called once here rather than from
        `drag_to`: a move emits dozens of events and the store should see the result, not the path.
        """
        if not self._dragging:
            return False
        self._dragging = False
        self._drag_origin = None
        self._drag_window = None
        self.remember()
        return True

    def remember(self) -> tuple[int, int] | None:
        """Report the window's current position for keeping, if it is worth keeping.

        Returns the stored point, or None when there was nothing to store. Called after a move
        rather than from `reposition`: the loop re-places the window on every start, and saving then
        would rewrite the store with the default corner before the user had touched anything.

        `position.moved` is what decides "worth keeping". A click is a zero-pixel drag and some
        window managers report a one-pixel wobble on a double-click; saving either would overwrite a
        deliberate position with wherever a click happened to land.
        """
        if not self.available or self.on_move is None:
            return None
        try:
            current = (int(self.window.x), int(self.window.y))
        except Exception:
            log.debug("the orb window has no position to remember yet", exc_info=True)
            return None
        if self._saved is not None and not placement.moved(self._saved, current):
            return None
        self._saved = current
        try:
            self.on_move(*current)
        except Exception:
            # A failed write must not take down the window: the orb is still in the right place for
            # this session, it simply will not remember it.
            log.warning("could not remember the orb position", exc_info=True)
            return None
        return current

    def reset_position(self, screen: Any) -> tuple[int, int] | None:
        """Put the orb back in its default corner and keep it there, the way a double-click should.

        The escape hatch for the one failure this feature can create: a remembered position that
        clamps somewhere unhelpful, with no drag handle to recover it by.
        """
        if not self.available or screen is None:
            return None
        try:
            side = scaled_size(self.dpi, "listening")
            width, height = self.size() or (side, side)
            x, y = placement.default_box(screen_rect(screen), max(width, MIN_WIDTH_PX), height)
            self.window.move(x, y)
        except Exception:
            log.debug("the orb could not be moved back to its default corner", exc_info=True)
            return None
        self._saved = (x, y)
        if self.on_move is not None:
            try:
                self.on_move(x, y)
            except Exception:
                log.warning("could not remember the reset orb position", exc_info=True)
        return x, y

    def reposition(self, screen: Any) -> None:
        """Move the window to its remembered spot, once the screen geometry is known.

        Called from the loop, not from `create`: pywebview reports screens only after `start`, and
        placing a window at a guessed coordinate is how an orb ends up off the bottom of a laptop
        panel. A failure is logged rather than raised - a badly placed orb is still a working orb.
        """
        if not self.available:
            return
        # Before the screen check, deliberately. The key needs only a window handle, not a screen,
        # and putting it after an early `return` would leave the orb a black rectangle on any machine
        # that reported no screens. It runs here rather than in `create` because the handle does not
        # exist until pywebview has built the form, and this is the first method the loop calls.
        self.apply_key()
        if screen is None:
            return
        try:
            x, y = origin(self._saved, screen, dpi=self.dpi, size=self.size())
            self.window.move(x, y)
        except Exception:
            log.debug("the orb window could not be moved", exc_info=True)

    def set_click_through(self, enabled: bool) -> bool:
        """Make the window transparent to the mouse, or not. DEC-011.

        True for the orb, whose rectangle is mostly empty and must not swallow clicks on whatever
        is beneath it. False before a card is drawn, because the card is a real decision surface
        and its buttons are meant to be clicked.

        Returns whether the platform call was attempted successfully; False on non-Windows or
        without a handle. A failure leaves the window clickable, which is the safe direction: the
        worst case is the dead zone DEC-011 removes, not a card that cannot be answered.
        """
        if not self.available:
            return False
        effective = bool(enabled) and self._drag_handle.click_through
        if self._win32_overlay is not None:
            return bool(self._win32_overlay.set_click_through(effective))
        if self._linux_overlay is not None:
            return bool(self._linux_overlay.set_click_through(effective))
        try:
            hwnd = int(self.window.native.Handle.ToInt32())
        except Exception:
            log.debug("the orb window has no handle for click-through", exc_info=True)
            return False
        return set_click_through(hwnd, effective)

    def set_drag_modifier(self, held: bool) -> bool:
        """Temporarily allow dragging the orb while `Alt` is held (C4.3)."""
        interactive = self._drag_handle.update(alt_held=bool(held))
        if self.available:
            self.set_click_through(not interactive)
        return interactive

    def apply_key(self) -> bool:
        """Punch the page's background out of this window. True if Windows accepted it.

        Separate from `reposition` so it can be re-applied (a re-created handle after a skin change
        needs it again) and so a test can call it without knowing anything about screens.
        """
        if not self.available:
            return False
        if self._win32_overlay is not None or self._linux_overlay is not None:
            return True
        try:
            hwnd = int(self.window.native.Handle.ToInt32())
        except Exception:
            log.debug("the orb window has no handle to key yet", exc_info=True)
            return False
        return apply_transparency_key(hwnd)

    def size(self) -> tuple[int, int] | None:
        """The window's real (width, height) in logical pixels, or None before it is shown.

        Read back rather than assumed: the window is **not** the size that was requested. Asking for
        68x68 gives 118x68 on Windows (see `MIN_WIDTH_PX`), so any placement that uses the requested
        size leaves the right edge off-screen. `None` rather than a guess when pywebview is not ready
        - `Window.width` blocks waiting for the window to be shown, so it is only safe to call once
        the loop is running.
        """
        try:
            width, height = self.window.width, self.window.height
        except Exception:
            return None
        if not width or not height:
            return None
        return int(width), int(height)

    # -- showing and hiding ---------------------------------------------------------------------

    def show(self) -> None:
        """Show the window without leaving the user's focus somewhere else.

        The foreground window is recorded first and restored after, because a measured
        `Window.show()` takes focus even with `focus=False`. Restoring is best-effort: if the user
        had nothing focused (the desktop itself) there is nothing to give focus back to, and a
        failure here must not stop the orb from appearing.
        """
        if not self.available:
            return
        previous = _foreground() if sys.platform == "win32" else None
        try:
            self.window.show()
        except Exception:
            log.exception("showing the orb window failed")
            return
        if previous:
            _refocus(previous)

    def hide(self) -> None:
        """Hide without destroying: the geometry and the web view are kept for the next summon."""
        if not self.available:
            return
        try:
            self.window.hide()
        except Exception:
            log.exception("hiding the orb window failed")

    def destroy(self) -> None:
        if not self.available:
            return
        try:
            self.window.destroy()
        except Exception:
            log.debug("the orb window was already gone", exc_info=True)
        self.available = False
        self.window = None
        self._linux_overlay = None
        self._win32_overlay = None

    def pump_events(self) -> None:
        """Drain native GUI events when hosted by the Win32 or Linux overlay."""
        if self._win32_overlay is not None:
            self._win32_overlay.pump_events()
        elif self._linux_overlay is not None:
            self._linux_overlay.pump_events()

    def _handle_card_action(self, action: str, card: Any) -> None:
        if callable(self.on_card_action) and card is not None:
            self.on_card_action(action, card)

    # -- drawing --------------------------------------------------------------------------------

    def set_motion_state(
        self,
        *,
        appear: float = 1.0,
        scale_override: float | None = None,
        smooth_level: float | None = None,
        prev_state: OrbState | None = None,
        transition_p: float = 1.0,
        state_age: float | None = None,
        spin_phase: float | None = None,
    ) -> None:
        """Supply live spring-smoothed 3D animation parameters for the next `render` call."""
        self._motion_ctx = {
            "appear": appear,
            "scale_override": scale_override,
            "smooth_level": smooth_level,
            "prev_state": prev_state,
            "transition_p": transition_p,
            "state_age": state_age,
            "spin_phase": spin_phase,
        }

    def render(self, state: OrbState, *, level: float = 0.0, step: tuple[int, int] | None = None,
               reduced_motion: bool = False, t: float = 0.0) -> None:
        """Draw one dynamic 3D frame, showing or hiding the window to match the state."""
        if not self.available:
            return
        self.state = state
        # DEC-011: an orb is a garnish and must not block the desktop beneath it. The state is set
        # here, not only in the host, so a direct render of any orb state is click-through too.
        was_card = self._showing_card
        self._showing_card = False
        self._drag_handle.update(card_visible=False)
        if was_card and (self._win32_overlay is not None or self._linux_overlay is not None):
            screen = primary_screen()
            if screen is not None:
                orb_side = scaled_size(self.dpi, "listening")
                with_pos = origin(self._saved, screen, dpi=self.dpi, size=(orb_side, orb_side))
                self.window.move(*with_pos)
        self.set_click_through(True)
        ctx = self._motion_ctx if not reduced_motion else {}
        eff_level = float(ctx["smooth_level"]) if ctx.get("smooth_level") is not None else level
        render_kwargs: dict[str, Any] = {
            "dpi": self.dpi,
            "reduced_motion": reduced_motion,
            "level": eff_level,
            "step": step,
            "appear": float(ctx.get("appear", 1.0)),
            "scale_override": ctx.get("scale_override"),
            "prev_state": ctx.get("prev_state"),
            "transition_p": float(ctx.get("transition_p", 1.0)),
            "state_age": ctx.get("state_age"),
            "spin_phase": ctx.get("spin_phase"),
        }
        if self._win32_overlay is not None:
            try:
                img = live3d.render_3d(state, t, with_glow=True, **render_kwargs)
                self._win32_overlay.set_image(img)
            except Exception:
                log.debug("the Win32 layered orb frame could not be drawn", exc_info=True)
                return
        elif self._linux_overlay is not None:
            try:
                img = live3d.render_3d(state, t, with_glow=True, **render_kwargs)
                self._linux_overlay.set_image(img)
            except Exception:
                log.debug("the GTK orb frame could not be drawn", exc_info=True)
                return
        else:
            try:
                self.window.evaluate_js(f"window.setFrame({data_url(self._frame(state, level, step, reduced_motion, t))!r})")
            except Exception:
                log.debug("the orb frame could not be drawn", exc_info=True)
                return
        if visible_for(state):
            self.show()
        else:
            self.hide()

    def render_card(self, approval: Any) -> None:
        """Show an approval card in this window, sized to the card rather than to the orb.

        The card is a rectangle whose height follows its content (`card_render.height_for`), so the
        window is resized before the image is set - a 320 px card in an 84 px window would show one
        corner of itself.
        """
        if not self.available:
            return
        # The card's buttons must receive the mouse. DEC-011 keeps the orb click-through; the one
        # moment that must not be is when this window is asking a question.
        self._showing_card = True
        self._drag_handle.update(card_visible=True)
        self.set_click_through(False)
        from . import card_render, compose_card
        from .card import CARD_WIDTH_PX
        from .card_render import height_for

        try:
            if self._win32_overlay is not None:
                from .win32_overlay import card_button_boxes

                img = card_render.render_card(approval, dpi=self.dpi)
                screen = primary_screen()
                if screen is not None:
                    cx, cy = placement.clamp_box(
                        self._win32_overlay.x,
                        self._win32_overlay.y,
                        screen_rect(screen),
                        img.width,
                        img.height,
                    )
                    self._win32_overlay.move(cx, cy)
                self._win32_overlay.set_image(
                    img,
                    card=approval,
                    button_boxes=card_button_boxes(approval, dpi=self.dpi),
                )
            elif self._linux_overlay is not None:
                img = card_render.render_card(approval, dpi=self.dpi)
                self._linux_overlay.set_image(img)
            else:
                height = height_for(approval, dpi=self.dpi)
                width_px = round(CARD_WIDTH_PX * self.dpi)
                self.window.resize(width_px, height)
                self.window.evaluate_js(f"window.setFrame({data_url(compose_card(approval, dpi=self.dpi))!r})")
        except Exception:
            log.exception("the approval card could not be shown")
            return
        self.show()

    def _frame(self, state: OrbState, level: float, step: tuple[int, int] | None,
               reduced_motion: bool, t: float) -> bytes:
        import io

        ctx = self._motion_ctx if not reduced_motion else {}
        eff_level = float(ctx["smooth_level"]) if ctx.get("smooth_level") is not None else level
        img = live3d.render_3d(
            state,
            t,
            dpi=self.dpi,
            reduced_motion=reduced_motion,
            level=eff_level,
            step=step,
            appear=float(ctx.get("appear", 1.0)),
            scale_override=ctx.get("scale_override"),
            prev_state=ctx.get("prev_state"),
            transition_p=float(ctx.get("transition_p", 1.0)),
            state_age=ctx.get("state_age"),
            spin_phase=ctx.get("spin_phase"),
            with_glow=False,
            frame_size=scaled_size(self.dpi, state),
        )
        buf = io.BytesIO()
        img.save(buf, format="PNG", optimize=False)
        return buf.getvalue()


class OrbHost:
    """Controller plus window: the two together, which is what the entry point wires up.

    The split is deliberate. `OrbController` decides *what* to show and is fully tested without a
    display (T4.2); `OrbWindow` draws it. This class is the short seam between them, and being a
    small pure object it is testable with a fake window - which is the only way to prove the wiring
    on a machine with no display.

    A gateway message arrives on the asyncio thread, so `on_event` only records state and leaves
    drawing to `tick`, which the web view's own loop calls. Drawing from the event thread would mean
    two threads calling into one window.
    """

    def __init__(self, window: Any, *, reduced_motion: bool | None = None) -> None:
        self.window = window
        self.controller = OrbController()
        self.reduced_motion = os_reduced_motion() if reduced_motion is None else bool(reduced_motion)
        self._drawn_state: OrbState | None = None
        self._drawn_level: float = -1.0
        self._drawn_step: tuple[int, int] | None = None
        self._step: tuple[int, int] | None = None
        # The approval id last drawn as a card, so a card is drawn once rather than every frame -
        # and so it is redrawn when the request changes, which is what a second approval needs.
        self._drawn_card: str | None = None
        # Injectable so a test can move time without sleeping; the app never passes it.
        self._clock = time.monotonic
        self._started_at = self._clock()
        self._last_tick_at: float | None = None
        # When the current dismissable state first appeared, or None. Reset whenever the state
        # changes, so the 8 s is quiet time rather than total uptime.
        self._quiet_since: float | None = None
        # Critically-damped springs for interruptible state & audio-reactive transitions.
        self._appear_spring = motion.Spring(value=0.0, target=0.0)
        self._scale_spring = motion.Spring(value=1.0, target=1.0)
        self._level_spring = motion.Spring(value=0.0, target=0.0)
        self._transition_spring = motion.Spring(value=1.0, target=1.0)
        self._prev_state: OrbState = "hidden"
        self._state_entered_at: float = self._started_at
        self._spin_phase: float = 0.0

    def on_event(self, message: dict) -> OrbState:
        """Handle one server message. Returns the state it produced."""
        return self.controller.on_event(message)

    def appear(self) -> None:
        """Show the orb because the user summoned it, rather than because anything was heard (T4.4).

        The summon hotkey runs on its own thread, so this **only mutates state** and leaves drawing
        to `tick`, which `run_forever` calls on the web view's thread. Calling `render` from the
        hotkey thread would have two threads driving one window; the cost of not doing so is one
        frame, about 16 ms, which is inside T4.2's 150 ms budget.

        `idle` is the truthful state to show: the hotkey opened the command bar, and nothing is
        being listened to or executed yet. Showing `listening` here would claim the microphone is
        open when it is not.
        """
        self.controller.state = "idle"

    def dismiss(self) -> None:
        """Hide the orb, the same thread-safety rule as `appear`: state only, the loop draws."""
        self.controller.hide()

    def tick(self, *, force: bool = False) -> None:
        """Advance springs and draw one 60 fps frame when animating or state changed."""
        now = self._clock()
        dt = 0.0 if self._last_tick_at is None else max(0.0, min(0.1, now - self._last_tick_at))
        self._last_tick_at = now

        if self._should_dismiss(self.controller.state):
            self.controller.hide()
        pending = self.controller.pending
        state = self.controller.state
        level = round(self.controller.level, 2)
        if self.controller.step is not None:
            self._step = self.controller.step
        if pending is not None:
            # **A pending approval is drawn as a card, not as an orb.**
            if not force and pending.approval_id == self._drawn_card:
                return
            self.window.render_card(pending)
            self.controller.mark_drawn()
            self._drawn_card = pending.approval_id
            self._drawn_state = state
            self._drawn_level = level
            return
        if self._drawn_card is not None:
            # The approval was answered. Force a fresh orb frame sized back to the orb.
            self._drawn_card = None
            force = True

        state_changed = state != self._drawn_state
        if state_changed:
            prev = self._drawn_state or "hidden"
            self._prev_state = prev
            self._state_entered_at = now
            self._quiet_since = now if state in DISMISSABLE else None
            self._last_announcement = announce_state(state)

            if state == "hidden":
                self._appear_spring = motion.Spring(value=0.0, velocity=0.0, target=0.0)
            elif prev == "hidden":
                # Slight inward velocity creates a crisp critically-damped pop-in without bounce.
                self._appear_spring = motion.Spring(value=0.35, velocity=4.0, target=1.0)
            else:
                self._appear_spring.retarget(1.0)

            target_scale = {
                "listening": LISTEN_SCALE,
                "thinking": 0.96,
                "acting": 0.98,
                "success": 1.04,
            }.get(state, 1.0)
            self._scale_spring.retarget(target_scale)
            self._transition_spring = motion.Spring(value=0.0, velocity=0.0, target=1.0)

        self._level_spring.retarget(float(self.controller.level))

        if self.reduced_motion:
            appear = 1.0 if state != "hidden" else 0.0
            smooth_scale = self._scale_spring.target
            smooth_level = float(level)
            transition_p = 1.0
        else:
            if dt > 0.0:
                appear = self._appear_spring.step(dt, stiffness=260.0)
                smooth_scale = self._scale_spring.step(dt, stiffness=220.0)
                smooth_level = self._level_spring.step(dt, stiffness=420.0)
                transition_p = self._transition_spring.step(dt, stiffness=240.0)
                self._spin_phase = (
                    self._spin_phase + live3d.spin_rate_for(state, smooth_level) * dt
                ) % (math.tau * 100.0)
            else:
                appear = self._appear_spring.target if state_changed else self._appear_spring.value
                smooth_scale = self._scale_spring.target if state_changed else self._scale_spring.value
                smooth_level = self._level_spring.target if state_changed else self._level_spring.value
                transition_p = 1.0 if state_changed else self._transition_spring.value

        state_age = max(0.0, now - self._state_entered_at)
        changed = force or state_changed or (level != self._drawn_level) or (self._step != self._drawn_step)
        should_animate = (
            state != "hidden"
            and not self.reduced_motion
            and dt > 0.0
            and (
                look(state).animated
                or state in ("handoff", "awaiting_approval")
                or not self._appear_spring.settled()
                or not self._scale_spring.settled()
                or not self._transition_spring.settled()
                or not self._level_spring.settled()
                or (state == "success" and state_age < 1.2)
                or (state == "error" and state_age < 0.45)
            )
        )
        if not changed and not should_animate:
            return

        if hasattr(self.window, "set_motion_state"):
            self.window.set_motion_state(
                appear=appear,
                scale_override=smooth_scale,
                smooth_level=smooth_level,
                prev_state=self._prev_state,
                transition_p=transition_p,
                state_age=state_age,
                spin_phase=self._spin_phase,
            )

        elapsed = now - self._started_at
        self.window.render(
            state,
            level=level,
            step=self._step,
            reduced_motion=self.reduced_motion,
            t=elapsed,
        )
        self.controller.mark_drawn()
        self._drawn_state = state
        self._drawn_level = level
        self._drawn_step = self._step

    def _should_dismiss(self, state: OrbState) -> bool:
        """Whether this state has been quiet long enough to scale away.

        Never dismisses an approval or a handoff: those exist precisely because the orb needs to
        stay on screen until a person answers. Never dismisses `hidden`, which is already gone.
        """
        if state not in DISMISSABLE or self._quiet_since is None:
            return False
        return (self._clock() - self._quiet_since) >= IDLE_DISMISS_S

    def run_forever(self, *, max_seconds: float | None = None) -> None:
        """The loop the web view calls once its event loop is running.

        Everything that needs the loop - knowing the screen, moving the window - happens here rather
        than at creation. `max_seconds` exists for tests; the app never passes it.
        """
        screen = primary_screen()
        if screen is not None:
            self.window.reposition(screen)
        self.tick(force=True)
        deadline = None if max_seconds is None else time.monotonic() + max_seconds
        while True:
            t0 = time.monotonic()
            if hasattr(self.window, "pump_events"):
                self.window.pump_events()
            self.tick()
            now_after = time.monotonic()
            if deadline is not None and now_after >= deadline:
                return
            work_dt = now_after - t0
            idle_orb = self.controller.state in ("hidden", "idle") and self.controller.pending is None
            target_sleep = 0.06 if idle_orb else FRAME_INTERVAL_S
            time.sleep(max(0.002, target_sleep - work_dt))


def _foreground() -> int:
    """The window that has focus right now, or 0. Never raises."""
    if sys.platform != "win32":
        return 0
    try:
        import ctypes

        return int(ctypes.windll.user32.GetForegroundWindow() or 0)
    except Exception:
        return 0


def _refocus(hwnd: int) -> None:
    """Give focus back to the window the user was in. Best effort; never raises."""
    if sys.platform != "win32" or not hwnd:
        return
    try:
        import ctypes

        ctypes.windll.user32.SetForegroundWindow(hwnd)
    except Exception:
        log.debug("could not return focus to window %s", hwnd, exc_info=True)
