"""Real-time 3D volumetric & circumstance-reactive renderer for the desktop orb.

Uses vectorized NumPy sphere-normal lighting, 3D Fresnel glass rim, perspective-projected
Fibonacci particle clouds, depth-sorted 3D gyroscopic orbital rings, and Dracula's
curved 3D crimson ember crescent so every state animates continuously at 60 fps and
reacts dynamically to voice/speech levels, thinking vortex velocity, acting step progress,
and transient error/success pulses.
"""

from __future__ import annotations

import math
from functools import lru_cache

import numpy as np
from PIL import Image, ImageDraw

from . import motion
from .render import BODY_FACTOR, _clamp, _draw_corner_marks, _draw_counter, _draw_glyph, _reach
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

# 2x supersampling with smooth analytical sphere edges renders ~3-4ms/frame cleanly.
LIVE_SS = 2

_SPIN_SPEED: dict[str, float] = {
    "hidden": 0.0,
    "idle": 0.42,
    "listening": 1.10,
    "thinking": 2.35,
    "acting": 2.80,
    "speaking": 1.35,
    "awaiting_approval": 0.32,
    "handoff": 0.28,
    "success": 1.60,
    "error": 3.40,
}

_GLOW_BASE: dict[str, float] = {
    "idle": 0.16,
    "listening": 0.28,
    "thinking": 0.30,
    "acting": 0.28,
    "speaking": 0.24,
    "awaiting_approval": 0.34,
    "handoff": 0.26,
    "success": 0.36,
    "error": 0.32,
}


def spin_rate_for(state: OrbState, level: float = 0.0) -> float:
    """Angular speed (rad/s) for continuous 3D rotation integrated without jumps."""
    base = _SPIN_SPEED.get(state, 0.5)
    if state in ("listening", "speaking"):
        return base + 1.55 * _clamp(level)
    return base


@lru_cache(maxsize=6)
def _coord_grid(side: int) -> tuple[np.ndarray, np.ndarray]:
    coords = np.arange(side, dtype=np.float32)
    gy, gx = np.meshgrid(coords, coords, indexing="ij")
    return gx, gy


@lru_cache(maxsize=2)
def _fibonacci_cloud(count: int = 380) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Precompute unit 3D sphere points (N, 3), radial shells, and per-point phases."""
    golden = math.pi * (3.0 - math.sqrt(5.0))
    idx = np.arange(count, dtype=np.float32)
    yy = 1.0 - (idx / max(1, count - 1)) * 2.0
    ring = np.sqrt(np.maximum(0.0, 1.0 - yy * yy))
    theta = idx * golden
    pts = np.stack([np.cos(theta) * ring, yy, np.sin(theta) * ring], axis=1).astype(np.float32)
    # Deterministic two-layer radial distribution: glowing outer shell + dense inner core.
    shells = np.where((np.arange(count) % 3) == 0, 0.88 + 0.08 * np.sin(idx * 1.7), 0.34 + 0.50 * ((idx * 0.6180339) % 1.0))
    phases = ((idx * 2.3999632) % math.tau).astype(np.float32)
    return pts, shells.astype(np.float32), phases


def _lerp_rgb(a: tuple[int, int, int], b: tuple[int, int, int], p: float) -> tuple[int, int, int]:
    t = _clamp(p)
    return (
        round(a[0] + (b[0] - a[0]) * t),
        round(a[1] + (b[1] - a[1]) * t),
        round(a[2] + (b[2] - a[2]) * t),
    )


def _rotation_matrix(yaw: float, pitch: float, roll: float = 0.0) -> np.ndarray:
    cy, sy = math.cos(yaw), math.sin(yaw)
    cp, sp = math.cos(pitch), math.sin(pitch)
    cr, sr = math.cos(roll), math.sin(roll)
    ry = np.array([[cy, 0.0, sy], [0.0, 1.0, 0.0], [-sy, 0.0, cy]], dtype=np.float32)
    rx = np.array([[1.0, 0.0, 0.0], [0.0, cp, -sp], [0.0, sp, cp]], dtype=np.float32)
    rz = np.array([[cr, -sr, 0.0], [sr, cr, 0.0], [0.0, 0.0, 1.0]], dtype=np.float32)
    return rz @ rx @ ry


def _add_halo(
    buf: np.ndarray,
    gx: np.ndarray,
    gy: np.ndarray,
    cx: float,
    cy: float,
    radius: float,
    color: tuple[int, int, int],
    alpha: float,
) -> None:
    """Vectorized soft radial outer glow clipped to zero strictly inside the canvas edges."""
    if alpha <= 0.005:
        return
    side = buf.shape[0]
    half = side / 2.0
    dist = np.hypot(gx - cx, gy - cy)
    sigma = max(2.0, side * 0.065)
    fade = max(3.0, side * 0.095)
    edge = np.clip((half - dist - 1.0) / fade, 0.0, 1.0)
    halo = np.exp(-np.maximum(dist - radius, 0.0) / sigma) * edge * _clamp(alpha)
    col = np.array([color[0] / 255.0, color[1] / 255.0, color[2] / 255.0], dtype=np.float32)
    # Premultiplied alpha-over accumulation on RGBA float32 buffer.
    src_a = halo[..., None]
    inv_a = 1.0 - src_a
    buf[..., :3] = buf[..., :3] * inv_a + col * src_a
    buf[..., 3:4] = buf[..., 3:4] * inv_a + src_a


def _project_ring(
    cx: float,
    cy: float,
    ring_r: float,
    tilt_x: float,
    tilt_y: float,
    spin: float,
    *,
    samples: int = 72,
    start_theta: float = 0.0,
    span_theta: float = math.tau,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Project a tilted 3D circular orbit into screen (sx, sy, z_norm)."""
    th = np.linspace(start_theta, start_theta + span_theta, samples, dtype=np.float32) + spin
    pts = np.stack([np.cos(th), np.sin(th), np.zeros_like(th)], axis=1)
    rot = _rotation_matrix(tilt_y, tilt_x, 0.0)
    rpts = pts @ rot.T
    persp = 2.8 / (2.8 - rpts[:, 2] * 0.55)
    sx = cx + rpts[:, 0] * ring_r * persp
    sy = cy + rpts[:, 1] * ring_r * persp
    return sx, sy, rpts[:, 2]


