"""Offscreen rendering of the orb, one PNG frame at a time (T4.2).

T4.2's "Done when" is "offscreen render test for every state", which means the orb must be drawable
without a window, a display or a GUI event loop. Pillow is already installed (it is what easyocr
pulls in), so this is rung 5 of the ladder.

Geometry is the part that earned the most attention. A 56 px circle with rings drawn outside it has
almost no slack, and the first version clipped its listening ring at the left and right edges -
visible only in a rendered screenshot, not in a pixel count. So every reachable element's outer
factor is named in one table, the body radius is derived by dividing by it, and a test asserts that
no pixel touches the frame border for any state at any audio level.

What is *not* here: any notion of time passing. `render` takes the elapsed seconds and returns an
image; the caller owns the clock. That is what makes the budget test honest - it measures the
decision and the draw, not a sleep loop.
"""

from __future__ import annotations

import math

from PIL import Image, ImageDraw

from . import motion
from .spec import (
    BACKGROUND,
    BORDER,
    BORDER_PX,
    OrbState,
    look,
    scaled_size,
)

# Supersampling factor for the circle's edge. Pillow has no antialiased ellipse, so the orb is drawn
# at 4x and box-filtered down. 4 is the smallest factor that makes a 1.5 px border read as a line
# rather than a staircase; below that the border shimmers as the circle breathes.
SUPERSAMPLE = 4

# Glyph proportions, as fractions of the circle's radius. Kept together so a glyph cannot be drawn
# larger than its border.
GLYPH_RADIUS = 0.34

# The outermost radius each element reaches, as a multiple of the body radius. Everything drawn
# outside the body appears here; nothing is allowed to compute its own reach separately, because a
# number that lives in two places drifts, and the frame edge is unforgiving.
REACH_RING = 1.18        # listening's second ring sits at +18 % of the body
REACH_ORBIT = 1.06       # thinking's travelling arc
REACH_RIPPLE = 1.45      # success's expanding pulse at its widest, before it has fully faded
RIPPLE_SPREAD = 0.30     # how far the speaking ring is pushed by a full-scale reply
BODY_FACTOR = 0.86       # how much of the frame the body may use when nothing is drawn outside it

# Glyph marker for the state that draws no glyph at all.
_CUE_REACH = {
    "double": REACH_RING,
    "dashed": 1.0,
    "solid": 1.0,
    "counter": 1.0,
    "glyph": 1.0,
    "none": 1.0,
}


def render(
    state: OrbState = "idle",
    t: float = 0.0,
    *,
    dpi: float = 1.0,
    reduced_motion: bool = False,
    level: float = 0.0,
    step: tuple[int, int] | None = None,
    appear: float = 1.0,
) -> Image.Image:
    """One frame of the orb, RGBA, transparent outside the circle.

    `level` is the live microphone or speech amplitude, 0..1, for listening and speaking. `step` is
    the (done, total) counter for the acting state. `appear` is the 0..1 scale from
    `motion.appear_fraction`; 1.0 means fully arrived.
    """
    style = look(state)
    if state == "hidden":
        # A fully transparent frame of the right size, so the window can keep its geometry and the
        # first real state costs a repaint rather than a window creation (T4.4's 150 ms).
        size = scaled_size(dpi, "idle")
        return Image.new("RGBA", (size, size), (0, 0, 0, 0))

    size = scaled_size(dpi, state)
    big = size * SUPERSAMPLE
    canvas = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)

    # The pulse is the motion the plan names by state, so it is looked up rather than passed in: a
    # caller cannot ask for "a speaking orb that does not move its wave".
    #
    # The audio level does **not** scale the body. The plan says the ring pulses with live mic RMS and
    # the ripples follow the reply's amplitude; scaling the body instead made the circle grow into
    # the frame edge at the loudest moment, which the edge test caught.
    scale, rate = (motion.reduced_frame(state) if reduced_motion else motion.profile(state))
    animate = style.animated and not reduced_motion
    if animate:
        scale *= motion.breath(t, rate, amount=0.03 if state == "idle" else 0.02)
    scale *= appear

    centre = big / 2 + (motion.shake(t) * SUPERSAMPLE if state == "error" and animate else 0.0)
    reach = _reach(style.border, state, level if animate else 0.0)
    radius = (big / 2) * (BODY_FACTOR / reach) * scale
    if radius <= 0:
        return Image.new("RGBA", (size, size), (0, 0, 0, 0))

    _draw_body(draw, centre, radius, style.accent)
    _draw_border(draw, centre, radius, style.border, style.accent, level if animate else 0.0)
    if style.glyph:
        _draw_glyph(draw, centre, radius, style.glyph, style.accent)
    if style.border == "counter" and step:
        _draw_counter(draw, centre, radius, step)
    if state == "thinking" and animate:
        _draw_orbit(draw, centre, radius, t, style.accent)
    if state == "success" and animate:
        _draw_expanding(draw, centre, radius, motion.ripple(t), style.accent)
    if state == "speaking" and animate and level > 0:
        # Driven by the reply's own envelope, which is what `speech.level` reports: the ring's radius
        # is the sound, so a quiet syllable makes a small ring and a loud one reaches out.
        _draw_expanding(draw, centre, radius, 1.0 + RIPPLE_SPREAD * _clamp(level), style.accent)

    return canvas.resize((size, size), Image.Resampling.LANCZOS)


