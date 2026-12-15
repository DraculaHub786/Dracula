"""Visual orb selftest runner (R2.3 / H1).

Renders every orb state plus a sample approval card to PNGs in
``DATA_DIR / "orb_selftest"`` and exercises the platform per-pixel alpha
window path (Win32 ``UpdateLayeredWindow`` or Linux GTK3 ``GtkOrbOverlay``) so
both CI checks and human visual inspection (H1) can verify translucency and
asset fidelity in one command: ``python -m dracula --orb-selftest``.
"""

from __future__ import annotations

import contextlib
import json
import logging
import sys
import time
from pathlib import Path
from typing import Any

from PIL import Image

from ...config import DATA_DIR
from . import card as card_mod
from . import card_render, layered, live3d, spec

log = logging.getLogger("dracula.orb.selftest")

_SAMPLE_PARAMS: dict[str, dict[str, Any]] = {
    "idle": {"t": 0.0},
    "listening": {"t": 1.0, "level": 0.5},
    "thinking": {"t": 0.9},
    "acting": {"t": 0.3, "step": (2, 5)},
    "speaking": {"t": 0.7, "level": 0.7},
    "awaiting_approval": {"t": 0.0},
    "handoff": {"t": 0.0},
    "success": {"t": 0.2, "p": 0.3},
    "error": {"t": 0.0},
}


def _apply_win32_layered_frames(frames: list[tuple[str, Image.Image]], *, hold_s: float = 0.05) -> dict[str, Any]:
    """Create a temporary topmost WS_EX_LAYERED Win32 popup and push each frame via UpdateLayeredWindow."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    ws_popup = 0x80000000
    ws_ex_layered = layered.WS_EX_LAYERED
    ws_ex_topmost = 0x00000008
    ws_ex_toolwindow = 0x00000080
    ws_ex_transparent = layered.WS_EX_TRANSPARENT
    ws_ex_noactivate = 0x08000000
    sw_show_na = 8
    pm_remove = 1

    user32.CreateWindowExW.argtypes = [
        wintypes.DWORD,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.HWND,
        wintypes.HMENU,
        wintypes.HINSTANCE,
        wintypes.LPVOID,
    ]
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.DestroyWindow.argtypes = [wintypes.HWND]
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.PeekMessageW.argtypes = [
        ctypes.POINTER(wintypes.MSG),
        wintypes.HWND,
        wintypes.UINT,
        wintypes.UINT,
        wintypes.UINT,
    ]
    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wintypes.HMODULE

    hinst = kernel32.GetModuleHandleW(None)
    ex_style = ws_ex_layered | ws_ex_topmost | ws_ex_toolwindow | ws_ex_transparent | ws_ex_noactivate
    hwnd = user32.CreateWindowExW(
        ex_style,
        "STATIC",
        "DraculaOrbSelftest",
        ws_popup,
        40,
        40,
        112,
        112,
        0,
        0,
        hinst,
        None,
    )
    if not hwnd:
        return {"supported": False, "reason": "CreateWindowExW returned null HWND", "states_applied": {}}

    msg = wintypes.MSG()
    applied: dict[str, bool] = {}
    try:
        user32.ShowWindow(hwnd, sw_show_na)
        for state, img in frames:
            ok = layered.apply_per_pixel_alpha(int(hwnd), img)
            applied[state] = bool(ok)
            while user32.PeekMessageW(ctypes.byref(msg), hwnd, 0, 0, pm_remove):
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
            if hold_s > 0:
                time.sleep(hold_s)
    finally:
        with contextlib.suppress(Exception):
            user32.DestroyWindow(hwnd)
    return {"supported": True, "mode": "win32_layered", "states_applied": applied}


def _apply_linux_overlay_frames(frames: list[tuple[str, Image.Image]], *, hold_s: float = 0.05) -> dict[str, Any]:
    from .linux_overlay import GtkOrbOverlay

    ov = GtkOrbOverlay("DraculaOrbSelftest")
    if not ov.create(112, 112, 40, 40):
        return {"supported": False, "mode": ov.mode, "reason": ov.mode_detail, "states_applied": {}}
    applied: dict[str, bool] = {}
    try:
        ov.show()
        for state, img in frames:
            ok = ov.set_image(img)
            applied[state] = bool(ok)
            ov.pump_events()
            if hold_s > 0:
                time.sleep(hold_s)
    finally:
        ov.destroy()
    return {"supported": True, "mode": ov.mode, "states_applied": applied}


def run_orb_selftest(
    output_dir: Path | None = None,
    *,
    live_window: bool = True,
    hold_s: float = 0.04,
) -> dict[str, Any]:
    """Render every orb state + approval card and exercise the native layered/overlay path."""
    out = Path(output_dir) if output_dir is not None else (DATA_DIR / "orb_selftest")
    out.mkdir(parents=True, exist_ok=True)

    frames: list[tuple[str, Image.Image]] = []
    files: dict[str, str] = {}
    for state in spec.LOOKS:
        if state == "hidden":
            continue
        params = _SAMPLE_PARAMS.get(state, {})
        if "p" in params:
            params = {k: v for k, v in params.items() if k != "p"}
            params["state_age"] = 0.25
        img = live3d.render_3d(state, dpi=1.0, with_glow=True, **params)
        target = out / f"orb_{state}.png"
        img.save(target, format="PNG")
        frames.append((state, img))
        files[state] = str(target)

    sample_card = card_mod.ApprovalCard(
        approval_id="selftest1",
        tool="file_write",
        summary="Create quick summary note",
        args={"path": "notes/summary.md"},
        tier=1,
        reason="Verification preview",
    )
    card_img = card_render.render_card(sample_card, dpi=1.0)
    card_path = out / "approval_card.png"
    card_img.save(card_path, format="PNG")
    files["approval_card"] = str(card_path)

    window_result: dict[str, Any] = {"supported": False, "mode": "offscreen_only", "states_applied": {}}
    if live_window:
        try:
            if sys.platform == "win32":
                window_result = _apply_win32_layered_frames(frames, hold_s=hold_s)
            elif sys.platform.startswith("linux"):
                window_result = _apply_linux_overlay_frames(frames, hold_s=hold_s)
        except Exception as exc:
            window_result = {"supported": False, "mode": "error", "reason": str(exc), "states_applied": {}}

    all_applied = bool(window_result.get("supported")) and all(
        bool(window_result.get("states_applied", {}).get(st)) for st, _ in frames
    )
    report: dict[str, Any] = {
        "ok": len(frames) == 9 and (all_applied if (live_window and sys.platform == "win32") else True),
        "platform": sys.platform,
        "output_dir": str(out),
        "frames": files,
        "window": window_result,
    }
    (out / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report