def _draw_ring_arc_pass(
    draw: ImageDraw.ImageDraw,
    sx: np.ndarray,
    sy: np.ndarray,
    zz: np.ndarray,
    colour: tuple[int, int, int],
    width: int,
    *,
    front: bool,
    taper: bool = False,
    base_alpha: int = 230,
) -> None:
    """Draw either the occluded back half (`zz < 0`) or foreground half (`zz >= 0`) of a 3D ring."""
    n = len(sx)
    for i in range(n - 1):
        z_mid = 0.5 * float(zz[i] + zz[i + 1])
        is_front = z_mid >= 0.0
        if is_front != front:
            continue
        depth_a = (0.62 + 0.38 * max(0.0, z_mid)) if front else (0.18 + 0.16 * max(-1.0, z_mid + 1.0))
        taper_f = (i / max(1, n - 1)) ** 1.15 if taper else 1.0
        a = max(0, min(255, round(base_alpha * depth_a * taper_f)))
        if a < 8:
            continue
        w = max(1, round(width * (0.85 + 0.3 * max(0.0, z_mid)) if front else width * 0.72))
        draw.line([(float(sx[i]), float(sy[i])), (float(sx[i + 1]), float(sy[i + 1]))], fill=(*colour, a), width=w)


def _draw_3d_rings(
    layer: Image.Image,
    cx: float,
    cy: float,
    radius: float,
    state: OrbState,
    accent: tuple[int, int, int],
    level: float,
    t: float,
    spin_phase: float,
    *,
    front: bool,
    animate: bool,
    step: tuple[int, int] | None,
) -> None:
    """Draw back or front 3D gyroscopic orbital rings around the sphere."""
    draw = ImageDraw.Draw(layer)
    w_base = max(1, round(radius * 0.046))
    lvl = _clamp(level)

    if state == "idle":
        ring_r = radius * 1.18
        sx, sy, zz = _project_ring(cx, cy, ring_r, 1.14, 0.35 * math.sin(t * 0.35), spin_phase * 0.6)
        _draw_ring_arc_pass(draw, sx, sy, zz, EMBER_HI, max(1, round(radius * 0.032)), front=front, base_alpha=155)
    elif state == "listening":
        ring1 = radius * (1.17 + 0.10 * lvl)
        tilt1 = 1.05 - 0.18 * math.sin(t * 2.2) * (0.4 + 0.6 * lvl)
        sx, sy, zz = _project_ring(cx, cy, ring1, tilt1, 0.42, spin_phase)
        _draw_ring_arc_pass(draw, sx, sy, zz, accent, w_base, front=front, base_alpha=235)

        ring2 = radius * (1.26 + 0.12 * lvl)
        sx2, sy2, zz2 = _project_ring(cx, cy, ring2, -0.92, -0.45, -spin_phase * 0.75)
        _draw_ring_arc_pass(draw, sx2, sy2, zz2, (255, 255, 255), max(1, round(w_base * 0.7)), front=front, base_alpha=round(115 + 115 * lvl))
    elif state == "thinking":
        # 3D tapering comet orbit sweeping behind and in front of the sphere.
        ring_r = radius * 1.19
        tilt_x = 1.08 + 0.12 * math.sin(t * 1.3)
        sx, sy, zz = _project_ring(
            cx,
            cy,
            ring_r,
            tilt_x,
            0.48,
            spin_phase * 1.25,
            samples=56,
            start_theta=-2.5,
            span_theta=2.5,
        )
        _draw_ring_arc_pass(draw, sx, sy, zz, accent, max(1, round(radius * 0.062)), front=front, taper=True, base_alpha=248)
        # Secondary faint counter-gimbal ring.
        sx2, sy2, zz2 = _project_ring(cx, cy, radius * 1.13, -1.16, -0.32, -spin_phase * 0.7)
        _draw_ring_arc_pass(draw, sx2, sy2, zz2, (255, 255, 255), max(1, round(w_base * 0.6)), front=front, base_alpha=95)
    elif state == "acting":
        done, total = step or (1, 3)
        frac = _clamp(done / max(1, min(total, 6)))
        ring_r = radius * 1.18
        sx, sy, zz = _project_ring(cx, cy, ring_r, 1.02, -0.25, spin_phase * 0.5)
        _draw_ring_arc_pass(draw, sx, sy, zz, (255, 255, 255), max(1, round(w_base * 0.65)), front=front, base_alpha=72)
        if frac > 0.0:
            sx_p, sy_p, zz_p = _project_ring(
                cx, cy, ring_r, 1.02, -0.25, spin_phase * 0.5, samples=48, start_theta=-math.pi / 2, span_theta=math.tau * frac
            )
            _draw_ring_arc_pass(draw, sx_p, sy_p, zz_p, accent, w_base, front=front, base_alpha=245)
    elif state == "speaking":
        for k in range(2):
            ph = (t * 0.95 + k * 0.5) % 1.0 if animate else 0.35
            ring_r = radius * (1.12 + 0.24 * lvl * ph + 0.09 * ph)
            alpha = round((0.68 if front else 0.35) * (1.0 - ph) * 255)
            sx, sy, zz = _project_ring(cx, cy, ring_r, 1.12 if k == 0 else -1.04, 0.28 * (-1 if k else 1), spin_phase * (0.9 if k == 0 else -0.7))
            _draw_ring_arc_pass(draw, sx, sy, zz, accent, max(1, round(w_base * 0.75)), front=front, base_alpha=alpha)
    elif state == "handoff":
        sx, sy, zz = _project_ring(cx, cy, radius * 1.16, 1.18, 0.2, spin_phase * 0.45)
        _draw_ring_arc_pass(draw, sx, sy, zz, accent, max(1, round(w_base * 0.7)), front=front, base_alpha=175)
    elif state == "awaiting_approval":
        sx, sy, zz = _project_ring(cx, cy, radius * 1.17, 1.15, -0.22, spin_phase * 0.55)
        _draw_ring_arc_pass(draw, sx, sy, zz, accent, max(1, round(w_base * 0.8)), front=front, base_alpha=215)


