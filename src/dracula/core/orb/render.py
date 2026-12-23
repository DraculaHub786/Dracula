"""Offscreen rendering of the orb, one PNG frame at a time (T4.2 / R2.2).

Pure Pillow 4x-supersampled port of ``design/tools/orb_core.py`` (`DEC-018`):
analytic radial glow (when ``with_glow=True`` for per-pixel alpha surfaces),
obsidian body with top-left glass specular crescent, crimson `#D4142E` ember
crescent, 16-segment tapering comet tail for ``thinking``, reactive
``listening`` pulse ring, 5-bar ``speaking`` wave, open-palm ``handoff`` glyph,
step-progress ``acting`` track, and horizontal ``error`` shake.
"""

from __future__ import annotations

import functools
import itertools
import math

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from . import motion
from .spec import (
    BACKGROUND,
    BORDER,
    BORDER_PX,
    EMBER,
    EMBER_HI,
    LISTEN_SCALE,
    SIZE_PX,
    OrbState,
    look,
    scaled_size,
)

SUPERSAMPLE = 4
GLYPH_RADIUS = 0.34

REACH_RING = 1.18
REACH_ORBIT = 1.06
REACH_RIPPLE = 1.45
RIPPLE_SPREAD = 0.30
BODY_FACTOR = 0.86

_CUE_REACH = {
    "double": REACH_RING,
    "dashed": REACH_ORBIT,
    "solid": 1.0,
    "counter": REACH_ORBIT,
    "glyph": REACH_ORBIT,
    "none": 1.0,
}

_GLOW_ALPHA = {
    "listening": 0.22,
    "thinking": 0.22,
    "acting": 0.22,
    "speaking": 0.18,
    "awaiting_approval": 0.30,
    "handoff": 0.26,
    "success": 0.30,
    "error": 0.28,
}


def _clamp(value: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, float(value)))


def _reach(cue: str, state: OrbState, level: float) -> float:
    if state == "speaking":
        return 1.0 + RIPPLE_SPREAD * _clamp(level)
    return _CUE_REACH.get(cue, 1.0)


def _capsule(draw: ImageDraw.ImageDraw, p0: tuple[float, float], p1: tuple[float, float], width: float, fill: tuple[int, int, int, int]) -> None:
    """Line segment with semicircular end caps."""
    w = max(1, round(width))
    draw.line([p0, p1], fill=fill, width=w)
    r = w / 2.0
    for px, py in (p0, p1):
        draw.ellipse((px - r, py - r, px + r, py + r), fill=fill)


def _polyline(draw: ImageDraw.ImageDraw, pts: list[tuple[float, float]], width: float, fill: tuple[int, int, int, int]) -> None:
    for a, b in itertools.pairwise(pts):
        _capsule(draw, a, b, width, fill)


def _radial_gradient_lut(side: int, cx: float, cy: float, lut: list[int]) -> Image.Image:
    """Build a C-accelerated grayscale radial mask centered at `(cx, cy)` mapped through `lut`."""
    # Image.radial_gradient("L") is 256x256 with center=0 and edge radius=128 reaching value 255.
    # Upscale/position it so value 255 hits `side / 2` radius cleanly around `(cx, cy)`.
    base = Image.radial_gradient("L").point(lut)
    out = Image.new("L", (side, side), 0)
    resized = base.resize((side, side), Image.Resampling.BILINEAR)
    dx = round(cx - side / 2)
    dy = round(cy - side / 2)
    out.paste(resized, (dx, dy))
    return out


def _draw_glow(
    canvas: Image.Image,
    cx: float,
    cy: float,
    radius: float,
    color: tuple[int, int, int],
    alpha: float,
    *,
    edge_fade_px: float,
) -> None:
    """Analytic radial outer glow clipped to 0 at canvas borders (`orb_core.glow`)."""
    side = canvas.width
    half = side / 2.0
    sigma = max(1.0, side * (46.0 / 1024.0))
    fade = max(2.0, edge_fade_px)
    max_dist = half * math.sqrt(2.0)
    lut: list[int] = []
    for i in range(256):
        # radial_gradient("L") hits 181 at side/2 edge midpoint and 255 at corner (`half * sqrt(2)`).
        dist = (i / 255.0) * max_dist
        val = math.exp(-max(dist - radius, 0.0) / sigma) * _clamp((half - dist) / fade)
        lut.append(max(0, min(255, round(val * _clamp(alpha) * 255))))
    mask = _radial_gradient_lut(side, cx, cy, lut)
    layer = Image.new("RGBA", (side, side), (*color, 0))
    layer.putalpha(mask)
    canvas.alpha_composite(layer)


