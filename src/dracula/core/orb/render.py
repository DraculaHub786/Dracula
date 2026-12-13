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
    EMBER,
    EMBER_HI,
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
REACH_ORBIT = 1.06       # thinking's travelling arc / corner marks
REACH_RIPPLE = 1.45      # success's expanding pulse at its widest, before it has fully faded
RIPPLE_SPREAD = 0.30     # how far the speaking ring is pushed by a full-scale reply
BODY_FACTOR = 0.86       # how much of the frame the body may use when nothing is drawn outside it

# Glyph marker for the state that draws no glyph at all.
_CUE_REACH = {
    "double": REACH_RING,
    "dashed": REACH_ORBIT,
    "solid": 1.0,
    "counter": REACH_ORBIT,
    "glyph": REACH_ORBIT,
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
    """One frame of the orb, RGBA, transparent outside the circle (Phase C4.1 / DEC-018)."""
    style = look(state)
    if state == "hidden":
        size = scaled_size(dpi, "idle")
        return Image.new("RGBA", (size, size), (0, 0, 0, 0))

    size = scaled_size(dpi, state)
    big = size * SUPERSAMPLE
    canvas = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)

    scale, rate = (motion.reduced_frame(state) if reduced_motion else motion.profile(state))
    animate = style.animated and not reduced_motion
    if animate:
        scale *= motion.breath(t, rate, amount=0.03 if state == "idle" else 0.02)
    scale *= appear

    cy = big / 2
    cx = big / 2 + (motion.shake(t) * SUPERSAMPLE if state == "error" and animate else 0.0)
    reach = _reach(style.border, state, level if animate else 0.0)
    radius = (big / 2) * (BODY_FACTOR / reach) * scale
    if radius <= 0:
        return Image.new("RGBA", (size, size), (0, 0, 0, 0))

    _draw_body(canvas, draw, cx, cy, radius, state, style.accent)
    _draw_state_underlay(draw, cx, cy, radius, state, style.accent)
    # Design Guide Rule #6: ember crescent is brand only — 100 % on idle, 30 % on active states, never on error.
    if state != "error":
        ember_alpha = 1.0 if state == "idle" else 0.30
        _draw_ember_crescent(canvas, cx, cy, radius, ember_alpha)

    _draw_border(draw, cx, cy, radius, style.border, style.accent, level if animate else 0.0, t if animate else 0.0)
    if style.glyph:
        _draw_glyph(draw, cx, cy, radius, style.glyph, style.accent, level if animate else 0.0, t if animate else 0.0)
    if style.border == "counter":
        _draw_counter(draw, cx, cy, radius, step or (1, 3), style.accent)
    if state == "thinking":
        _draw_typing_dots(draw, cx, cy, radius, t if animate else 0.0, style.accent)
        if animate:
            _draw_orbit(draw, cx, cy, radius, t, style.accent)
    if state == "awaiting_approval":
        _draw_corner_marks(draw, cx, cy, radius, style.accent)
    if state == "success" and animate:
        _draw_expanding(draw, cx, cy, radius, motion.ripple(t), style.accent)
    if state == "speaking" and animate and level > 0:
        _draw_expanding(draw, cx, cy, radius, 1.0 + RIPPLE_SPREAD * _clamp(level), style.accent)

    out = canvas.resize((size, size), Image.Resampling.LANCZOS)
    # Prevent Lanczos premultiplied-alpha rounding from ever emitting (0, 255, 0) key-colour pixels.
    raw = bytearray(out.tobytes("raw", "RGBA"))
    changed = False
    for idx in range(0, len(raw), 4):
        if raw[idx + 3] == 0:
            if raw[idx] or raw[idx + 1] or raw[idx + 2]:
                raw[idx] = raw[idx + 1] = raw[idx + 2] = 0
                changed = True
        elif raw[idx] == 0 and raw[idx + 1] == 255 and raw[idx + 2] == 0:
            raw[idx + 1] = 254
            changed = True
    return Image.frombytes("RGBA", out.size, bytes(raw)) if changed else out


def _reach(cue: str, state: OrbState, level: float) -> float:
    reach = _CUE_REACH.get(cue, 1.0)
    if state == "success":
        reach = max(reach, REACH_RIPPLE)
    if state == "speaking" and level > 0:
        reach = max(reach, 1.0 + RIPPLE_SPREAD * _clamp(level))
    return max(1.0, reach)


def _clamp(value: float) -> float:
    return max(0.0, min(1.0, value))


def _draw_body(
    canvas: Image.Image,
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    radius: float,
    state: OrbState,
    accent: tuple[int, int, int],
) -> None:
    """Dark glass sphere (`#050505` void, subtle crimson body tint on error, specular top-left sheen)."""
    if state == "error":
        tint = (42, 7, 10)
    else:
        tint = tuple(int(BACKGROUND[i] + (accent[i] - BACKGROUND[i]) * 0.06) for i in range(3))
    draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), fill=(*tint, 255))

    # Top-left soft specular crescent (glass cue, kept clipped cleanly inside the body).
    hx, hy = cx - radius * 0.22, cy - radius * 0.24
    hr = radius * 0.62
    sheen = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    sdraw = ImageDraw.Draw(sheen)
    sdraw.ellipse((hx - hr, hy - hr, hx + hr, hy + hr), fill=(255, 255, 255, 24))
    mask = Image.new("L", canvas.size, 0)
    mdraw = ImageDraw.Draw(mask)
    mdraw.ellipse((cx - radius * 0.90, cy - radius * 0.90, cx + radius * 0.90, cy + radius * 0.90), fill=255)
    sheen_clipped = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    sheen_clipped.paste(sheen, (0, 0), mask)
    canvas.alpha_composite(sheen_clipped)