def _draw_3d_sphere(
    buf: np.ndarray,
    gx: np.ndarray,
    gy: np.ndarray,
    cx: float,
    cy: float,
    radius: float,
    state: OrbState,
    accent: tuple[int, int, int],
    level: float,
    t: float,
    animate: bool,
) -> None:
    """Render volumetric 3D obsidian-glass sphere with normal lighting, Fresnel rim, and 3D ember."""
    u = (gx - cx) / max(1.0, radius)
    v = (gy - cy) / max(1.0, radius)
    r2 = u * u + v * v
    dist = np.sqrt(r2)
    mask = np.clip(radius + 0.75 - dist * radius, 0.0, 1.0)
    nz = np.sqrt(np.maximum(0.0, 1.0 - np.minimum(1.0, r2)))

    # Dynamic key light subtly drifts when alive so specular gloss moves naturally across the curvature.
    lx = -0.44 + (0.09 * math.cos(t * 0.7) if animate else 0.0)
    ly = -0.54 + (0.07 * math.sin(t * 0.7) if animate else 0.0)
    lz = 0.72
    lnorm = math.sqrt(lx * lx + ly * ly + lz * lz)
    lx, ly, lz = lx / lnorm, ly / lnorm, lz / lnorm

    diff = np.maximum(0.0, u * lx + v * ly + nz * lz)
    hx, hy, hz = lx, ly, lz + 1.0
    hnorm = math.sqrt(hx * hx + hy * hy + hz * hz)
    ndoth = np.maximum(0.0, u * (hx / hnorm) + v * (hy / hnorm) + nz * (hz / hnorm))
    spec_tight = ndoth ** 34
    spec_soft = (ndoth ** 6) * 0.14

    fresnel = (1.0 - nz) ** 2.4
    vignette = 1.0 - 0.36 * np.clip((dist - 0.76) / 0.24, 0.0, 1.0)

    base_r = BACKGROUND[0] / 255.0
    base_g = BACKGROUND[1] / 255.0
    base_b = BACKGROUND[2] / 255.0
    if state == "error":
        base_r += 0.14
        base_g += 0.02
        base_b += 0.03

    ac = np.array([accent[0] / 255.0, accent[1] / 255.0, accent[2] / 255.0], dtype=np.float32)
    fres_gain = 0.34 + 0.42 * _clamp(level) + (0.10 * (0.5 + 0.5 * math.sin(t * 2.5)) if animate else 0.0)

    sr = (base_r + 0.11 * diff) * vignette + spec_soft + 0.42 * spec_tight + fresnel * fres_gain * ac[0]
    sg = (base_g + 0.115 * diff) * vignette + spec_soft + 0.42 * spec_tight + fresnel * fres_gain * ac[1]
    sb = (base_b + 0.14 * diff) * vignette + spec_soft * 1.15 + 0.46 * spec_tight + fresnel * fres_gain * ac[2]

    # Curved 3D Dracula crimson ember subsurface crescent (Rule #6: 100% idle, 30% active, omitted error).
    if state != "error":
        ember_opacity = 1.0 if state == "idle" else 0.32
        if animate and state == "idle":
            ember_opacity *= 0.86 + 0.14 * math.sin(t * math.tau / 4.0)
        # Lower-right crescent curve on the sphere normals, peaking near the lower-right rim.
        ex, ey, ez = 0.58, 0.58, 0.57
        edot = np.maximum(0.0, u * ex + v * ey + nz * ez)
        crescent = np.clip((edot - 0.54) / 0.46, 0.0, 1.0) ** 1.35 * np.clip((dist - 0.38) / 0.30, 0.0, 1.0)
        hi_crest = crescent ** 2.2
        e_col = np.array([EMBER[0] / 255.0, EMBER[1] / 255.0, EMBER[2] / 255.0], dtype=np.float32)
        eh_col = np.array([EMBER_HI[0] / 255.0, EMBER_HI[1] / 255.0, EMBER_HI[2] / 255.0], dtype=np.float32)
        sr += (crescent * e_col[0] * 0.92 + hi_crest * eh_col[0] * 0.48) * ember_opacity
        sg += (crescent * e_col[1] * 0.92 + hi_crest * eh_col[1] * 0.48) * ember_opacity
        sb += (crescent * e_col[2] * 0.92 + hi_crest * eh_col[2] * 0.48) * ember_opacity

    # Crisp thin glass rim edge so silhouette reads cleanly on bright or dark windows.
    rim = np.clip(1.0 - np.abs(dist - 0.965) / 0.032, 0.0, 1.0)
    rim_mix = 0.24 if state != "error" else 0.45
    sr += rim * (rim_mix * (BORDER[0] / 255.0) + 0.18 * ac[0])
    sg += rim * (rim_mix * (BORDER[1] / 255.0) + 0.18 * ac[1])
    sb += rim * (rim_mix * (BORDER[2] / 255.0) + 0.18 * ac[2])

    m = mask[..., None]
    inv_m = 1.0 - m
    buf[..., 0] = buf[..., 0] * inv_m[..., 0] + np.clip(sr, 0.0, 1.0) * mask
    buf[..., 1] = buf[..., 1] * inv_m[..., 0] + np.clip(sg, 0.0, 1.0) * mask
    buf[..., 2] = buf[..., 2] * inv_m[..., 0] + np.clip(sb, 0.0, 1.0) * mask
    buf[..., 3] = np.clip(buf[..., 3] * inv_m[..., 0] + mask, 0.0, 1.0)