@functools.lru_cache(maxsize=24)
def _cached_body_layer(side: int, dx_q: float, dy_q: float, r_q: float, state: OrbState) -> Image.Image:
    """Render static obsidian body + vignette + glass specular layer once per quantized geometry."""
    layer = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    _draw_body_uncached(layer, side / 2.0 + dx_q, side / 2.0 + dy_q, r_q, state)
    return layer


def _draw_body(
    canvas: Image.Image,
    cx: float,
    cy: float,
    radius: float,
    state: OrbState,
) -> None:
    """Obsidian circle with top-left depth gradient, edge vignette, and blurred specular crescent."""
    side = canvas.width
    dx_q = round(cx - side / 2.0, 2)
    dy_q = round(cy - side / 2.0, 2)
    r_q = round(radius, 2)
    canvas.alpha_composite(_cached_body_layer(side, dx_q, dy_q, r_q, state))


def _draw_body_uncached(
    canvas: Image.Image,
    cx: float,
    cy: float,
    radius: float,
    state: OrbState,
) -> None:
    """Compute obsidian circle + vignette + specular mask into `canvas`."""
    side = canvas.width
    hi_rgb = (30, 31, 38)
    lo_rgb = BACKGROUND
    if state == "error":
        hi_rgb = (
            round(hi_rgb[0] * 0.55 + 60 * 0.45),
            round(hi_rgb[1] * 0.55 + 8 * 0.45),
            round(hi_rgb[2] * 0.55 + 12 * 0.45),
        )
        lo_rgb = (
            round(lo_rgb[0] * 0.70 + 60 * 0.30),
            round(lo_rgb[1] * 0.70 + 8 * 0.30),
            round(lo_rgb[2] * 0.70 + 12 * 0.30),
        )

    # Disc mask (solid body edge at 4x supersample).
    body_mask = Image.new("L", (side, side), 0)
    ImageDraw.Draw(body_mask).ellipse((cx - radius, cy - radius, cx + radius, cy + radius), fill=255)

    # Subtle radial interior gradient anchored top-left (`t = clamp(d / 1.55R)^0.85`).
    grad_span = max(4, round(1.55 * radius * 2.0 * math.sqrt(2.0)))
    grad_lut = [min(255, round(((min(1.0, i / 181.0)) ** 0.85) * 255)) for i in range(256)]
    grad_l = Image.radial_gradient("L").point(grad_lut).resize((grad_span, grad_span), Image.Resampling.BILINEAR)
    t_img = Image.new("L", (side, side), 255)
    hx = cx - 0.34 * radius
    hy = cy - 0.42 * radius
    t_img.paste(grad_l, (round(hx - grad_span / 2), round(hy - grad_span / 2)))

    hi_layer = Image.new("RGB", (side, side), hi_rgb)
    lo_layer = Image.new("RGB", (side, side), lo_rgb)
    rgb = Image.composite(lo_layer, hi_layer, t_img)

    # Edge vignette darkening (`col *= 1 - 0.40 * clamp((d/R - 0.78)/0.22)`).
    vig_span = max(4, round(radius * 2.0 * math.sqrt(2.0)))
    vig_lut = [
        round((1.0 - 0.40 * _clamp((min(1.0, i / 181.0) - 0.78) / 0.22)) * 255)
        for i in range(256)
    ]
    vig_l = Image.radial_gradient("L").point(vig_lut).resize((vig_span, vig_span), Image.Resampling.BILINEAR)
    vig_img = Image.new("L", (side, side), round(0.60 * 255))
    vig_img.paste(vig_l, (round(cx - vig_span / 2), round(cy - vig_span / 2)))
    rgb = ImageChops.multiply(rgb, vig_img.convert("RGB")).convert("RGBA")

    rgb.putalpha(body_mask)
    canvas.alpha_composite(rgb)

    # Top-left blurred glass specular crescent matching `orb_core.body` (`alpha ≈ 0.17`).
    inner_r = 0.90 * radius
    spec_mask = Image.new("L", (side, side), 0)
    sdraw = ImageDraw.Draw(spec_mask)
    sdraw.ellipse((cx - inner_r, cy - inner_r, cx + inner_r, cy + inner_r), fill=255)
    sx, sy = cx + 0.06 * radius, cy + 0.08 * radius
    sdraw.ellipse((sx - inner_r, sy - inner_r, sx + inner_r, sy + inner_r), fill=0)
    blur_r = max(1.0, radius * (5.0 / 256.0))
    spec_mask = spec_mask.filter(ImageFilter.GaussianBlur(radius=blur_r))
    spec_mask = ImageChops.multiply(spec_mask, body_mask)
    alpha_lut = [round((v / 255.0) * 0.17 * 255) for v in range(256)]
    spec_layer = Image.new("RGBA", (side, side), (255, 255, 255, 0))
    spec_layer.putalpha(spec_mask.point(alpha_lut))
    canvas.alpha_composite(spec_layer)


