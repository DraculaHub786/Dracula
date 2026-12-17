"""Geometry and colour for the rotating border. The Win32 windows are built on top of these."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

Rect = tuple[int, int, int, int]  # left, top, right, bottom
DARK = np.array([0x8A, 0x03, 0x03], dtype=float)
BRIGHT = np.array([0xFF, 0x1A, 0x1A], dtype=float)

BORDER_BASE_PX = 12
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
    """Precomputed per-pixel perimeter index and alpha mask for one border strip."""

    rect: Rect
    perim_idx: np.ndarray  # shape (h, w), int32
    alpha: np.ndarray  # shape (h, w), uint8
    perim_n: int

    @property
    def width(self) -> int:
        return max(0, self.rect[2] - self.rect[0])

    @property
    def height(self) -> int:
        return max(0, self.rect[3] - self.rect[1])


def build_strip_fields(rect: Rect, thickness: int, *, inside: bool = False) -> tuple[StripField, ...]:
    """Precompute the four clockwise perimeter index & rounded-corner alpha fields."""
    rects = strip_rects(rect, thickness, inside=inside)
    dims = [(max(1, r[2] - r[0]), max(1, r[3] - r[1])) for r in rects]
    (tw, th), (bw, bh), (lw, lh), (rw, rh) = dims

    if inside:
        perim_n = max(1, tw + rh + bw + lh)
        rows_t, cols_t = np.indices((th, tw), dtype=np.int32)
        p_top = cols_t
        d_top = rows_t.astype(float)

        rows_b, cols_b = np.indices((bh, bw), dtype=np.int32)
        p_bot = (tw + rh + bw - 1) - cols_b
        d_bot = (bh - 1 - rows_b).astype(float)

        rows_l, cols_l = np.indices((lh, lw), dtype=np.int32)
        p_left = (tw + rh + bw + lh - 1) - rows_l
        d_left = cols_l.astype(float)

        rows_r, cols_r = np.indices((rh, rw), dtype=np.int32)
        p_right = tw + rows_r
        d_right = (rw - 1 - cols_r).astype(float)
        return (
            StripField(rects[0], p_top, glow_alpha(d_top), perim_n),
            StripField(rects[1], p_bot, glow_alpha(d_bot), perim_n),
            StripField(rects[2], p_left, glow_alpha(d_left), perim_n),
            StripField(rects[3], p_right, glow_alpha(d_right), perim_n),
        )

    t = max(1, thickness)
    w_in = max(1, right_span := (rects[0][2] - rects[0][0]) - 2 * t)
    _ = right_span
    h_in = max(1, rects[3][3] - rects[3][1])
    perim_n = max(1, 2 * w_in + 2 * h_in)

    # Top strip with rounded left & right corner fans
    rows_t, cols_t = np.indices((th, tw), dtype=np.int32)
    dx_lt = np.maximum(0, t - cols_t)
    dx_rt = np.maximum(0, cols_t - (tw - t - 1))
    dy_t = th - 1 - rows_t
    d_top = np.hypot(np.maximum(dx_lt, dx_rt), dy_t)
    p_top = np.clip(cols_t - t, 0, w_in - 1)
    ang_lt = np.arctan2(dy_t, np.maximum(1, dx_lt)) / (np.pi / 2.0)
    ang_rt = np.arctan2(dx_rt, np.maximum(1e-6, dy_t)) / (np.pi / 2.0)
    p_top = np.where(dx_lt > 0, np.round(-t * (1.0 - ang_lt)).astype(np.int32) % perim_n, p_top)
    p_top = np.where(dx_rt > 0, ((w_in - 1) + np.round(t * ang_rt).astype(np.int32)) % perim_n, p_top)

    # Bottom strip with rounded right & left corner fans
    rows_b, cols_b = np.indices((bh, bw), dtype=np.int32)
    dx_lb = np.maximum(0, t - cols_b)
    dx_rb = np.maximum(0, cols_b - (bw - t - 1))
    dy_b = rows_b
    d_bot = np.hypot(np.maximum(dx_lb, dx_rb), dy_b)
    p_bot = (w_in + h_in + w_in - 1) - np.clip(cols_b - t, 0, w_in - 1)
    ang_rb = np.arctan2(dy_b, np.maximum(1, dx_rb)) / (np.pi / 2.0)
    ang_lb = np.arctan2(dx_lb, np.maximum(1e-6, dy_b)) / (np.pi / 2.0)
    p_bot = np.where(dx_rb > 0, (w_in + h_in - 1 - np.round(t * (1.0 - ang_rb)).astype(np.int32)) % perim_n, p_bot)
    p_bot = np.where(dx_lb > 0, (w_in + h_in + w_in + np.round(t * ang_lb).astype(np.int32)) % perim_n, p_bot)

    # Left & right vertical strips
    rows_l, cols_l = np.indices((lh, lw), dtype=np.int32)
    p_left = (2 * w_in + h_in + lh - 1 - rows_l) % perim_n
    d_left = (lw - 1 - cols_l).astype(float)

    rows_r, cols_r = np.indices((rh, rw), dtype=np.int32)
    p_right = (w_in + rows_r) % perim_n
    d_right = cols_r.astype(float)

    return (
        StripField(rects[0], p_top, glow_alpha(d_top), perim_n),
        StripField(rects[1], p_bot, glow_alpha(d_bot), perim_n),
        StripField(rects[2], p_left, glow_alpha(d_left), perim_n),
        StripField(rects[3], p_right, glow_alpha(d_right), perim_n),
    )


def render_strip_bgra(field: StripField, phase: float) -> bytes:
    """Render premultiplied top-down BGRA shooting-star bytes for one strip at `phase` (0..1)."""
    star = shooting_star_profile(field.perim_n, phase)
    palette = (DARK + (BRIGHT - DARK) * star[:, None]).round().astype(np.uint8)
    rgb = palette[field.perim_idx]  # (h, w, 3) uint8
    star_alpha = (0.14 + 0.86 * star)[field.perim_idx]
    eff_alpha = np.clip(np.round(field.alpha.astype(float) * star_alpha), 0, 255).astype(np.uint8)
    alpha_u16 = eff_alpha[..., None].astype(np.uint16)
    rgb_pre = ((rgb.astype(np.uint16) * alpha_u16 + 127) // 255).astype(np.uint8)
    h, w = eff_alpha.shape
    bgra = np.empty((h, w, 4), dtype=np.uint8)
    bgra[..., 0] = rgb_pre[..., 2]
    bgra[..., 1] = rgb_pre[..., 1]
    bgra[..., 2] = rgb_pre[..., 0]
    bgra[..., 3] = eff_alpha
    return bgra.tobytes()


def pick_window(before: set[int], after: list[int], foreground: int) -> int:
    """The window a launch created, else the foreground one (Chrome reuses its window)."""
    return next((hwnd for hwnd in after if hwnd not in before), foreground)
