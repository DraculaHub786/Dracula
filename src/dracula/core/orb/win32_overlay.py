"""Native Win32 WS_EX_LAYERED + UpdateLayeredWindow orb & card overlay (replaces Win32 pywebview).

pywebview 6.x / WebView2 on Windows 11 renders the desktop orb via ``LWA_COLORKEY`` on
``#00ff00``, which fails to key out under WebView2 DirectComposition and leaves a solid lime
rectangle around the orb. This module hosts a pure ``WS_EX_LAYERED`` Win32 popup updated
via :func:`layered.apply_per_pixel_alpha` (`UpdateLayeredWindow` + premultiplied BGRA) so the
orb, its soft radial glow, and approval cards composite with genuine per-pixel alpha, zero
focus steal (`WS_EX_NOACTIVATE` + `SW_SHOWNA`), `WS_EX_TRANSPARENT` click-through toggled by
`Alt`/6px-edge drag or visible cards, and native hit-testing on card buttons.
"""

from __future__ import annotations

import contextlib
import ctypes
import logging
import sys
from collections.abc import Callable
from ctypes import wintypes
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

from PIL import Image

from . import layered

log = logging.getLogger("dracula.orb.win32")

_CLASS_NAME = "DraculaOrbLayeredOverlay"

WS_POPUP = 0x80000000
WS_EX_TOPMOST = 0x00000008
WS_EX_TRANSPARENT = layered.WS_EX_TRANSPARENT
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = layered.WS_EX_LAYERED
WS_EX_NOACTIVATE = 0x08000000

CS_DBLCLKS = 0x0008

SW_HIDE = 0
SW_SHOWNA = 8
HWND_TOPMOST = -1

SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010

WM_DESTROY = 0x0002
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203

PM_REMOVE = 0x0001
VK_MENU = 0x12
SPI_GETWORKAREA = 0x0030
SM_CXSCREEN = 0
SM_CYSCREEN = 1
IDC_ARROW = 32512
ERROR_CLASS_ALREADY_EXISTS = 1410

_LABEL_TO_ACTION: dict[str, str] = {
    "Approve": "approve",
    "Cancel": "cancel",
    "Edit": "edit",
    "Allow for session": "session",
}

if sys.platform == "win32":
    _WNDPROC = ctypes.WINFUNCTYPE(
        ctypes.c_ssize_t,
        wintypes.HWND,
        wintypes.UINT,
        ctypes.c_size_t,
        ctypes.c_ssize_t,
    )
else:  # pragma: no cover - used only on non-Windows type checks / tests with mocks
    _WNDPROC = ctypes.CFUNCTYPE(
        ctypes.c_ssize_t,
        wintypes.HWND,
        wintypes.UINT,
        ctypes.c_size_t,
        ctypes.c_ssize_t,
    )


class _WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", _WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HANDLE),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HANDLE),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", wintypes.HANDLE),
    ]


@dataclass(frozen=True)
class ButtonBox:
    """Hit-test rectangle in 1x image pixels for one rendered approval card button."""

    left: int
    top: int
    right: int
    bottom: int
    action: str

    def contains(self, x: int, y: int) -> bool:
        return self.left <= x <= self.right and self.top <= y <= self.bottom


def card_button_boxes(card: Any, *, dpi: float = 1.0) -> tuple[ButtonBox, ...]:
    """Compute exact 1x hit-test boxes matching `card_render.render_card`."""
    from .card_render import BUTTON_GAP, BUTTON_H, SUPERSAMPLE, _measure

    s = SUPERSAMPLE
    _big_w, big_h, layout = _measure(card, dpi)
    pad = int(layout["pad"])  # type: ignore[arg-type]
    inner = int(layout["inner"])  # type: ignore[arg-type]
    buttons = card.buttons()
    if not buttons:
        return ()

    gap_scaled = round(BUTTON_GAP * dpi * s)
    bw = (inner - gap_scaled) // 2
    bh = round(BUTTON_H * dpi * s)
    step = bh + gap_scaled
    rows = (len(buttons) + 1) // 2
    first_row_y = big_h - pad - rows * step + gap_scaled

    out: list[ButtonBox] = []
    for index, label in enumerate(buttons):
        action = _LABEL_TO_ACTION.get(label)
        if not action:
            continue
        row, column = divmod(index, 2)
        bx = pad + column * (bw + gap_scaled)
        by = first_row_y + row * step
        out.append(
            ButtonBox(
                left=round(bx / s),
                top=round(by / s),
                right=round((bx + bw) / s),
                bottom=round((by + bh) / s),
                action=action,
            )
        )
    return tuple(out)