def _draw_ember_crescent(canvas: Image.Image, cx: float, cy: float, radius: float, opacity: float) -> None:
    """Dracula signature lower-right crimson eclipse crescent (#D4142E / #FF465C)."""
    a = 0.80 * radius
    offset = 0.20 * radius
    b = math.sqrt(a * a + offset * offset + 2 * a * offset * math.cos(math.radians(65)))
    shift = offset / math.sqrt(2)

    cres_mask = Image.new("L", canvas.size, 0)
    cd = ImageDraw.Draw(cres_mask)
    cd.ellipse((cx - a, cy - a, cx + a, cy + a), fill=255)
    cd.ellipse((cx - shift - b, cy - shift - b, cx - shift + b, cy - shift + b), fill=0)

    ember_layer = Image.new("RGBA", canvas.size, (*EMBER, round(235 * opacity)))
    base_layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    base_layer.paste(ember_layer, (0, 0), cres_mask)
    canvas.alpha_composite(base_layer)

    hi_mask = Image.new("L", canvas.size, 0)
    hd = ImageDraw.Draw(hi_mask)
    hd.ellipse((cx - a, cy - a, cx + a, cy + a), fill=255)
    hd.ellipse((cx - shift * 1.35 - b, cy - shift * 1.35 - b, cx - shift * 1.35 + b, cy - shift * 1.35 + b), fill=0)
    hi_layer = Image.new("RGBA", canvas.size, (*EMBER_HI, round(125 * opacity)))
    hi_comp = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    hi_comp.paste(hi_layer, (0, 0), hi_mask)
    canvas.alpha_composite(hi_comp)


def _draw_state_underlay(
    draw: ImageDraw.ImageDraw, cx: float, cy: float, radius: float, state: OrbState, accent: tuple[int, int, int]
) -> None:
    if state == "handoff":
        _dashed_ellipse(draw, cx, cy, radius * 0.80, max(1, round(radius * 0.028)), (*accent, 165), segments=28)
    elif state == "error":
        draw.ellipse(
            (cx - radius * 0.88, cy - radius * 0.88, cx + radius * 0.88, cy + radius * 0.88),
            outline=(*accent, 110),
            width=max(1, round(radius * 0.02)),
        )