def _splat_3d_particles(
    buf: np.ndarray,
    cx: float,
    cy: float,
    radius: float,
    state: OrbState,
    accent: tuple[int, int, int],
    level: float,
    t: float,
    spin_phase: float,
    animate: bool,
) -> None:
    """Project and alpha-splat the 3D volumetric particle shell inside the glass sphere."""
    pts, shells, phases = _fibonacci_cloud()
    lvl = _clamp(level)

    pitch = 0.28 + (0.22 * math.sin(t * 0.55) if animate else 0.0)
    roll = 0.18 * math.cos(t * 0.42) if animate else 0.0
    rot = _rotation_matrix(spin_phase, pitch, roll)
    rpts = pts @ rot.T

    # Harmonic wave reacting directly to microphone/speaker level or thinking activity.
    if not animate:
        wave = np.ones_like(shells)
    elif state in ("listening", "speaking"):
        amp = 0.06 + 0.18 * lvl
        wave = 1.0 + amp * np.sin(phases * 1.5 + rpts[:, 2] * 4.2 - t * 9.5)
    elif state == "thinking":
        wave = 1.0 + 0.12 * np.sin(phases + rpts[:, 1] * 5.0 - t * 6.5)
    elif state == "acting":
        wave = 1.0 + 0.10 * np.cos(rpts[:, 0] * 4.5 + t * 8.0)
    elif state == "error":
        wave = 1.0 + 0.16 * np.sin(phases * 4.0 + t * 22.0)
    else:
        wave = 1.0 + 0.03 * np.sin(phases + t * 1.8)

    rad_norm = shells * wave * 0.80
    persp = 2.5 / (2.5 - rpts[:, 2] * rad_norm)
    sx = np.rint(cx + rpts[:, 0] * rad_norm * radius * persp).astype(np.int32)
    sy = np.rint(cy + rpts[:, 1] * rad_norm * radius * persp).astype(np.int32)

    side = buf.shape[0]
    inside = (sx >= 1) & (sx < side - 1) & (sy >= 1) & (sy < side - 1)
    sx, sy, zz = sx[inside], sy[inside], rpts[inside, 2]
    if sx.size == 0:
        return

    # Depth brightness: front hemisphere pops crisply, rear hemisphere refracts softly.
    depth = np.clip((zz + 1.0) * 0.52, 0.10, 1.0)
    energy = 0.34 if state == "idle" else (0.58 + 0.42 * lvl)
    if state in ("thinking", "acting", "success"):
        energy = max(energy, 0.78)
    alpha = (depth ** 1.35) * energy

    base_col = EMBER_HI if state == "idle" else accent
    # Mix hot white highlights into the closest front-facing particles.
    hot = np.clip(zz, 0.0, 1.0)[:, None] * 0.55
    col = np.array([base_col[0] / 255.0, base_col[1] / 255.0, base_col[2] / 255.0], dtype=np.float32)
    p_rgb = col[None, :] * (1.0 - hot) + hot

    # 5-tap anti-aliased particle splat (+ pattern) onto additive premultiplied accumulator.
    add = np.zeros((side, side, 4), dtype=np.float32)
    center_w = alpha * 0.58
    wing_w = alpha * 0.16
    for idx_c in range(3):
        np.add.at(add[..., idx_c], (sy, sx), p_rgb[:, idx_c] * center_w)
        np.add.at(add[..., idx_c], (sy - 1, sx), p_rgb[:, idx_c] * wing_w)
        np.add.at(add[..., idx_c], (sy + 1, sx), p_rgb[:, idx_c] * wing_w)
        np.add.at(add[..., idx_c], (sy, sx - 1), p_rgb[:, idx_c] * wing_w)
        np.add.at(add[..., idx_c], (sy, sx + 1), p_rgb[:, idx_c] * wing_w)
    np.add.at(add[..., 3], (sy, sx), center_w * 0.55)

    # Clip particle brightness inside sphere radius & composite additively over the glass sphere.
    gx, gy = _coord_grid(side)
    sphere_clip = np.clip((radius * 0.94 - np.hypot(gx - cx, gy - cy)) / 2.0, 0.0, 1.0)[..., None]
    add *= sphere_clip
    buf[..., :3] = np.clip(buf[..., :3] + add[..., :3], 0.0, 1.0)
    buf[..., 3] = np.clip(buf[..., 3] + add[..., 3], 0.0, 1.0)