def primary_screen(*, user32: Any = None) -> Any | None:
    """Return the primary Win32 work area (excluding taskbar) as a screen-like namespace."""
    if sys.platform != "win32" and user32 is None:
        return None
    try:
        u32 = user32 or ctypes.windll.user32
        rect = wintypes.RECT()
        if u32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(rect), 0):
            width = int(rect.right - rect.left)
            height = int(rect.bottom - rect.top)
            if width > 0 and height > 0:
                return SimpleNamespace(x=int(rect.left), y=int(rect.top), width=width, height=height)
        cx = int(u32.GetSystemMetrics(SM_CXSCREEN))
        cy = int(u32.GetSystemMetrics(SM_CYSCREEN))
        if cx > 0 and cy > 0:
            return SimpleNamespace(x=0, y=0, width=cx, height=cy)
    except Exception:
        log.debug("Win32 screen probe failed", exc_info=True)
    return None


def _signed_xy_from_lparam(lparam: int) -> tuple[int, int]:
    return (
        int(ctypes.c_short(lparam & 0xFFFF).value),
        int(ctypes.c_short((lparam >> 16) & 0xFFFF).value),
    )


def _bind_user32_signatures(u32: Any, k32: Any) -> None:
    """Configure 64-bit safe ctypes signatures when using real Win32 DLLs."""
    sigs: list[tuple[Any, list[Any], Any]] = [
        (getattr(k32, "GetModuleHandleW", None), [wintypes.LPCWSTR], wintypes.HMODULE),
        (getattr(u32, "LoadCursorW", None), [wintypes.HINSTANCE, wintypes.LPCWSTR], wintypes.HANDLE),
        (getattr(u32, "RegisterClassExW", None), [ctypes.POINTER(_WNDCLASSEXW)], wintypes.ATOM),
        (
            getattr(u32, "CreateWindowExW", None),
            [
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
            ],
            wintypes.HWND,
        ),
        (getattr(u32, "DestroyWindow", None), [wintypes.HWND], wintypes.BOOL),
        (getattr(u32, "ShowWindow", None), [wintypes.HWND, ctypes.c_int], wintypes.BOOL),
        (
            getattr(u32, "SetWindowPos", None),
            [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT],
            wintypes.BOOL,
        ),
        (
            getattr(u32, "DefWindowProcW", None),
            [wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t],
            ctypes.c_ssize_t,
        ),
        (
            getattr(u32, "PeekMessageW", None),
            [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT],
            wintypes.BOOL,
        ),
        (getattr(u32, "TranslateMessage", None), [ctypes.POINTER(wintypes.MSG)], wintypes.BOOL),
        (getattr(u32, "DispatchMessageW", None), [ctypes.POINTER(wintypes.MSG)], ctypes.c_ssize_t),
        (getattr(u32, "GetCursorPos", None), [ctypes.POINTER(wintypes.POINT)], wintypes.BOOL),
        (getattr(u32, "GetAsyncKeyState", None), [ctypes.c_int], ctypes.c_short),
        (getattr(u32, "SetCapture", None), [wintypes.HWND], wintypes.HWND),
        (getattr(u32, "ReleaseCapture", None), [], wintypes.BOOL),
    ]
    for fn, argtypes, restype in sigs:
        if fn is not None and hasattr(fn, "restype"):
            fn.argtypes = argtypes
            fn.restype = restype


