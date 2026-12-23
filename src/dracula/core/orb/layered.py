"""Per-pixel alpha surfaces, 6px/Alt drag handle, reduced-motion OS detection & accessibility (C4.2–C4.4)."""

from __future__ import annotations

import ctypes
import logging
import os
import subprocess
import sys
from ctypes import wintypes
from dataclasses import dataclass
from typing import Any

import numpy as np
from PIL import Image

from .. import accel
from .spec import STATE_MEANINGS, OrbState, look

log = logging.getLogger("dracula.orb.layered")

# Win32 layered-window constants
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
GWL_EXSTYLE = -20
ULW_ALPHA = 0x00000002
AC_SRC_OVER = 0x00
AC_SRC_ALPHA = 0x01
BI_RGB = 0
DIB_RGB_COLORS = 0
SPI_GETCLIENTAREAANIMATION = 0x1042

EDGE_HANDLE_PX = 6


class _POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class _SIZE(ctypes.Structure):
    _fields_ = [("cx", wintypes.LONG), ("cy", wintypes.LONG)]


class _BLENDFUNCTION(ctypes.Structure):
    _fields_ = [
        ("BlendOp", ctypes.c_ubyte),
        ("BlendFlags", ctypes.c_ubyte),
        ("SourceConstantAlpha", ctypes.c_ubyte),
        ("AlphaFormat", ctypes.c_ubyte),
    ]


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", _BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


def image_to_premultiplied_bgra(image: Image.Image) -> bytes:
    """Convert a Pillow RGBA image into premultiplied top-down BGRA bytes for `UpdateLayeredWindow`."""
    rgba_img = image.convert("RGBA")
    fast = accel.premultiply_rgba_to_bgra(rgba_img.tobytes(), rgba_img.width * rgba_img.height)
    if fast is not None:
        return fast
    rgba = np.asarray(rgba_img, dtype=np.uint16)
    alpha = rgba[..., 3:4]
    rgb_pre = (rgba[..., :3] * alpha + 127) // 255
    bgra = np.empty_like(rgba, dtype=np.uint8)
    bgra[..., 0] = rgb_pre[..., 2]
    bgra[..., 1] = rgb_pre[..., 1]
    bgra[..., 2] = rgb_pre[..., 0]
    bgra[..., 3] = alpha[..., 0]
    return bgra.tobytes()


def apply_bgra_surface(
    hwnd: int,
    bgra: bytes,
    w: int,
    h: int,
    *,
    pos: tuple[int, int] | None = None,
    user32: Any = None,
    gdi32: Any = None,
) -> bool:
    """Composite premultiplied top-down BGRA bytes onto a Win32 layered window (`UpdateLayeredWindow`)."""
    if (sys.platform != "win32" and user32 is None) or not hwnd:
        return False
    if w <= 0 or h <= 0 or len(bgra) != w * h * 4:
        return False

    try:
        u32 = user32 or ctypes.windll.user32
        g32 = gdi32 or ctypes.windll.gdi32
        get_long = getattr(u32, "GetWindowLongPtrW", None) or u32.GetWindowLongW
        set_long = getattr(u32, "SetWindowLongPtrW", None) or u32.SetWindowLongW
        if hasattr(get_long, "restype"):
            get_long.restype = ctypes.c_ssize_t
        if hasattr(set_long, "restype"):
            set_long.restype = ctypes.c_ssize_t
        style = get_long(hwnd, GWL_EXSTYLE)
        if not (style & WS_EX_LAYERED):
            set_long(hwnd, GWL_EXSTYLE, style | WS_EX_LAYERED)

        screen_dc = u32.GetDC(0)
        mem_dc = g32.CreateCompatibleDC(screen_dc)
        bmi = _BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = w
        bmi.bmiHeader.biHeight = -h  # top-down DIB matches top-down row order
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = BI_RGB
        bmi.bmiHeader.biSizeImage = w * h * 4

        bits = ctypes.c_void_p()
        hbmp = g32.CreateDIBSection(mem_dc, ctypes.byref(bmi), DIB_RGB_COLORS, ctypes.byref(bits), None, 0)
        if not hbmp:
            g32.DeleteDC(mem_dc)
            u32.ReleaseDC(0, screen_dc)
            return False

        old_bmp = g32.SelectObject(mem_dc, hbmp)
        try:
            if bits.value:
                ctypes.memmove(bits.value, bgra, len(bgra))
            dst_pt = _POINT(pos[0], pos[1]) if pos is not None else None
            src_pt = _POINT(0, 0)
            size = _SIZE(w, h)
            blend = _BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
            ok = u32.UpdateLayeredWindow(
                hwnd,
                screen_dc,
                ctypes.byref(dst_pt) if dst_pt is not None else None,
                ctypes.byref(size),
                mem_dc,
                ctypes.byref(src_pt),
                0,
                ctypes.byref(blend),
                ULW_ALPHA,
            )
        finally:
            g32.SelectObject(mem_dc, old_bmp)
            g32.DeleteObject(hbmp)
            g32.DeleteDC(mem_dc)
            u32.ReleaseDC(0, screen_dc)
        return bool(ok)
    except Exception:
        log.debug("UpdateLayeredWindow per-pixel alpha failed", exc_info=True)
        return False


