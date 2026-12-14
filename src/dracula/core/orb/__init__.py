"""The orb: look, motion, rendering and placement (T4.2).

The package exports its **modules** and only names that cannot collide with them. That rule is not
decorative: `nlu.detect` (T2.4) and `browser.launch` (T3.3) both broke because a package re-exported
a *function* whose name shadowed a *module* of the same name, and `from .. import launch` then bound
the function so `launch.build_plan` raised AttributeError. `render` is a function inside
`render.py`, so exporting it here under that name would repeat the mistake - the renderer is reached
as `orb.render.render(...)`, and `rendering` is the short alias for the function.

`compose` is the one entry point the window calls: it takes a state and the live inputs and returns
PNG bytes for the webview to draw.
"""

from __future__ import annotations

import io

from PIL import Image

from . import card, card_actions, card_render, motion, position, render, spec, window
from .spec import LOOKS, OrbState, scaled_size
from .window import OrbHost, OrbWindow

__all__ = [
    "LOOKS", "OrbHost", "OrbState", "OrbWindow", "card", "card_actions", "card_render", "compose",
    "compose_card", "motion", "position", "render", "rendering", "size_for", "spec", "window",
]

# `rendering` is the same function as `render.render`, exported under a name that cannot shadow the
# module. Callers that want the image rather than the bytes use this.
rendering = render.render


def compose(
    state: OrbState = "idle",
    t: float = 0.0,
    *,
    dpi: float = 1.0,
    reduced_motion: bool = False,
    level: float = 0.0,
    step: tuple[int, int] | None = None,
    appear: float = 1.0,
    with_glow: bool = False,
) -> bytes:
    """One frame as PNG bytes, transparent outside the circle.

    Defaults to ``with_glow=False`` at ``scaled_size(dpi, state)`` so the Win32
    ``pywebview`` colour-key path has no semi-transparent green halo; per-pixel
    alpha surfaces (Linux GTK3 ARGB and Win32 layered selftest) call
    ``render.render(..., with_glow=True)``.
    """
    frame_size = None if with_glow else scaled_size(dpi, state)
    image: Image.Image = render.render(
        state,
        t,
        dpi=dpi,
        reduced_motion=reduced_motion,
        level=level,
        step=step,
        appear=appear,
        with_glow=with_glow,
        frame_size=frame_size,
    )
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=False)
    return buffer.getvalue()


def size_for(state: OrbState = "idle", dpi: float = 1.0) -> int:
    """The side length a window must reserve for this state, so listening growth is not clipped."""
    return max(scaled_size(dpi, s) for s in (state, "listening"))


def compose_card(approval: card.ApprovalCard, *, dpi: float = 1.0) -> bytes:
    """The approval card as PNG bytes, for the same webview the orb draws into (T4.3).

    The second entry point the window calls. The orb is a circle the host draws into a square; the
    card is a rectangle of its own height, so a window showing it must resize - `height_for` is how it
    knows the height before a frame exists.

    Putting this here rather than in the window means the whole path from an `approval.request` to
    pixels is testable without a display, which is the property T4.2 was built around.
    """
    image: Image.Image = card_render.render_card(approval, dpi=dpi)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=False)
    return buffer.getvalue()
