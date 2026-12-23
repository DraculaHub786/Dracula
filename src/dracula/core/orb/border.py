"""Geometry and colour for the rotating border. The Win32 windows are built on top of these."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .. import accel

Rect = tuple[int, int, int, int]  # left, top, right, bottom
DARK = np.array([0x8A, 0x03, 0x03], dtype=float)
BRIGHT = np.array([0xFF, 0x1A, 0x1A], dtype=float)

BORDER_BASE_PX = 24
BORDER_TURN_S = 3.0
BORDER_FPS = 60
BORDER_LINGER_S = 4.0
LAUNCH_POLL_TIMEOUT_S = 3.0

LAUNCH_BORDER_TOOLS = frozenset({
    "apps_open",
    "browser_launch_profile",
    "web_open",
    "youtube_play_query",
    "terminal_run",
})
TARGET_BORDER_TOOLS = LAUNCH_BORDER_TOOLS | frozenset({"window_focus", "ui_click", "ui_type"})


def should_outline_tool(tool_name: str) -> bool:
    """True when a tool opens or drives an external application or browser window."""
    return tool_name in TARGET_BORDER_TOOLS or tool_name.startswith("browser_")


def strip_rects(rect: Rect, thickness: int, *, inside: bool = False) -> list[Rect]:
    """Top, bottom, left and right strips outside `rect` (or inside when maximized), without overlap."""
    left, top, right, bottom = rect
    t = max(1, min(thickness, max(1, (right - left) // 2), max(1, (bottom - top) // 2))) if inside else thickness
    if inside:
        return [
            (left, top, right, top + t),
            (left, bottom - t, right, bottom),
            (left, top + t, left + t, bottom - t),
            (right - t, top + t, right, bottom - t),
        ]
    return [
        (left - t, top - t, right + t, top),
        (left - t, bottom, right + t, bottom + t),
        (left - t, top, left, bottom),
        (right, top, right + t, bottom),
    ]


def shooting_star_profile(n: int, phase: float) -> np.ndarray:
    """Clockwise shooting-star intensity (0..1) for `n` perimeter steps: sharp head + fading tail."""
    u = np.arange(n, dtype=float) / n
    head = phase % 1.0
    behind = (head - u) % 1.0
    ahead = (u - head) % 1.0
    front = np.exp(-((ahead / 0.01) ** 2))
    tail_len = 0.36
    tail = np.where(behind <= tail_len, np.exp(-behind / 0.085) * (1.0 - behind / tail_len), 0.0)
    return np.clip(np.maximum(front, tail), 0.0, 1.0)


def gradient_colors(n: int, phase: float) -> np.ndarray:
    """RGB for `n` points clockwise around the perimeter. A phase of 1.0 is one full turn."""
    mix = shooting_star_profile(n, phase)
    return (DARK + (BRIGHT - DARK) * mix[:, None]).round().astype(np.uint8)


def glow_alpha(distances: np.ndarray) -> np.ndarray:
    """Solid for the first 3 px from the target window edge, then smooth Gaussian aura."""
    d = np.maximum(0.0, distances.astype(float))
    alpha = np.where(d <= 3.0, 1.0, np.exp(-((d - 3.0) / 3.8) ** 2))
    return np.clip(np.round(alpha * 255.0), 0, 255).astype(np.uint8)


@dataclass(frozen=True)
class StripField:
    """Precomputed per-pixel geometry for one border strip."""

    rect: Rect
    along: np.ndarray  # float32 (h, w): arc length in px, clockwise from the top-left
    dist: np.ndarray  # float32 (h, w): distance in px from the rounded window edge
    noise: np.ndarray  # float32 (h, w): fixed 0..1 value per pixel, used for sparks
    fade: np.ndarray  # float32 (h, w): 1 near the window, 0 at the strip's open edge
    perim: float
    thickness: int

    @property
    def width(self) -> int:
        return max(0, self.rect[2] - self.rect[0])

    @property
    def height(self) -> int:
        return max(0, self.rect[3] - self.rect[1])


def _project(
    x: np.ndarray,
    y: np.ndarray,
    rect: tuple[float, float, float, float],
    r: float,
) -> tuple[np.ndarray, np.ndarray, float]:
    """Arc length and distance of each point relative to a rounded rectangle's outline."""
    left, top, right, bottom = rect
    w = max(1.0, right - left - 2 * r)
    h = max(1.0, bottom - top - 2 * r)
    arc = r * np.pi / 2
    perim = 2 * w + 2 * h + 4 * arc
    cx = np.clip(x, left + r, right - r)
    cy = np.clip(y, top + r, bottom - r)
    dx, dy = x - cx, y - cy
    corner = (dx != 0) & (dy != 0)

    # Straight edges. The nearest edge wins, which also covers strips drawn inside the window.
    gaps = np.stack([np.abs(y - top), np.abs(x - right), np.abs(y - bottom), np.abs(x - left)])
    edge = np.argmin(gaps, axis=0)
    starts = (0.0, w + arc, 2 * w + h + 2 * arc - w, 2 * w + 2 * h + 3 * arc - h)
    along = np.select(
        [edge == 0, edge == 1, edge == 2],
        [cx - left - r, starts[1] + (cy - top - r), w + h + 2 * arc + (right - r - cx)],
        2 * w + h + 3 * arc + (bottom - r - cy),
    )
    dist = np.min(gaps, axis=0)

    # Quarter circles, so the light bends round each corner instead of turning sharply.
    angle = np.arctan2(dy, dx)
    for sx, sy, start, a0 in ((1, -1, w, -np.pi / 2), (1, 1, w + h + arc, 0.0),
                              (-1, 1, 2 * w + h + 2 * arc, np.pi / 2),
                              (-1, -1, 2 * w + 2 * h + 3 * arc, -np.pi)):
        here = corner & (np.sign(dx) == sx) & (np.sign(dy) == sy)
        along = np.where(here, start + r * np.mod(angle - a0, 2 * np.pi), along)
    dist = np.where(corner, np.abs(np.hypot(dx, dy) - r), dist)
    return along.astype(np.float32), dist.astype(np.float32), float(perim)


