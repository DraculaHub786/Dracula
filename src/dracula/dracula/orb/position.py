"""Where the orb sits, and why it is clamped (T4.2).

The plan: "Default bottom-right of the primary monitor, 24 px margin, draggable, position remembered,
double-click resets, survives resolution changes."

"Survives resolution changes" is the clause with teeth. A remembered position is two numbers in a
settings store; if the user drags the orb to the far right of a 2560-wide monitor and later docks a
laptop to a 1366-wide panel, that position is off-screen and the orb is invisible with no way to
find it. So the remembered point is never trusted as-is: it is clamped to the current screen before
use, and `clamp` is the only way a point becomes a position.
"""

from __future__ import annotations

from dataclasses import dataclass

# The plan's 24 px margin from the screen edge.
MARGIN_PX = 24


@dataclass(frozen=True)
class Rect:
    """A screen's usable area, in pixels. Named fields so a call site cannot swap width and height."""

    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return self.right - self.left

    @property
    def height(self) -> int:
        return self.bottom - self.top


def default_box(screen: Rect, width: int, height: int, margin: int = MARGIN_PX) -> tuple[int, int]:
    """Bottom-right of `screen`, `margin` from both edges, for a `width` x `height` window."""
    x = screen.right - width - margin
    y = screen.bottom - height - margin
    return clamp_box(x, y, screen, width, height, margin)


def default(screen: Rect, orb_px: int, margin: int = MARGIN_PX) -> tuple[int, int]:
    """`default_box` for the square orb."""
    return default_box(screen, orb_px, orb_px, margin)


def clamp_box(x: int, y: int, screen: Rect, width: int, height: int,
              margin: int = MARGIN_PX) -> tuple[int, int]:
    """Keep a window of `width` x `height` fully on this screen, inside the margin where possible.

    Both ends are clamped, not just the right and bottom: a window dragged past the top-left on a
    multi-monitor setup comes back with a negative coordinate, and a negative position is just as
    invisible as one past the right edge.

    When the screen is smaller than the window plus both margins the margins cannot be honoured, so
    the window is centred instead - visible and slightly cramped beats hidden and tidy.

    Width and height are separate because the window is **not** reliably square. Measured on
    pywebview 6.2.1 / WebView2: asking for 68x68 gives a window 118 logical px wide and 68 tall. A
    frameless WinForms window keeps a minimum width around 118 px that switching `FormBorderStyle` to
    `None` does not give back, while the height is honoured exactly. Clamping a 118 px window by the
    68 px orb size put its right edge 50 px past the screen edge - which is how the orb ended up
    clipped off the bottom-right corner.
    """
    min_x = screen.left + margin
    min_y = screen.top + margin
    max_x = screen.right - width - margin
    max_y = screen.bottom - height - margin
    if max_x < min_x:
        max_x = min_x = screen.left + max(0, (screen.width - width) // 2)
    if max_y < min_y:
        max_y = min_y = screen.top + max(0, (screen.height - height) // 2)
    return max(min_x, min(x, max_x)), max(min_y, min(y, max_y))


def clamp(x: int, y: int, screen: Rect, orb_px: int, margin: int = MARGIN_PX) -> tuple[int, int]:
    """`clamp_box` for the square orb."""
    return clamp_box(x, y, screen, orb_px, orb_px, margin)


def load_box(saved: tuple[int, int] | None, screen: Rect, width: int, height: int,
             margin: int = MARGIN_PX) -> tuple[int, int]:
    """The position to use: the remembered one, clamped, or the default if nothing was saved."""
    if saved is None:
        return default_box(screen, width, height, margin)
    return clamp_box(saved[0], saved[1], screen, width, height, margin)


def load(saved: tuple[int, int] | None, screen: Rect, orb_px: int,
         margin: int = MARGIN_PX) -> tuple[int, int]:
    """`load_box` for the square orb."""
    return load_box(saved, screen, orb_px, orb_px, margin)


def moved(from_pos: tuple[int, int], to_pos: tuple[int, int], threshold: int = 2) -> bool:
    """Whether a drag moved far enough to be worth saving.

    A click is a drag of zero pixels, and some window managers report a one-pixel move on a
    double-click. Saving on those would overwrite the remembered position with the place a click
    happened to land, which is how "it keeps moving on its own" bugs start.
    """
    return abs(from_pos[0] - to_pos[0]) > threshold or abs(from_pos[1] - to_pos[1]) > threshold