def _draw_border(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    radius: float,
    cue: str,
    accent: tuple[int, int, int],
    level: float = 0.0,
    t: float = 0.0,
) -> None:
    """White border plus the non-colour cue. The cue is drawn whether or not motion is allowed."""
    width = max(1, round(BORDER_PX * SUPERSAMPLE))
    if cue == "none":
        return
    if cue == "dashed":
        _dashed_ellipse(draw, cx, cy, radius, width, (*BORDER, 255), phase=t * 0.9)
        return
    draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), outline=(*BORDER, 255), width=width)
    if cue == "double":
        spread = (REACH_RING - 1.0) * (0.35 + 0.65 * _clamp(level))
        outer = radius * (1.0 + spread)
        draw.ellipse((cx - outer, cy - outer, cx + outer, cy + outer), outline=(*accent, 255), width=max(1, width // 2))


def _dashed_ellipse(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    radius: float,
    width: int,
    colour: tuple[int, int, int, int],
    *,
    segments: int = 20,
    phase: float = 0.0,
) -> None:
    for i in range(segments):
        start = phase + (i / segments) * math.tau
        draw.arc(
            (cx - radius, cy - radius, cx + radius, cy + radius),
            start=math.degrees(start),
            end=math.degrees(start + math.tau / segments * 0.54),
            fill=colour,
            width=width,
        )


def _draw_glyph(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    radius: float,
    glyph: str,
    accent: tuple[int, int, int],
    level: float = 0.0,
    t: float = 0.0,
) -> None:
    """The per-state shape, centred and sized from the radius."""
    r = radius * GLYPH_RADIUS
    colour = (*accent, 255)
    line = max(1, round(BORDER_PX * SUPERSAMPLE * 1.4))
    if glyph == "check":
        draw.line([(cx - r, cy), (cx - r * 0.2, cy + r * 0.7), (cx + r, cy - r * 0.7)],
                  fill=colour, width=line, joint="curve")
    elif glyph == "cross":
        draw.line([(cx - r * 0.8, cy - r * 0.8), (cx + r * 0.8, cy + r * 0.8)], fill=colour, width=line)
        draw.line([(cx - r * 0.8, cy + r * 0.8), (cx + r * 0.8, cy - r * 0.8)], fill=colour, width=line)
    elif glyph == "!":
        draw.line([(cx, cy - r), (cx, cy + r * 0.25)], fill=colour, width=line)
        dot = r * 0.18
        draw.ellipse((cx - dot, cy + r * 0.55 - dot, cx + dot, cy + r * 0.55 + dot), fill=colour)
    elif glyph == "wave":
        # 5-bar waveform from orb_core.py / Design Guide §States.
        bar_w = max(1, round(BORDER_PX * SUPERSAMPLE * 1.15))
        base_heights = (0.34, 0.62, 1.0, 0.70, 0.42)
        for idx, b in enumerate(base_heights):
            wob = 0.55 + 0.45 * math.sin(t * 9.0 + idx * 1.3)
            h = r * (0.28 + 0.72 * b * (0.35 + 0.65 * _clamp(level) * wob))
            x = cx + (idx - 2) * r * 0.48
            draw.line([(x, cy - h), (x, cy + h)], fill=colour, width=bar_w)
    elif glyph == "hand":
        for i in range(5):
            angle = math.pi + (i / 4) * math.pi
            draw.line(
                [(cx, cy + r * 0.35), (cx + math.cos(angle) * r * 0.9, cy + r * 0.35 + math.sin(angle) * r * 0.9)],
                fill=colour,
                width=line,
            )
    else:
        raise ValueError(f"unknown orb glyph: {glyph!r}")


def _draw_typing_dots(
    draw: ImageDraw.ImageDraw, cx: float, cy: float, radius: float, t: float, accent: tuple[int, int, int]
) -> None:
    dot_r = radius * 0.062
    for i in (-1, 0, 1):
        dy = -0.06 * radius * math.sin(t * 6.0 - i * 0.9)
        x = cx + i * 0.20 * radius
        y = cy + dy
        draw.ellipse((x - dot_r, y - dot_r, x + dot_r, y + dot_r), fill=(*accent, 240))


def _draw_corner_marks(
    draw: ImageDraw.ImageDraw, cx: float, cy: float, radius: float, accent: tuple[int, int, int]
) -> None:
    ring = radius * REACH_ORBIT
    width = max(1, round(BORDER_PX * SUPERSAMPLE))
    for k in range(4):
        center_deg = 45 + 90 * k
        draw.arc(
            (cx - ring, cy - ring, cx + ring, cy + ring),
            start=center_deg - 11,
            end=center_deg + 11,
            fill=(*accent, 242),
            width=width,
        )


def _draw_counter(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    radius: float,
    step: tuple[int, int],
    accent: tuple[int, int, int],
) -> None:
    done, total = step
    total = max(1, total)
    ring = radius * REACH_ORBIT
    width = max(1, round(BORDER_PX * SUPERSAMPLE))
    draw.ellipse((cx - ring, cy - ring, cx + ring, cy + ring), outline=(255, 255, 255, 45), width=width)
    frac = min(1.0, max(0.0, done / total))
    if frac > 0:
        draw.arc(
            (cx - ring, cy - ring, cx + ring, cy + ring),
            start=-90,
            end=-90 + frac * 360,
            fill=(*accent, 245),
            width=width,
        )

    span = radius * 1.05
    for i in range(total):
        x = cx - span / 2 + (span / (total - 1 if total > 1 else 1)) * i
        dot = radius * 0.07
        box = (x - dot, cy - dot, x + dot, cy + dot)
        if i < done:
            draw.ellipse(box, fill=(*accent, 255))
        elif i == done:
            draw.ellipse(box, outline=(*accent, 235), width=max(1, round(dot * 0.55)))
            inner = dot * 0.42
            draw.ellipse((x - inner, cy - inner, x + inner, cy + inner), fill=(*accent, 255))
        else:
            draw.ellipse(box, outline=(255, 255, 255, 160), width=max(1, round(dot / 2)))


def _draw_orbit(draw: ImageDraw.ImageDraw, cx: float, cy: float, radius: float, t: float, accent: tuple[int, int, int]) -> None:
    """The thinking state's ~90-degree comet arc at ~270 deg/s."""
    angle = (t * math.tau * 0.75) % math.tau
    ring = radius * REACH_ORBIT
    draw.arc(
        (cx - ring, cy - ring, cx + ring, cy + ring),
        start=math.degrees(angle),
        end=math.degrees(angle + math.pi / 2),
        fill=(*accent, 255),
        width=max(1, round(BORDER_PX * SUPERSAMPLE)),
    )


def _draw_expanding(
    draw: ImageDraw.ImageDraw, cx: float, cy: float, radius: float, factor: float, accent: tuple[int, int, int]
) -> None:
    if factor <= 1.0:
        return
    headroom = max(0.01, REACH_RIPPLE - 1.0)
    remaining = max(0.0, 1.0 - (factor - 1.0) / headroom)
    alpha = int(255 * remaining * remaining)
    if alpha <= 0:
        return
    ring = radius * min(factor, REACH_RIPPLE)
    draw.ellipse((cx - ring, cy - ring, cx + ring, cy + ring), outline=(*accent, alpha), width=max(1, round(BORDER_PX * SUPERSAMPLE)))