def build_strip_fields(rect: Rect, thickness: int, *, inside: bool = False) -> tuple[StripField, ...]:
    """Precompute the four strips. Only needed again when the window moves or resizes."""
    radius = max(2.0, thickness * 0.8)
    # The star orbits a little away from the window so that its head is fully round.
    offset = thickness * (-0.3 if inside else 0.3)
    left, top, right, bottom = rect
    orbit = (left - offset, top - offset, right + offset, bottom + offset)
    fields = []
    for strip in strip_rects(rect, thickness, inside=inside):
        width, height = max(1, strip[2] - strip[0]), max(1, strip[3] - strip[1])
        x, y = np.meshgrid(np.arange(width, dtype=np.float32) + strip[0] + 0.5,
                           np.arange(height, dtype=np.float32) + strip[1] + 0.5)
        along, dist, perim = _project(x, y, orbit, radius)
        if inside:
            depth = np.minimum.reduce([x - left, right - x, y - top, bottom - y])
        else:
            depth = np.hypot(x - np.clip(x, left, right), y - np.clip(y, top, bottom))
        fade = np.clip((thickness - depth) / (0.45 * thickness), 0.0, 1.0).astype(np.float32)
        # Hash of the position relative to the window, so sparks stay put when it moves.
        seed = np.sin((x - rect[0]) * 12.9898 + (y - rect[1]) * 78.233) * 43758.5453
        fields.append(StripField(strip, along, dist, np.mod(seed, 1.0).astype(np.float32),
                                 fade, perim, thickness))
    return tuple(fields)


HOT = np.array([255, 214, 196], dtype=np.float32)  # white-hot centre of the head


def render_strip_bgra(field: StripField, phase: float) -> bytes:
    """One frame: a tapered comet with a glowing head and sparks, as premultiplied BGRA."""
    fast = accel.render_border_strip_bgra(
        field.along,
        field.dist,
        field.noise,
        field.fade,
        field.perim,
        field.thickness,
        phase,
    )
    if fast is not None:
        return fast
    t = float(field.thickness)
    head = (phase % 1.0) * field.perim
    tail = 0.42 * field.perim
    d = field.dist.ravel()
    behind = np.mod(head - field.along.ravel(), field.perim)
    ahead = field.perim - behind

    out = np.zeros((d.size, 4), dtype=np.uint8)
    # Faint rail so the outline stays readable between passes.
    rail = 0.2 * np.exp(-((d / 1.4) ** 2)) * field.fade.ravel()
    out[:, 2] = (0x8A * rail).astype(np.uint8)
    out[:, 3] = (255 * rail).astype(np.uint8)

    # Only the pixels the comet touches are computed, which keeps 60 fps cheap.
    lit = np.flatnonzero((behind < tail) | (ahead < 2 * t))
    d, behind, ahead = d[lit], behind[lit], ahead[lit]
    noise = field.noise.ravel()[lit]

    age = np.clip(1.0 - behind / tail, 0.0, 1.0)  # 1 at the head, 0 at the tip of the tail
    body = np.where(behind < tail, age**2.2, 0.0)
    core = body * np.exp(-((d / (0.7 + 2.6 * age**3)) ** 2))  # thins towards the tip
    halo = 0.62 * body * np.exp(-((d / (1.0 + 0.42 * t * age**2)) ** 2))

    gap = np.minimum(behind, ahead * 2.4)  # short rounded nose, longer back
    r2 = gap**2 + d**2
    flare = np.exp(-r2 / (2 * (0.3 * t) ** 2))
    pin = np.exp(-r2 / (2 * (0.13 * t) ** 2))

    twinkle = np.maximum(0.0, np.sin(2 * np.pi * (phase * 29 + noise * 37))) ** 4
    spark = np.where(noise > 0.975, twinkle * age**3 * (behind < tail), 0.0)
    spark *= np.exp(-((d / (0.45 * t)) ** 2))

    alpha = 1.0 - (1 - core) * (1 - halo) * (1 - 0.9 * flare) * (1 - spark) * (1 - rail[lit])
    alpha *= field.fade.ravel()[lit]  # never let a strip end in a hard edge

    heat = np.clip(core + flare + spark, 0.0, 1.0)[:, None]
    white = np.clip(pin + 0.35 * core * age**6, 0.0, 1.0)[:, None]
    rgb = DARK.astype(np.float32) + (BRIGHT - DARK).astype(np.float32) * heat
    rgb += (HOT - rgb) * white

    pre = rgb * alpha[:, None]
    out[lit, 0:3] = np.clip(pre[:, ::-1] + 0.5, 0, 255).astype(np.uint8)
    out[lit, 3] = np.clip(np.ceil(alpha * 255), 0, 255).astype(np.uint8)
    return out.tobytes()


def pick_window(before: set[int], after: list[int], foreground: int) -> int:
    """The window a launch created, else the foreground one (Chrome reuses its window)."""
    return next((hwnd for hwnd in after if hwnd not in before), foreground)