def apply_per_pixel_alpha(
    hwnd: int,
    image: Image.Image,
    *,
    pos: tuple[int, int] | None = None,
    user32: Any = None,
    gdi32: Any = None,
) -> bool:
    """Composite a Pillow RGBA frame onto a Win32 layered window with per-pixel alpha (C4.2).

    Replaces the lime colour key on native layered orb windows so cards and glow halos have zero
    colour-key fringe. Safe on non-Windows/zero handles (returns False).
    """
    w, h = image.size
    if w <= 0 or h <= 0:
        return False
    return apply_bgra_surface(
        hwnd,
        image_to_premultiplied_bgra(image),
        w,
        h,
        pos=pos,
        user32=user32,
        gdi32=gdi32,
    )


def is_edge_hover(x: int, y: int, width: int, height: int, *, margin: int = EDGE_HANDLE_PX) -> bool:
    """True when pointer local coordinates lie inside the 6 px perimeter drag handle (C4.3)."""
    if width <= 0 or height <= 0 or x < 0 or y < 0 or x >= width or y >= height:
        return False
    m = max(1, margin)
    return x < m or y < m or x >= (width - m) or y >= (height - m)


@dataclass
class DragHandleController:
    """Toggles orb click-through off while `Alt` (configurable) or 6px edge hover/card is active (C4.3)."""

    modifier: str = "alt"
    alt_held: bool = False
    edge_hovered: bool = False
    card_visible: bool = False

    @property
    def interactive(self) -> bool:
        return self.card_visible or self.alt_held or self.edge_hovered

    @property
    def click_through(self) -> bool:
        return not self.interactive

    def update(
        self,
        *,
        alt_held: bool | None = None,
        edge_hovered: bool | None = None,
        card_visible: bool | None = None,
    ) -> bool:
        if alt_held is not None:
            self.alt_held = alt_held
        if edge_hovered is not None:
            self.edge_hovered = edge_hovered
        if card_visible is not None:
            self.card_visible = card_visible
        return self.interactive


def os_reduced_motion() -> bool:
    """Honour OS reduced-motion setting on Windows (`SPI_GETCLIENTAREAANIMATION`) and Linux GNOME (C4.4)."""
    env_flag = (os.environ.get("DRACULA_REDUCED_MOTION") or "").strip().lower()
    if env_flag in ("1", "true", "yes"):
        return True
    if sys.platform == "win32":
        try:
            enabled = wintypes.BOOL(True)
            ok = ctypes.windll.user32.SystemParametersInfoW(
                SPI_GETCLIENTAREAANIMATION, 0, ctypes.byref(enabled), 0
            )
            if ok:
                return not bool(enabled.value)
        except Exception:
            pass
        return False
    if sys.platform.startswith("linux"):
        try:
            res = subprocess.run(
                ["gsettings", "get", "org.gnome.desktop.interface", "enable-animations"],
                capture_output=True,
                text=True,
                timeout=1.0,
                check=False,
            )
            if res.returncode == 0 and res.stdout.strip().lower() == "false":
                return True
        except Exception:
            pass
    return False


def announce_state(state: OrbState, detail: str = "") -> str:
    """Build deterministic accessible live-region announcement text for screen readers (C4.4)."""
    if state == "hidden":
        return ""
    style = look(state)
    meaning = STATE_MEANINGS.get(state, "").strip()
    label = style.label or state.upper()
    parts = [f"Dracula: {label}"]
    if detail.strip():
        parts.append(detail.strip())
    elif meaning:
        parts.append(meaning)
    return ". ".join(parts)


def wayland_layer_shell_available() -> bool:
    """True only when running Wayland with `GtkLayerShell` typelib installed (C4.2)."""
    if not sys.platform.startswith("linux") or not os.environ.get("WAYLAND_DISPLAY"):
        return False
    try:
        import gi  # type: ignore[import-not-found]

        gi.require_version("GtkLayerShell", "0.1")
        from gi.repository import GtkLayerShell  # type: ignore[import-not-found] # noqa: F401

        return True
    except Exception:
        return False