@functools.lru_cache(maxsize=24)
def _cached_ember_layer(side: int, dx_q: float, dy_q: float, r_q: float, opacity_q: float) -> Image.Image:
    layer = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    _draw_ember_crescent_uncached(layer, side / 2.0 + dx_q, side / 2.0 + dy_q, r_q, opacity_q)
    return layer


def _draw_ember_crescent(canvas: Image.Image, cx: float, cy: float, radius: float, opacity: float) -> None:
    """Dracula signature lower-right crimson eclipse crescent (#D4142E / #FF465C)."""
    side = canvas.width
    canvas.alpha_composite(
        _cached_ember_layer(side, round(cx - side / 2.0, 2), round(cy - side / 2.0, 2), round(radius, 2), round(opacity, 3))
    )


def _draw_ember_crescent_uncached(canvas: Image.Image, cx: float, cy: float, radius: float, opacity: float) -> None:
    """Render lower-right crimson eclipse crescent into `canvas`."""
    a = 0.80 * radius
    offset = 0.20 * radius
    b = math.sqrt(a * a + offset * offset + 2 * a * offset * math.cos(math.radians(65)))
    shift = offset / math.sqrt(2)

    cres_mask = Image.new("L", canvas.size, 0)
    cd = ImageDraw.Draw(cres_mask)
    cd.ellipse((cx - a, cy - a, cx + a, cy + a), fill=255)
    cd.ellipse((cx - shift - b, cy - shift - b, cx - shift + b, cy - shift + b), fill=0)

    # Soft crimson bloom underneath crisp crescent (`orb_core.ember`).
    bloom_mask = cres_mask.filter(ImageFilter.GaussianBlur(radius=max(1.0, radius * (9.0 / 256.0))))
    bloom_layer = Image.new("RGBA", canvas.size, (*EMBER_HI, 0))
    bloom_layer.putalpha(bloom_mask.point([round((v / 255.0) * 0.50 * opacity * 255) for v in range(256)]))
    canvas.alpha_composite(bloom_layer)

    base_layer = Image.new("RGBA", canvas.size, (*EMBER, 0))
    base_layer.putalpha(cres_mask.point([round((v / 255.0) * 0.98 * opacity * 255) for v in range(256)]))
    canvas.alpha_composite(base_layer)

    hi_mask = Image.new("L", canvas.size, 0)
    hd = ImageDraw.Draw(hi_mask)
    hd.ellipse((cx - a, cy - a, cx + a, cy + a), fill=255)
    hd.ellipse((cx - shift * 1.35 - b, cy - shift * 1.35 - b, cx - shift * 1.35 + b, cy - shift * 1.35 + b), fill=0)
    hi_mask = ImageChops.multiply(hi_mask, cres_mask)
    hi_layer = Image.new("RGBA", canvas.size, (*EMBER_HI, 0))
    hi_layer.putalpha(hi_mask.point([round((v / 255.0) * 0.50 * opacity * 255) for v in range(256)]))
    canvas.alpha_composite(hi_layer)