def _reach(cue: str, state: OrbState, level: float) -> float:
    """The largest multiple of the body radius this frame will draw, so the body can reserve it.

    `speaking` grows with the level, so its reach is computed rather than tabulated - otherwise a
    loud reply would clip a ring that a quiet one fits.
    """
    reach = _CUE_REACH.get(cue, 1.0)
    if state == "success":
        reach = max(reach, REACH_RIPPLE)
    if state == "speaking" and level > 0:
        reach = max(reach, 1.0 + RIPPLE_SPREAD * _clamp(level))
    return max(1.0, reach)


def _clamp(value: float) -> float:
    return max(0.0, min(1.0, value))


def _draw_body(draw: ImageDraw.ImageDraw, centre: float, radius: float, accent: tuple[int, int, int]) -> None:
    """The black disc, tinted very slightly by the accent so a large orb is not a dead pixel."""
    tint = tuple(int(BACKGROUND[i] + (accent[i] - BACKGROUND[i]) * 0.06) for i in range(3))
    draw.ellipse((centre - radius, centre - radius, centre + radius, centre + radius), fill=(*tint, 255))


def _draw_border(draw: ImageDraw.ImageDraw, centre: float, radius: float, cue: str,
                 accent: tuple[int, int, int], level: float = 0.0) -> None:
    """White border plus the non-colour cue. The cue is drawn whether or not motion is allowed."""
    width = max(1, round(BORDER_PX * SUPERSAMPLE))
    if cue == "none":
        return
    if cue == "dashed":
        _dashed_ellipse(draw, centre, radius, width, (*BORDER, 255))
        return
    draw.ellipse((centre - radius, centre - radius, centre + radius, centre + radius),
                 outline=(*BORDER, 255), width=width)
    if cue == "double":
        # A second ring outside the first: legible as "two lines" in a screenshot and to a colour-
        # blind user, and it is the plan's stated listening cue. The microphone level moves this ring
        # outward, which is the plan's "pulses with live mic RMS" - the body stays put.
        spread = (REACH_RING - 1.0) * (0.35 + 0.65 * _clamp(level))
        outer = radius * (1.0 + spread)
        draw.ellipse((centre - outer, centre - outer, centre + outer, centre + outer),
                     outline=(*accent, 255), width=max(1, width // 2))


def _dashed_ellipse(draw: ImageDraw.ImageDraw, centre: float, radius: float, width: int,
                    colour: tuple[int, int, int, int]) -> None:
    """A dashed circle, drawn in segments because Pillow has no stroke dash pattern."""
    segments = 18
    for i in range(segments):
        start = (i / segments) * math.tau
        draw.arc((centre - radius, centre - radius, centre + radius, centre + radius),
                 start=math.degrees(start), end=math.degrees(start + math.tau / segments / 2),
                 fill=colour, width=width)


def _draw_glyph(draw: ImageDraw.ImageDraw, centre: float, radius: float, glyph: str,
                accent: tuple[int, int, int]) -> None:
    """The per-state shape, centred and sized from the radius rather than a font.

    Drawn as vectors rather than text on purpose: a glyph that depends on an installed font will
    differ between machines, and this is the one cue a reduced-motion user relies on.
    """
    r = radius * GLYPH_RADIUS
    colour = (*accent, 255)
    line = max(1, round(BORDER_PX * SUPERSAMPLE * 1.4))
    if glyph == "check":
        draw.line([(centre - r, centre), (centre - r * 0.2, centre + r * 0.7), (centre + r, centre - r * 0.7)],
                  fill=colour, width=line, joint="curve")
    elif glyph == "cross":
        draw.line([(centre - r * 0.8, centre - r * 0.8), (centre + r * 0.8, centre + r * 0.8)],
                  fill=colour, width=line)
        draw.line([(centre - r * 0.8, centre + r * 0.8), (centre + r * 0.8, centre - r * 0.8)],
                  fill=colour, width=line)
    elif glyph == "!":
        draw.line([(centre, centre - r), (centre, centre + r * 0.25)], fill=colour, width=line)
        dot = r * 0.18
        draw.ellipse((centre - dot, centre + r * 0.55 - dot, centre + dot, centre + r * 0.55 + dot), fill=colour)
    elif glyph == "wave":
        # Three vertical bars of different heights, the visual twin of the spoken reply.
        for offset, height in ((-0.55, 0.45), (0.0, 0.9), (0.55, 0.6)):
            x = centre + r * offset
            draw.line([(x, centre - r * height), (x, centre + r * height)], fill=colour, width=line)
    elif glyph == "hand":
        # An open palm reduced to five rays: unmistakable at 56 px and still a shape, not a word.
        for i in range(5):
            angle = math.pi + (i / 4) * math.pi
            draw.line([(centre, centre + r * 0.35),
                       (centre + math.cos(angle) * r * 0.9, centre + r * 0.35 + math.sin(angle) * r * 0.9)],
                      fill=colour, width=line)
    else:
        raise ValueError(f"unknown orb glyph: {glyph!r}")


def _draw_counter(draw: ImageDraw.ImageDraw, centre: float, radius: float, step: tuple[int, int]) -> None:
    """The acting state's step counter, drawn as ticks rather than numerals.

    Numerals need a font, and the plan asks for a counter, not for readable text at 56 px. Ticks with
    the completed ones filled convey the same thing without a font dependency.
    """
    done, total = step
    total = max(1, total)
    span = radius * 1.1
    for i in range(total):
        x = centre - span / 2 + (span / (total - 1 if total > 1 else 1)) * i
        dot = radius * 0.07
        box = (x - dot, centre - dot, x + dot, centre + dot)
        if i < done:
            draw.ellipse(box, fill=(255, 255, 255, 255))
        else:
            draw.ellipse(box, outline=(255, 255, 255, 160), width=max(1, round(dot / 2)))


def _draw_orbit(draw: ImageDraw.ImageDraw, centre: float, radius: float, t: float,
                accent: tuple[int, int, int]) -> None:
    """The thinking state's ~90-degree arc at ~270 deg/s, the plan's number."""
    angle = (t * math.tau * 0.75) % math.tau
    ring = radius * REACH_ORBIT
    draw.arc((centre - ring, centre - ring, centre + ring, centre + ring),
             start=math.degrees(angle), end=math.degrees(angle + math.pi / 2),
             fill=(*accent, 255), width=max(1, round(BORDER_PX * SUPERSAMPLE)))


def _draw_expanding(draw: ImageDraw.ImageDraw, centre: float, radius: float, factor: float,
                    accent: tuple[int, int, int]) -> None:
    """One outward ring whose alpha falls to zero exactly when it reaches REACH_RIPPLE.

    Alpha is scaled by the remaining headroom to the reserved reach rather than by a fixed divisor.
    An earlier version faded over a hard-coded 0.9 and was therefore still opaque at the frame
    border - the clipping the edge test then found.
    """
    if factor <= 1.0:
        return
    headroom = max(0.01, REACH_RIPPLE - 1.0)
    remaining = max(0.0, 1.0 - (factor - 1.0) / headroom)
    alpha = int(255 * remaining * remaining)
    if alpha <= 0:
        return
    ring = radius * min(factor, REACH_RIPPLE)
    draw.ellipse((centre - ring, centre - ring, centre + ring, centre + ring),
                 outline=(*accent, alpha), width=max(1, round(BORDER_PX * SUPERSAMPLE)))
