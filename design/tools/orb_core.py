"""Dracula orb renderer for the design pack.

Everything is analytic (distance fields on a 1024x1024 master), so edges are perfectly
anti-aliased and every export size is a clean down-sample. Geometry follows the repo's
`orb/spec.py` exactly: 56 px body, #050505, 1.5 px white rim, listening grows 56 -> 68 px.
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
from PIL import Image

F = 1024                      # master frame
C = F / 2
R0 = 256.0                    # body radius at scale 1: 56 px orb inside a 112 px frame
LISTEN_SCALE = 68 / 56
RIM_FRAC = 1.5 / 28           # rim thickness / body radius  (1.5 px on a 28 px radius)

YY, XX = (a.astype(np.float32) + 0.5 for a in np.mgrid[0:F, 0:F])
D0 = np.hypot(XX - C, YY - C)
ANG0 = np.mod(np.arctan2(XX - C, -(YY - C)), 2 * math.pi)   # 0 = 12 o'clock, clockwise

# ---- palette -------------------------------------------------------------------------------
VOID = (5, 5, 5)
BONE = (237, 237, 237)
EMBER = (212, 20, 46)         # Dracula brand crimson
EMBER_HI = (255, 70, 92)
ACCENT = {                    # same accents as orb/spec.py, kept as the *second* channel
    "idle": (255, 255, 255), "listening": (127, 216, 255), "thinking": (201, 168, 255),
    "acting": (157, 255, 196), "speaking": (255, 226, 154), "awaiting_approval": (255, 194, 77),
    "handoff": (255, 217, 122), "success": (143, 255, 176), "error": (255, 122, 122),
    "hidden": (255, 255, 255),
}
STATES = ["idle", "listening", "thinking", "acting", "speaking",
          "awaiting_approval", "handoff", "success", "error", "hidden"]


# ---- primitives ----------------------------------------------------------------------------
def _aa(v):
    return np.clip(v + 0.5, 0.0, 1.0)


def _dist(cx, cy):
    return D0 if (cx == C and cy == C) else np.hypot(XX - cx, YY - cy)


def disc(r, cx=C, cy=C):
    return _aa(r - _dist(cx, cy))


def ring(r, w, cx=C, cy=C):
    return _aa(w / 2 - np.abs(_dist(cx, cy) - r))


def arc(r, w, a0, a1, cx=C, cy=C):
    """Clockwise arc from angle a0 to a1 (radians from 12 o'clock) with round caps."""
    ang = ANG0 if (cx == C and cy == C) else np.mod(np.arctan2(XX - cx, -(YY - cy)), 2 * math.pi)
    span = a1 - a0
    m = ring(r, w, cx, cy) * (np.mod(ang - a0, 2 * math.pi) <= span)
    for a in (a0, a1):
        m = np.maximum(m, disc(w / 2, cx + r * math.sin(a), cy - r * math.cos(a)))
    return m


def dashes(r, w, n, duty, phase=0.0, cx=C, cy=C):
    """n dashes around a ring, each covering `duty` of its slot, with round caps."""
    m = np.zeros((F, F), np.float32)
    slot = 2 * math.pi / n
    for i in range(n):
        a0 = phase + i * slot
        m = np.maximum(m, arc(r, w, a0, a0 + slot * duty, cx, cy))
    return m


def capsule(p0, p1, w):
    """Line segment with round caps, evaluated only inside its bounding box."""
    x0, y0 = p0
    x1, y1 = p1
    pad = w / 2 + 3
    bx0, bx1 = int(max(0, min(x0, x1) - pad)), int(min(F, max(x0, x1) + pad + 1))
    by0, by1 = int(max(0, min(y0, y1) - pad)), int(min(F, max(y0, y1) + pad + 1))
    out = np.zeros((F, F), np.float32)
    if bx1 <= bx0 or by1 <= by0:
        return out
    px, py = XX[by0:by1, bx0:bx1], YY[by0:by1, bx0:bx1]
    dx, dy = x1 - x0, y1 - y0
    ll = dx * dx + dy * dy
    t = np.zeros_like(px) if ll == 0 else np.clip(((px - x0) * dx + (py - y0) * dy) / ll, 0, 1)
    d = np.hypot(px - (x0 + t * dx), py - (y0 + t * dy))
    out[by0:by1, bx0:bx1] = _aa(w / 2 - d)
    return out


def polyline(pts, w):
    m = np.zeros((F, F), np.float32)
    for a, b in zip(pts, pts[1:]):
        m = np.maximum(m, capsule(a, b, w))
    return m


def rrect(x0, y0, x1, y1, r):
    """Rounded rectangle mask."""
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    hx, hy = (x1 - x0) / 2 - r, (y1 - y0) / 2 - r
    qx, qy = np.abs(XX - cx) - hx, np.abs(YY - cy) - hy
    d = np.hypot(np.maximum(qx, 0), np.maximum(qy, 0)) + np.minimum(np.maximum(qx, qy), 0) - r
    return _aa(-d)


def blur(mask, sigma):
    from PIL import ImageFilter
    im = Image.fromarray((np.clip(mask, 0, 1) * 255).astype(np.uint8), "L")
    return np.asarray(im.filter(ImageFilter.GaussianBlur(sigma)), np.float32) / 255.0


def paint(cv, mask, color, alpha=1.0):
    a = (np.clip(mask * alpha, 0, 1) * 255).astype(np.uint8)
    layer = Image.new("RGBA", (F, F), tuple(color) + (0,))
    layer.putalpha(Image.fromarray(a, "L"))
    cv.alpha_composite(layer)


def glow(cv, r, color, alpha, sigma, cx=C, cy=C):
    """Analytic outer glow: strongest at the body edge, falling off smoothly, faded at the frame."""
    d = _dist(cx, cy)
    g = np.exp(-np.maximum(d - r, 0) / sigma) * np.clip((F / 2 - d) / 90.0, 0, 1)
    paint(cv, g, color, alpha)


# ---- body ----------------------------------------------------------------------------------
def body(cv, R, cx=C, cy=C, tint=None):
    m = disc(R, cx, cy)
    hx, hy = cx - 0.34 * R, cy - 0.42 * R
    t = np.clip(np.hypot(XX - hx, YY - hy) / (1.55 * R), 0, 1) ** 0.85
    hi = np.array([30, 31, 38], np.float32)
    lo = np.array(VOID, np.float32)
    if tint is not None:
        tn = np.array(tint, np.float32)
        hi, lo = hi * 0.55 + tn * 0.45, lo * 0.7 + tn * 0.3
    col = hi[None, None, :] * (1 - t[..., None]) + lo[None, None, :] * t[..., None]
    edge = np.clip((_dist(cx, cy) / R - 0.78) / 0.22, 0, 1)
    col *= (1 - 0.40 * edge)[..., None]
    rgba = np.dstack([np.clip(col, 0, 255), m * 255]).astype(np.uint8)
    cv.alpha_composite(Image.fromarray(rgba, "RGBA"))
    # soft specular crescent, top-left: the "glass" cue; never carries meaning
    spec = disc(0.90 * R, cx, cy) * (1 - disc(0.90 * R, cx + 0.06 * R, cy + 0.08 * R))
    paint(cv, blur(spec, 5) * 1.0, (255, 255, 255), 0.17)


def rim(cv, R, cx=C, cy=C, color=(255, 255, 255), alpha=0.97, scale=1.0, dashed=False, phase=0.0):
    w = max(R * RIM_FRAC * scale, 1.0)
    if dashed:
        m = dashes(R - w / 2, w, 22, 0.56, phase, cx, cy)
    else:
        m = ring(R - w / 2, w, cx, cy)
    paint(cv, m, color, alpha)


def ember(cv, R, cx=C, cy=C, alpha=1.0):
    """The Dracula signature: a thin crimson eclipse crescent (~130 deg) on the lower-right of the body.

    Two discs: A (r=.80R) minus a larger disc B shifted up-left. B's radius is solved so the sliver
    that survives spans +-65 deg, which keeps it elegant at 56 px and clear of the centre glyphs.
    """
    a, o, cosphi = 0.80 * R, 0.20 * R, math.cos(math.radians(65))
    b = math.sqrt(a * a + o * o + 2 * a * o * cosphi)
    k = o / math.sqrt(2)
    cres = disc(a, cx, cy) * (1 - disc(b, cx - k, cy - k))
    paint(cv, blur(cres, 9), EMBER_HI, 0.50 * alpha)
    paint(cv, cres, EMBER, 0.98 * alpha)
    hi = disc(a, cx, cy) * (1 - disc(b, cx - k * 1.35, cy - k * 1.35))
    paint(cv, hi * cres, EMBER_HI, 0.50 * alpha)


# ---- glyphs --------------------------------------------------------------------------------
def g_check(R, cx=C, cy=C):
    return polyline([(cx - .30 * R, cy + .02 * R), (cx - .08 * R, cy + .25 * R), (cx + .32 * R, cy - .22 * R)], .115 * R)


def g_cross(R, cx=C, cy=C):
    a = .25 * R
    return np.maximum(capsule((cx - a, cy - a), (cx + a, cy + a), .115 * R),
                      capsule((cx + a, cy - a), (cx - a, cy + a), .115 * R))


def g_bang(R, cx=C, cy=C):
    bar = capsule((cx, cy - .36 * R), (cx, cy + .06 * R), .125 * R)
    return np.maximum(bar, disc(.075 * R, cx, cy + .31 * R))


def g_wave(R, level, t, cx=C, cy=C):
    base = [.34, .62, 1.0, .70, .42]
    m = np.zeros((F, F), np.float32)
    w = .085 * R
    for i, b in enumerate(base):
        wob = .55 + .45 * math.sin(t * 9.0 + i * 1.3)
        h = (.10 + .30 * b * (.25 + .75 * level * wob)) * R
        x = cx + (i - 2) * .185 * R
        m = np.maximum(m, capsule((x, cy - h), (x, cy + h), w))
    return m


def g_hand(R, cx=C, cy=C):
    """Open palm, 'it is your turn'. Drawn from capsules so it stays crisp when tiny."""
    w = .085 * R
    m = np.zeros((F, F), np.float32)
    base_y = cy + .10 * R
    for dx, top in [(-.15, -.17), (-.05, -.28), (.05, -.26), (.15, -.15)]:
        m = np.maximum(m, capsule((cx + dx * R, base_y), (cx + dx * R, cy + top * R), w))
    m = np.maximum(m, capsule((cx - .17 * R, cy + .13 * R), (cx - .31 * R, cy - .03 * R), w))   # thumb
    m = np.maximum(m, rrect(cx - .20 * R, cy + .02 * R, cx + .20 * R, cy + .31 * R, .10 * R))   # palm
    return m


def g_dots_wave(R, t, cx=C, cy=C):
    m = np.zeros((F, F), np.float32)
    for i in (-1, 0, 1):
        y = cy - .06 * R * math.sin(t * 6.0 - i * 0.9)
        m = np.maximum(m, disc(.062 * R, cx + i * .20 * R, y))
    return m


def g_steps(R, done, total, t, cx=C, cy=C):
    """Step counter: filled dot = done, ringed dot = current, hollow = pending."""
    total = max(1, min(total, 6))
    gap = .17 * R
    x0 = cx - gap * (total - 1) / 2
    filled = np.zeros((F, F), np.float32)
    hollow = np.zeros((F, F), np.float32)
    for i in range(total):
        x = x0 + i * gap
        if i < done:
            filled = np.maximum(filled, disc(.062 * R, x, cy))
        elif i == done:
            pulse = 1.0 + .18 * math.sin(t * 5.0)
            hollow = np.maximum(hollow, ring(.075 * R * pulse, .030 * R, x, cy))
            filled = np.maximum(filled, disc(.030 * R, x, cy))
        else:
            hollow = np.maximum(hollow, ring(.055 * R, .028 * R, x, cy))
    return filled, hollow


# ---- one frame -----------------------------------------------------------------------------
def render(state="idle", t=0.0, level=0.0, step=(2, 5), p=0.0, with_glow=True, shake=0.0):
    """One master frame. t seconds, level 0..1 audio, step=(done,total), p 0..1 for one-shot FX."""
    cv = Image.new("RGBA", (F, F), (0, 0, 0, 0))
    if state == "hidden":
        return cv
    acc = ACCENT[state]
    cx, cy = C + shake, C
    R = R0 * (LISTEN_SCALE if state == "listening" else 1.0)
    breathe = 0.5 + 0.5 * math.sin(2 * math.pi * t / 4.0)

    # -- glow first (underneath everything)
    if with_glow:
        g_a = {"idle": .10 + .10 * breathe, "listening": .22 + .30 * level, "thinking": .22,
               "acting": .22, "speaking": .18 + .26 * level, "awaiting_approval": .30,
               "handoff": .26, "success": .30, "error": .28}[state]
        gcol = EMBER if state == "idle" else acc
        glow(cv, R, gcol, g_a, 46, cx, cy)

    tint = (60, 8, 12) if state == "error" else None
    R_draw = R * (1 + (.025 * math.sin(2 * math.pi * t / 4.0) if state == "idle" else 0))
    body(cv, R_draw, cx, cy, tint)

    # -- state-specific underlay (inside the body)
    if state == "listening":
        paint(cv, disc(R * .96, cx, cy) * np.clip(1 - D0 / (R * .96), 0, 1) ** 1.4, acc, .10 + .22 * level)
    if state == "handoff":
        paint(cv, dashes(.80 * R, .028 * R, 28, .42, 0, cx, cy), acc, .65)
    if state == "error":
        paint(cv, ring(.90 * R, .018 * R, cx, cy), acc, .40)

    # -- brand crescent: full strength when idle, a quiet signature otherwise
    ember(cv, R_draw, cx, cy, alpha=1.0 if state == "idle" else (.30 if state != "hidden" else 0))

    # -- rim
    rim(cv, R_draw, cx, cy, dashed=(state == "thinking"), phase=t * 0.9)

    # -- overlays
    if state == "listening":
        paint(cv, ring(R * 1.17, .040 * R, cx, cy), acc, .95)
        paint(cv, ring(R * (1.28 + .10 * level), .022 * R, cx, cy), acc, .22 + .30 * level)
        paint(cv, g_dots_wave(R, t * 0.6, cx, cy) * 0, acc, 0)
    elif state == "thinking":
        head = (t / 1.6 * 2 * math.pi) % (2 * math.pi)
        tail = 2.4
        n = 16
        for i in range(n):
            a1 = head - tail * i / n
            a0 = head - tail * (i + 1) / n
            seg = arc(R * 1.13, .062 * R, a0 % (2 * math.pi), (a0 % (2 * math.pi)) + (a1 - a0) + .03, cx, cy)
            paint(cv, seg, acc, 1.0 * (1 - i / n) ** 0.9)
        paint(cv, g_dots_wave(R, t, cx, cy), acc, .95)
    elif state == "acting":
        done, total = step
        paint(cv, ring(R * 1.13, .046 * R, cx, cy), (255, 255, 255), .16)
        frac = 0 if total <= 0 else min(1.0, done / total)
        if frac > 0:
            paint(cv, arc(R * 1.13, .046 * R, 0.0, max(.02, frac * 2 * math.pi - .02), cx, cy), acc, .98)
        filled, hollow = g_steps(R, done, total, t, cx, cy)
        paint(cv, filled, acc, .98)
        paint(cv, hollow, acc, .85)
    elif state == "speaking":
        for k in range(2):
            ph = (t * 0.9 + k * .5) % 1.0
            paint(cv, ring(R * (1.10 + .30 * level * ph + .10 * ph), .030 * R, cx, cy), acc, .55 * (1 - ph))
        paint(cv, g_wave(R, level, t, cx, cy), acc, .98)
    elif state == "awaiting_approval":
        for k in range(4):
            a = math.radians(45 + 90 * k)
            paint(cv, arc(R * 1.13, .050 * R, a - math.radians(11), a + math.radians(11), cx, cy), acc, .95)
        paint(cv, g_bang(R, cx, cy), acc, 1.0)
    elif state == "handoff":
        paint(cv, g_hand(R, cx, cy), acc, 1.0)
    elif state == "success":
        paint(cv, ring(R * (1.0 + .48 * p), .036 * R, cx, cy), acc, .85 * (1 - p))
        paint(cv, g_check(R, cx, cy), acc, 1.0)
    elif state == "error":
        paint(cv, g_cross(R, cx, cy), acc, 1.0)
    return cv


def export_sizes(img, base, sizes, outdir: Path):
    outdir.mkdir(parents=True, exist_ok=True)
    for s in sizes:
        im = img if s == F else img.resize((s, s), Image.LANCZOS)
        im.save(outdir / f"{base}@{s}.png", optimize=True)