def _draw_state_underlay(
    canvas: Image.Image,
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    radius: float,
    state: OrbState,
    accent: tuple[int, int, int],
    level: float,
) -> None:
    if state == "listening":
        # Soft inner listening radial core (`orb_core` line 270).
        inner_r = radius * 0.96
        span = max(4, round(inner_r * 2.0 * math.sqrt(2.0)))
        strength = 0.10 + 0.22 * _clamp(level)
        lut = [round((max(0.0, 1.0 - min(1.0, i / 181.0)) ** 1.4) * strength * 255) for i in range(256)]
        grad = Image.radial_gradient("L").point(lut).resize((span, span), Image.Resampling.BILINEAR)
        mask = Image.new("L", canvas.size, 0)
        mask.paste(grad, (round(cx - span / 2), round(cy - span / 2)))
        layer = Image.new("RGBA", canvas.size, (*accent, 0))
        layer.putalpha(mask)
        canvas.alpha_composite(layer)
    elif state == "handoff":
        _dashed_ellipse(draw, cx, cy, radius * 0.80, max(1, round(radius * 0.028)), (*accent, 165), segments=28, duty=0.42)
    elif state == "error":
        er = radius * 0.90
        ew = max(1, round(radius * 0.018))
        draw.ellipse(
            (cx - er - ew / 2, cy - er - ew / 2, cx + er + ew / 2, cy + er + ew / 2),
            outline=(*accent, 102),
            width=ew,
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
    """White border plus non-colour cue (`orb_core.rim` + outer listening rings)."""
    width = max(1, round(radius * (BORDER_PX / (SIZE_PX / 2.0))))
    if cue == "none":
        return
    if cue == "dashed":
        _dashed_ellipse(draw, cx, cy, radius - width / 2, width, (*BORDER, 248), segments=22, duty=0.56, phase=t * 0.9)
        return
    # Pillow draw.ellipse(..., width=w) draws inward `[r - w, r]`, matching `orb_core.ring(R - w/2, w)`.
    draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), outline=(*BORDER, 248), width=width)
    if cue == "double":
        lvl = _clamp(level)
        r_inner = radius * 1.17
        w_inner = max(1, round(radius * 0.040))
        draw.ellipse(
            (cx - r_inner - w_inner / 2, cy - r_inner - w_inner / 2, cx + r_inner + w_inner / 2, cy + r_inner + w_inner / 2),
            outline=(*accent, 242),
            width=w_inner,
        )
        r_outer = radius * (1.28 + 0.10 * lvl)
        w_outer = max(1, round(radius * 0.022))
        outer_alpha = round((0.22 + 0.30 * lvl) * 255)
        draw.ellipse(
            (cx - r_outer - w_outer / 2, cy - r_outer - w_outer / 2, cx + r_outer + w_outer / 2, cy + r_outer + w_outer / 2),
            outline=(*accent, outer_alpha),
            width=w_outer,
        )