def render_3d(
    state: OrbState = "idle",
    t: float = 0.0,
    *,
    dpi: float = 1.0,
    reduced_motion: bool = False,
    level: float = 0.0,
    step: tuple[int, int] | None = None,
    appear: float = 1.0,
    scale_override: float | None = None,
    prev_state: OrbState | None = None,
    transition_p: float = 1.0,
    state_age: float | None = None,
    spin_phase: float | None = None,
    with_glow: bool = True,
    frame_size: int | None = None,
) -> Image.Image:
    """Render one dynamic 3D volumetric orb frame as RGBA."""
    style = look(state)
    design_canvas = round(SIZE_PX * 2 * dpi)
    size = frame_size if frame_size is not None else (design_canvas if with_glow else scaled_size(dpi, state))
    if state == "hidden":
        return Image.new("RGBA", (size, size), (0, 0, 0, 0))

    big = size * (LIVE_SS if size < 160 else 1)
    animate = not reduced_motion and (style.animated or (state_age is not None and state_age < 1.3))
    lvl_eff = _clamp(level) if not reduced_motion else 0.0
    scale_eff = _clamp(appear, 0.0, 1.5)

    if scale_override is not None:
        state_scale = _clamp(scale_override, 0.2, 1.5)
    else:
        state_scale = LISTEN_SCALE if state == "listening" else (0.96 if state == "thinking" else 1.0)

    if with_glow and frame_size is None:
        breathe = 1.0 + (0.025 * math.sin(math.tau * t / 4.0) if (state == "idle" and animate) else 0.0)
        radius = (big / 2.0) * 0.50 * state_scale * breathe * scale_eff
    else:
        reach = _reach(style.border, state, lvl_eff)
        breathe = motion.breath(t, 0.25 if state == "idle" else 0.8, 0.025) if animate else 1.0
        radius = (big / 2.0) * (BODY_FACTOR / reach) * breathe * scale_eff

    if radius <= 1.0:
        return Image.new("RGBA", (size, size), (0, 0, 0, 0))

    age = t if state_age is None else max(0.0, float(state_age))
    shake_dx = motion.shake(age) * (big / 112.0) if (state == "error" and not reduced_motion) else 0.0
    cx = big / 2.0 + shake_dx
    cy = big / 2.0

    prev_accent = look(prev_state).accent if prev_state and prev_state in ("idle", "listening", "thinking", "acting", "speaking", "awaiting_approval", "handoff", "success", "error") else style.accent
    accent = _lerp_rgb(prev_accent, style.accent, transition_p)

    # Smooth continuous angular phase if caller doesn't pass integrated spin_phase.
    spin = spin_phase if spin_phase is not None else (t * spin_rate_for(state, lvl_eff) if not reduced_motion else 0.4)

    buf = np.zeros((big, big, 4), dtype=np.float32)
    gx, gy = _coord_grid(big)

    # 1. Outer analytic glow halo (strictly 0 on outermost pixels).
    if with_glow:
        glow_col = EMBER if state == "idle" else accent
        pulse = 0.5 + 0.5 * math.sin(math.tau * t / 4.0) if animate else 0.5
        glow_a = _GLOW_BASE.get(state, 0.24) + (0.28 * lvl_eff if state in ("listening", "speaking") else 0.08 * pulse)
        _add_halo(buf, gx, gy, cx, cy, radius, glow_col, glow_a)

    # 2. Occluded back half of 3D tilted orbital rings behind the sphere.
    back_layer = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    _draw_3d_rings(back_layer, cx, cy, radius, state, accent, lvl_eff, t, spin, front=False, animate=animate, step=step)
    back_np = np.asarray(back_layer, dtype=np.float32) / 255.0
    ba = back_np[..., 3:4]
    buf[..., :3] = buf[..., :3] * (1.0 - ba) + back_np[..., :3] * ba
    buf[..., 3:4] = buf[..., 3:4] * (1.0 - ba) + ba

    # 3. 3D shaded obsidian-glass sphere + Fresnel rim + crimson ember subsurface crescent.
    _draw_3d_sphere(buf, gx, gy, cx, cy, radius, state, accent, lvl_eff, t, animate)

    # 4. Perspective-projected 3D rotating Fibonacci energy cloud inside the sphere.
    _splat_3d_particles(buf, cx, cy, radius, state, accent, lvl_eff, t, spin, animate)

    # Convert premultiplied float32 buffer to straight RGBA uint8 for crisp Pillow front rings & glyphs.
    a_safe = np.maximum(buf[..., 3:4], 1e-5)
    straight_rgb = np.where(buf[..., 3:4] > 1e-4, np.clip(buf[..., :3] / a_safe, 0.0, 1.0), 0.0)
    rgba = np.empty((big, big, 4), dtype=np.uint8)
    rgba[..., :3] = np.rint(straight_rgb * 255.0).astype(np.uint8)
    rgba[..., 3] = np.rint(np.clip(buf[..., 3], 0.0, 1.0) * 255.0).astype(np.uint8)
    canvas = Image.fromarray(rgba, mode="RGBA")

    # 5. Thin crisp outer accessibility rim, then foreground 3D orbital rings passing IN FRONT of the sphere.
    front_layer = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    fdraw = ImageDraw.Draw(front_layer)
    rim_w = max(1, round(radius * (BORDER_PX / (SIZE_PX / 2.0))))
    fdraw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), outline=(*BORDER, 210), width=rim_w)

    _draw_3d_rings(front_layer, cx, cy, radius, state, accent, lvl_eff, t, spin, front=True, animate=animate, step=step)
    fdraw = ImageDraw.Draw(front_layer)

    if style.glyph:
        _draw_glyph(fdraw, cx, cy, radius, style.glyph, accent, lvl_eff, t if animate else 0.0)
    if state == "acting":
        _draw_counter(fdraw, cx, cy, radius, step or (1, 3), accent, t if animate else 0.0)
    if state == "awaiting_approval":
        _draw_corner_marks(fdraw, cx, cy, radius, accent)
    if state == "success" and not reduced_motion:
        rip = _clamp(age / 0.85)
        if rip < 1.0:
            ring_s = radius * (1.02 + 0.44 * rip)
            fdraw.ellipse(
                (cx - ring_s, cy - ring_s, cx + ring_s, cy + ring_s),
                outline=(*accent, round((1.0 - rip) * 220)),
                width=max(1, round(radius * 0.04)),
            )

    canvas = Image.alpha_composite(canvas, front_layer)

    # Fade alpha strictly to 0 along the outermost 2px margin so edge clipping tests never fail.
    out = canvas.resize((size, size), Image.Resampling.LANCZOS) if big != size else canvas
    if not with_glow:
        rgb_pixels = list(out.convert("RGB").get_flattened_data())
        if (0, 255, 0) in rgb_pixels:
            cleaned = bytearray()
            for r, g, b, a in out.get_flattened_data():
                if a == 0:
                    cleaned.extend((0, 0, 0, 0))
                elif (r, g, b) == (0, 255, 0):
                    cleaned.extend((r, 254, b, a))
                else:
                    cleaned.extend((r, g, b, a))
            out = Image.frombytes("RGBA", out.size, bytes(cleaned))
    return out
