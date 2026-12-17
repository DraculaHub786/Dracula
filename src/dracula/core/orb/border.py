"""Geometry and colour for the rotating border. The Win32 windows are built on top of these."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

Rect = tuple[int, int, int, int]  # left, top, right, bottom
DARK = np.array([0x8A, 0x03, 0x03], dtype=float)
BRIGHT = np.array([0xFF, 0x1A, 0x1A], dtype=float)

BORDER_BASE_PX = 14
BORDER_TURN_S = 2.5
BORDER_FPS = 30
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


def gradient_colors(n: int, phase: float) -> np.ndarray:
    """RGB for `n` points clockwise around the perimeter. A phase of 1.0 is one full turn."""
    position = (np.arange(n) / n - phase % 1.0) % 1.0
    mix = (0.5 + 0.5 * np.cos(2 * np.pi * position)) ** 3  # one bright comet with a soft tail
    return (DARK + (BRIGHT - DARK) * mix[:, None]).round().astype(np.uint8)


def glow_alpha(distances: np.ndarray) -> np.ndarray:
    """Solid for the first 3 px from the target window edge, then Gaussian falloff."""
    d = np.maximum(0.0, distances.astype(float))
    alpha = np.where(d <= 3.0, 1.0, np.exp(-((d - 3.0) / 4.0) ** 2))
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
    """Precompute the four clockwise perimeter index & alpha fields for a target rectangle."""
    rects = strip_rects(rect, thickness, inside=inside)
    dims = [(max(1, r[2] - r[0]), max(1, r[3] - r[1])) for r in rects]
    (tw, th), (bw, bh), (lw, lh), (rw, rh) = dims
    perim_n = max(1, tw + rh + bw + lh)

    # Top strip (clockwise 0 .. tw - 1)
    rows_t, cols_t = np.indices((th, tw), dtype=np.int32)
    p_top = cols_t
    d_top = rows_t if inside else (th - 1 - rows_t)

    # Bottom strip (clockwise right-to-left: tw + rh .. tw + rh + bw - 1)
    rows_b, cols_b = np.indices((bh, bw), dtype=np.int32)
    p_bot = (tw + rh + bw - 1) - cols_b
    d_bot = (bh - 1 - rows_b) if inside else rows_b

    # Left strip (clockwise bottom-to-top: tw + rh + bw .. perim_n - 1)
    rows_l, cols_l = np.indices((lh, lw), dtype=np.int32)
    p_left = (tw + rh + bw + lh - 1) - rows_l
    d_left = cols_l if inside else (lw - 1 - cols_l)

    # Right strip (clockwise top-to-bottom: tw .. tw + rh - 1)
    rows_r, cols_r = np.indices((rh, rw), dtype=np.int32)
    p_right = tw + rows_r
    d_right = (rw - 1 - cols_r) if inside else cols_r

    return (
        StripField(rects[0], p_top, glow_alpha(d_top), perim_n),
        StripField(rects[1], p_bot, glow_alpha(d_bot), perim_n),
        StripField(rects[2], p_left, glow_alpha(d_left), perim_n),
        StripField(rects[3], p_right, glow_alpha(d_right), perim_n),
    )


def render_strip_bgra(field: StripField, phase: float) -> bytes:
    """Render premultiplied top-down BGRA bytes for one precomputed strip at `phase` (0..1)."""
    palette = gradient_colors(field.perim_n, phase)
    rgb = palette[field.perim_idx]  # (h, w, 3) uint8
    alpha_u16 = field.alpha[..., None].astype(np.uint16)
    rgb_pre = ((rgb.astype(np.uint16) * alpha_u16 + 127) // 255).astype(np.uint8)
    h, w = field.alpha.shape
    bgra = np.empty((h, w, 4), dtype=np.uint8)
    bgra[..., 0] = rgb_pre[..., 2]
    bgra[..., 1] = rgb_pre[..., 1]
    bgra[..., 2] = rgb_pre[..., 0]
    bgra[..., 3] = field.alpha
    return bgra.tobytes()


def pick_window(before: set[int], after: list[int], foreground: int) -> int:
    """The window a launch created, else the foreground one (Chrome reuses its window)."""
    return next((hwnd for hwnd in after if hwnd not in before), foreground)