class Win32LayeredOverlay:
    """Native Win32 layered popup window backing `OrbWindow` on Windows."""

    def __init__(
        self,
        name: str = "Dracula",
        *,
        drag_controller: layered.DragHandleController | None = None,
        user32: Any = None,
        gdi32: Any = None,
        kernel32: Any = None,
    ) -> None:
        self.name = name
        self._drag_controller = drag_controller or layered.DragHandleController()
        self._user32 = user32
        self._gdi32 = gdi32
        self._kernel32 = kernel32
        self.hwnd: int = 0
        self.available = False
        self._x = 0
        self._y = 0
        self._width = 112
        self._height = 112
        self._visible = False
        self._click_through = True
        self._image: Image.Image | None = None
        self._card: Any = None
        self._card_buttons: tuple[ButtonBox, ...] = ()
        self._pressed_action: str | None = None
        self._dragging = False
        self._drag_moved = False
        self._drag_origin: tuple[int, int] | None = None
        self._drag_window: tuple[int, int] | None = None
        self._wndproc_ref: Any = None

        self.on_move: Callable[[int, int], Any] | None = None
        self.on_reset: Callable[[], Any] | None = None
        self.on_card_action: Callable[[str, Any], Any] | None = None

    @property
    def x(self) -> int:
        return self._x

    @property
    def y(self) -> int:
        return self._y

    @property
    def width(self) -> int:
        return self._width

    @property
    def height(self) -> int:
        return self._height

    def create(self, width: int, height: int, x: int | None = None, y: int | None = None) -> bool:
        if sys.platform != "win32" and self._user32 is None:
            return False
        u32 = self._user32 or ctypes.windll.user32
        k32 = self._kernel32 or ctypes.windll.kernel32
        self._user32 = u32
        self._kernel32 = k32
        if self._gdi32 is None and sys.platform == "win32":
            self._gdi32 = ctypes.windll.gdi32
        _bind_user32_signatures(u32, k32)

        self._width = max(1, int(width))
        self._height = max(1, int(height))
        if x is not None:
            self._x = int(x)
        if y is not None:
            self._y = int(y)

        try:
            hinst = k32.GetModuleHandleW(None)
            self._wndproc_ref = _WNDPROC(self._wndproc)
            wc = _WNDCLASSEXW()
            wc.cbSize = ctypes.sizeof(_WNDCLASSEXW)
            wc.style = CS_DBLCLKS
            wc.lpfnWndProc = self._wndproc_ref
            wc.hInstance = hinst
            wc.hCursor = u32.LoadCursorW(None, ctypes.cast(IDC_ARROW, wintypes.LPCWSTR))
            wc.lpszClassName = _CLASS_NAME

            atom = u32.RegisterClassExW(ctypes.byref(wc))
            if not atom:
                last_err = ctypes.get_last_error() or getattr(k32, "GetLastError", lambda: 0)()
                if last_err not in (0, ERROR_CLASS_ALREADY_EXISTS):
                    log.warning("RegisterClassExW failed (%s)", last_err)

            ex_style = (
                WS_EX_LAYERED
                | WS_EX_TOPMOST
                | WS_EX_TOOLWINDOW
                | WS_EX_TRANSPARENT
                | WS_EX_NOACTIVATE
            )
            hwnd = u32.CreateWindowExW(
                ex_style,
                _CLASS_NAME,
                self.name,
                WS_POPUP,
                self._x,
                self._y,
                self._width,
                self._height,
                None,
                None,
                hinst,
                None,
            )
            if not hwnd:
                log.warning("Win32 CreateWindowExW for orb returned 0")
                return False
            self.hwnd = int(hwnd)
            self.available = True
            self._click_through = True
            return True
        except Exception:
            log.exception("failed to create Win32 layered orb overlay")
            self.hwnd = 0
            self.available = False
            return False

    def _hit_button(self, lx: int, ly: int) -> str | None:
        for box in self._card_buttons:
            if box.contains(lx, ly):
                return box.action
        return None

    def _cursor_screen_pos(self) -> tuple[int, int] | None:
        if self._user32 is None:
            return None
        pt = wintypes.POINT()
        if self._user32.GetCursorPos(ctypes.byref(pt)):
            return int(pt.x), int(pt.y)
        return None

    def _wndproc(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        if msg == WM_LBUTTONDOWN:
            lx, ly = _signed_xy_from_lparam(lparam)
            hit = self._hit_button(lx, ly)
            if hit is not None:
                self._pressed_action = hit
                return 0
            self._pressed_action = None
            cursor = self._cursor_screen_pos()
            if cursor is not None:
                self._dragging = True
                self._drag_moved = False
                self._drag_origin = cursor
                self._drag_window = (self._x, self._y)
                with contextlib.suppress(Exception):
                    self._user32.SetCapture(hwnd)
            return 0

        if msg == WM_MOUSEMOVE:
            if self._dragging and self._drag_origin is not None and self._drag_window is not None:
                cursor = self._cursor_screen_pos()
                if cursor is not None:
                    dx = cursor[0] - self._drag_origin[0]
                    dy = cursor[1] - self._drag_origin[1]
                    if dx or dy:
                        self._drag_moved = True
                        self.move(self._drag_window[0] + dx, self._drag_window[1] + dy)
            return 0

        if msg == WM_LBUTTONUP:
            lx, ly = _signed_xy_from_lparam(lparam)
            if self._dragging:
                self._dragging = False
                self._drag_origin = None
                self._drag_window = None
                with contextlib.suppress(Exception):
                    self._user32.ReleaseCapture()
                if self._drag_moved and callable(self.on_move):
                    with contextlib.suppress(Exception):
                        self.on_move(self._x, self._y)
                return 0
            pressed = self._pressed_action
            self._pressed_action = None
            if pressed is not None and self._hit_button(lx, ly) == pressed and callable(self.on_card_action):
                with contextlib.suppress(Exception):
                    self.on_card_action(pressed, self._card)
            return 0

        if msg == WM_LBUTTONDBLCLK:
            lx, ly = _signed_xy_from_lparam(lparam)
            if self._hit_button(lx, ly) is None and callable(self.on_reset):
                with contextlib.suppress(Exception):
                    self.on_reset()
            return 0

        if msg == WM_DESTROY:
            self._visible = False
            self.available = False
            self.hwnd = 0
            return 0

        if self._user32 is not None:
            return int(self._user32.DefWindowProcW(hwnd, msg, wparam, lparam))
        return 0

    def set_image(
        self,
        image: Image.Image,
        *,
        card: Any = None,
        button_boxes: tuple[ButtonBox, ...] = (),
    ) -> bool:
        """Composite an RGBA frame onto the layered window with per-pixel alpha."""
        if not self.available or not self.hwnd:
            return False
        rgba = image if image.mode == "RGBA" else image.convert("RGBA")
        self._image = rgba
        self._width, self._height = rgba.size
        self._card = card
        self._card_buttons = tuple(button_boxes) if card is not None else ()
        return layered.apply_per_pixel_alpha(
            self.hwnd,
            rgba,
            pos=(self._x, self._y),
            user32=self._user32,
            gdi32=self._gdi32,
        )

    def set_click_through(self, enabled: bool) -> bool:
        """Toggle `WS_EX_TRANSPARENT` cleanly while preserving `WS_EX_LAYERED`."""
        self._click_through = bool(enabled)
        if not self.available or not self.hwnd or self._user32 is None:
            return False
        try:
            u32 = self._user32
            get_long = getattr(u32, "GetWindowLongPtrW", None) or u32.GetWindowLongW
            set_long = getattr(u32, "SetWindowLongPtrW", None) or u32.SetWindowLongW
            if hasattr(get_long, "restype"):
                get_long.restype = ctypes.c_ssize_t
            if hasattr(set_long, "restype"):
                set_long.restype = ctypes.c_ssize_t
            style = int(get_long(self.hwnd, layered.GWL_EXSTYLE))
            updated = (style | WS_EX_TRANSPARENT) if self._click_through else (style & ~WS_EX_TRANSPARENT)
            if updated != style:
                set_long(self.hwnd, layered.GWL_EXSTYLE, updated)
            return True
        except Exception:
            log.debug("Win32 click-through toggle failed", exc_info=True)
            return False

    def move(self, x: int, y: int) -> None:
        self._x = int(x)
        self._y = int(y)
        if self.available and self.hwnd and self._user32 is not None:
            self._user32.SetWindowPos(
                self.hwnd,
                HWND_TOPMOST,
                self._x,
                self._y,
                0,
                0,
                SWP_NOSIZE | SWP_NOACTIVATE,
            )

    def resize(self, width: int, height: int) -> None:
        self._width = max(1, int(width))
        self._height = max(1, int(height))
        if self.available and self.hwnd and self._user32 is not None:
            self._user32.SetWindowPos(
                self.hwnd,
                HWND_TOPMOST,
                self._x,
                self._y,
                self._width,
                self._height,
                SWP_NOACTIVATE,
            )

    def show(self) -> None:
        if not self.available or not self.hwnd or self._user32 is None:
            return
        self._visible = True
        self._user32.SetWindowPos(
            self.hwnd,
            HWND_TOPMOST,
            0,
            0,
            0,
            0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
        )
        self._user32.ShowWindow(self.hwnd, SW_SHOWNA)

    def hide(self) -> None:
        if not self.available or not self.hwnd or self._user32 is None:
            return
        self._visible = False
        self._dragging = False
        self._user32.ShowWindow(self.hwnd, SW_HIDE)

    def destroy(self) -> None:
        hwnd = self.hwnd
        self.hwnd = 0
        self.available = False
        self._visible = False
        self._image = None
        if hwnd and self._user32 is not None:
            with contextlib.suppress(Exception):
                self._user32.DestroyWindow(hwnd)

    def _sync_drag_handle(self) -> None:
        """Poll Alt key and 6px edge hover while click-through is on."""
        if not self.available or not self._visible or self._user32 is None or self._dragging:
            return
        alt_held = bool(int(self._user32.GetAsyncKeyState(VK_MENU)) & 0x8000)
        edge_hovered = False
        cursor = self._cursor_screen_pos()
        if cursor is not None:
            lx = cursor[0] - self._x
            ly = cursor[1] - self._y
            edge_hovered = layered.is_edge_hover(lx, ly, self._width, self._height)
        self._drag_controller.update(alt_held=alt_held, edge_hovered=edge_hovered)
        desired = self._drag_controller.click_through
        if desired != self._click_through:
            self.set_click_through(desired)

    def pump_events(self, *, max_messages: int = 64) -> None:
        """Drain Win32 messages for this overlay without blocking."""
        if not self.available or not self.hwnd or self._user32 is None:
            return
        self._sync_drag_handle()
        msg = wintypes.MSG()
        for _ in range(max_messages):
            if not self._user32.PeekMessageW(ctypes.byref(msg), self.hwnd, 0, 0, PM_REMOVE):
                break
            self._user32.TranslateMessage(ctypes.byref(msg))
            self._user32.DispatchMessageW(ctypes.byref(msg))