def _dashed_ellipse(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    radius: float,
    width: int,
    colour: tuple[int, int, int, int],
    *,
    segments: int = 20,
    duty: float = 0.56,
    phase: float = 0.0,
) -> None:
    for i in range(segments):
        # Match 0 = 12 o'clock clockwise (`orb_core.dashes` uses PIL degrees rotated -90).
        start = -math.pi / 2 + phase + (i / segments) * math.tau
        draw.arc(
            (cx - radius, cy - radius, cx + radius, cy + radius),
            start=math.degrees(start),
            end=math.degrees(start + (math.tau / segments) * duty),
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
    """The per-state glyph, matching `orb_core` proportions."""
    colour = (*accent, 255)
    if glyph == "check":
        _polyline(
            draw,
            [
                (cx - 0.30 * radius, cy + 0.02 * radius),
                (cx - 0.08 * radius, cy + 0.25 * radius),
                (cx + 0.32 * radius, cy - 0.22 * radius),
            ],
            0.115 * radius,
            colour,
        )
    elif glyph == "cross":
        a = 0.25 * radius
        w = 0.115 * radius
        _capsule(draw, (cx - a, cy - a), (cx + a, cy + a), w, colour)
        _capsule(draw, (cx + a, cy - a), (cx - a, cy + a), w, colour)
    elif glyph == "!":
        _capsule(draw, (cx, cy - 0.36 * radius), (cx, cy + 0.06 * radius), 0.125 * radius, colour)
        dot = 0.075 * radius
        dy = cy + 0.31 * radius
        draw.ellipse((cx - dot, dy - dot, cx + dot, dy + dot), fill=colour)
    elif glyph == "wave":
        w = 0.085 * radius
        lvl = _clamp(level)
        base_heights = (0.34, 0.62, 1.0, 0.70, 0.42)
        for idx, b in enumerate(base_heights):
            wob = 0.55 + 0.45 * math.sin(t * 9.0 + idx * 1.3)
            h = (0.10 + 0.30 * b * (0.25 + 0.75 * lvl * wob)) * radius
            x = cx + (idx - 2) * 0.185 * radius
            _capsule(draw, (x, cy - h), (x, cy + h), w, (*accent, 250))
    elif glyph == "hand":
        # Open palm `g_hand` from `design/tools/orb_core.py`: 4 fingers + thumb + rounded palm.
        w = 0.085 * radius
        base_y = cy + 0.10 * radius
        for dx, top in ((-0.15, -0.17), (-0.05, -0.28), (0.05, -0.26), (0.15, -0.15)):
            _capsule(draw, (cx + dx * radius, base_y), (cx + dx * radius, cy + top * radius), w, colour)
        _capsule(draw, (cx - 0.17 * radius, cy + 0.13 * radius), (cx - 0.31 * radius, cy - 0.03 * radius), w, colour)
        draw.rounded_rectangle(
            (cx - 0.20 * radius, cy + 0.02 * radius, cx + 0.20 * radius, cy + 0.31 * radius),
            radius=max(1, round(0.10 * radius)),
            fill=colour,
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
        draw.ellipse((x - dot_r, y - dot_r, x + dot_r, y + dot_r), fill=(*accent, 242))


def _draw_corner_marks(
    draw: ImageDraw.ImageDraw, cx: float, cy: float, radius: float, accent: tuple[int, int, int]
) -> None:
    ring = radius * 1.13
    width = max(1, round(0.050 * radius))
    for k in range(4):
        center_deg = -90 + 45 + 90 * k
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
    t: float = 0.0,
) -> None:
    done, total = step
    total = max(1, min(total, 6))
    ring = radius * 1.13
    width = max(1, round(0.046 * radius))
    draw.ellipse((cx - ring, cy - ring, cx + ring, cy + ring), outline=(255, 255, 255, 41), width=width)
    frac = min(1.0, max(0.0, done / total))
    if frac > 0:
        draw.arc(
            (cx - ring, cy - ring, cx + ring, cy + ring),
            start=-90,
            end=-90 + max(1.5, frac * 360.0 - 1.2),
            fill=(*accent, 250),
            width=width,
        )

    gap = 0.17 * radius
    x0 = cx - gap * (total - 1) / 2
    for i in range(total):
        x = x0 + i * gap
        if i < done:
            dot = 0.062 * radius
            draw.ellipse((x - dot, cy - dot, x + dot, cy + dot), fill=(*accent, 250))
        elif i == done:
            pulse = 1.0 + 0.18 * math.sin(t * 5.0)
            dot = 0.075 * radius * pulse
            rw = max(1, round(0.030 * radius))
            draw.ellipse((x - dot, cy - dot, x + dot, cy + dot), outline=(*accent, 217), width=rw)
            inner = 0.030 * radius
            draw.ellipse((x - inner, cy - inner, x + inner, cy + inner), fill=(*accent, 250))
        else:
            dot = 0.055 * radius
            rw = max(1, round(0.028 * radius))
            draw.ellipse((x - dot, cy - dot, x + dot, cy + dot), outline=(*accent, 217), width=rw)


def _draw_orbit(draw: ImageDraw.ImageDraw, cx: float, cy: float, radius: float, t: float, accent: tuple[int, int, int]) -> None:
    """Thinking state's 16-segment tapering comet arc at `1.13 * R` (`orb_core`)."""
    head = (t / 1.6 * math.tau) % math.tau
    tail = 2.4
    segments = 16
    ring = radius * 1.13
    width = max(1, round(0.062 * radius))
    for i in range(segments):
        a1 = -math.pi / 2 + head - tail * i / segments
        a0 = -math.pi / 2 + head - tail * (i + 1) / segments
        alpha = round(((1.0 - i / segments) ** 0.9) * 255)
        draw.arc(
            (cx - ring, cy - ring, cx + ring, cy + ring),
            start=math.degrees(a0),
            end=math.degrees(a1 + 0.03),
            fill=(*accent, alpha),
            width=width,
        )


def _draw_speaking_rings(
    draw: ImageDraw.ImageDraw, cx: float, cy: float, radius: float, t: float, level: float, accent: tuple[int, int, int]
) -> None:
    w = max(1, round(0.030 * radius))
    lvl = _clamp(level)
    for k in range(2):
        ph = (t * 0.9 + k * 0.5) % 1.0
        ring = radius * (1.10 + 0.30 * lvl * ph + 0.10 * ph)
        alpha = round(0.55 * (1.0 - ph) * 255)
        if alpha > 0:
            draw.ellipse((cx - ring, cy - ring, cx + ring, cy + ring), outline=(*accent, alpha), width=w)


def _draw_expanding(
    draw: ImageDraw.ImageDraw, cx: float, cy: float, radius: float, p: float, accent: tuple[int, int, int]
) -> None:
    progress = _clamp(p)
    alpha = round(0.85 * (1.0 - progress) * 255)
    if alpha <= 0:
        return
    ring = radius * min(REACH_RIPPLE, 1.0 + 0.48 * progress)
    w = max(1, round(0.036 * radius))
    draw.ellipse((cx - ring, cy - ring, cx + ring, cy + ring), outline=(*accent, alpha), width=w)


def render(
    state: OrbState = "idle",
    t: float = 0.0,
    *,
    dpi: float = 1.0,
    reduced_motion: bool = False,
    level: float = 0.0,
    step: tuple[int, int] | None = None,
    appear: float = 1.0,
    p: float | None = None,
    shake: float | None = None,
    with_glow: bool = True,
    frame_size: int | None = None,
) -> Image.Image:
    """One frame of the orb, RGBA, transparent outside the circle (Phase C4.1 / DEC-018 / R2.2)."""
    style = look(state)
    design_canvas = round(SIZE_PX * 2 * dpi)
    size = frame_size if frame_size is not None else (design_canvas if with_glow else scaled_size(dpi, state))

    if state == "hidden":
        return Image.new("RGBA", (size, size), (0, 0, 0, 0))

    big = size * SUPERSAMPLE
    canvas = Image.new("RGBA", (big, big), (0, 0, 0, 0))

    animate = style.animated and not reduced_motion
    scale_eff = _clamp(appear, 0.0, 1.5)
    lvl_eff = _clamp(level) if animate else 0.0

    # Match `design/tools/orb_core.py` breathing and listening diameter ratios on the 112 px frame,
    # while keeping tight `BODY_FACTOR` framing on fixed small colour-key canvases.
    if with_glow and frame_size is None:
        base_r = (big / 2.0) * 0.50 * (LISTEN_SCALE if state == "listening" else 1.0)
        breathe_mul = 1.0 + (0.025 * math.sin(math.tau * t / 4.0) if (state == "idle" and animate) else 0.0)
        radius = base_r * breathe_mul * scale_eff
    else:
        _prof_scale, rate = motion.reduced_frame(state) if reduced_motion else motion.profile(state)
        prof_scale = _prof_scale * (motion.breath(t, rate, amount=0.03 if state == "idle" else 0.02) if animate else 1.0)
        reach = _reach(style.border, state, lvl_eff)
        radius = (big / 2.0) * (BODY_FACTOR / reach) * prof_scale * scale_eff

    if radius <= 0:
        return Image.new("RGBA", (size, size), (0, 0, 0, 0))

    if shake is not None:
        shake_dx = float(shake) * (big / 1024.0)
    elif state == "error" and animate:
        shake_dx = motion.shake(t) * (big / 112.0)
    else:
        shake_dx = 0.0

    cx = big / 2.0 + shake_dx
    cy = big / 2.0

    if with_glow:
        breathe = 0.5 + 0.5 * math.sin(math.tau * t / 4.0) if animate else 0.5
        if state == "idle":
            glow_alpha = 0.10 + 0.10 * breathe
            glow_color = EMBER
        elif state == "listening":
            glow_alpha = 0.22 + 0.30 * lvl_eff
            glow_color = style.accent
        elif state == "speaking":
            glow_alpha = 0.18 + 0.26 * lvl_eff
            glow_color = style.accent
        else:
            glow_alpha = _GLOW_ALPHA.get(state, 0.22)
            glow_color = style.accent
        _draw_glow(canvas, cx, cy, radius, glow_color, glow_alpha, edge_fade_px=big * (90.0 / 1024.0))

    _draw_body(canvas, cx, cy, radius, state)
    draw = ImageDraw.Draw(canvas)
    _draw_state_underlay(canvas, draw, cx, cy, radius, state, style.accent, lvl_eff)
    # _draw_state_underlay may composite on `canvas`; refresh Draw handle before drawing rings/glyphs.
    draw = ImageDraw.Draw(canvas)

    # Design Guide Rule #6: ember crescent is brand only — 100 % on idle, 30 % on active states, never on error.
    if state != "error":
        ember_alpha = 1.0 if state == "idle" else 0.30
        _draw_ember_crescent(canvas, cx, cy, radius, ember_alpha)
        draw = ImageDraw.Draw(canvas)

    _draw_border(draw, cx, cy, radius, style.border, style.accent, lvl_eff, t if animate else 0.0)
    if style.glyph:
        _draw_glyph(draw, cx, cy, radius, style.glyph, style.accent, lvl_eff, t if animate else 0.0)
    if style.border == "counter":
        _draw_counter(draw, cx, cy, radius, step or (1, 3), style.accent, t if animate else 0.0)
    if state == "thinking":
        _draw_typing_dots(draw, cx, cy, radius, t if animate else 0.0, style.accent)
        if animate:
            _draw_orbit(draw, cx, cy, radius, t, style.accent)
    if state == "speaking" and animate:
        _draw_speaking_rings(draw, cx, cy, radius, t, lvl_eff, style.accent)
    if state == "awaiting_approval":
        _draw_corner_marks(draw, cx, cy, radius, style.accent)
    if state == "success":
        ripple_p = (t % 0.6) / 0.6 if p is None and animate else (0.3 if p is None else float(p))
        if animate or p is not None:
            _draw_expanding(draw, cx, cy, radius, ripple_p, style.accent)

    out = canvas.resize((size, size), Image.Resampling.LANCZOS)
    # Never emit the Win32 transparency key colour (#00ff00) from faint antialiased dust.
    if not with_glow:
        raw = out.tobytes()
        if any(raw[i] == 0 and raw[i + 1] == 255 and raw[i + 2] == 0 for i in range(0, len(raw), 4)):
            cleaned = bytearray(raw)
            for i in range(0, len(cleaned), 4):
                if cleaned[i + 3] == 0:
                    cleaned[i : i + 4] = b"\x00\x00\x00\x00"
                elif cleaned[i] == 0 and cleaned[i + 1] == 255 and cleaned[i + 2] == 0:
                    cleaned[i + 1] = 254
            out = Image.frombytes("RGBA", out.size, bytes(cleaned))
    return out
