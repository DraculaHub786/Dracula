"""Win32 rotating blood-red layered border windows tracking target application windows (Step 4)."""

from __future__ import annotations

import contextlib
import ctypes
import logging
import sys
import threading
import time
from collections.abc import Callable
from ctypes import wintypes
from typing import Any

from .. import self_target
from . import border, layered
from .win32_overlay import (
    _WNDCLASSEXW,
    _WNDPROC,
    CS_DBLCLKS,
    ERROR_CLASS_ALREADY_EXISTS,
    HWND_TOPMOST,
    PM_REMOVE,
    SW_HIDE,
    SWP_NOACTIVATE,
    SWP_NOMOVE,
    SWP_NOSIZE,
    WS_EX_LAYERED,
    WS_EX_NOACTIVATE,
    WS_EX_TOOLWINDOW,
    WS_EX_TOPMOST,
    WS_EX_TRANSPARENT,
    WS_POPUP,
    _bind_user32_signatures,
)

log = logging.getLogger("dracula.orb.border")

_BORDER_CLASS_NAME = "DraculaTargetGlowBorder"
DWMWA_EXTENDED_FRAME_BOUNDS = 9
DWMWA_CLOAKED = 14
WDA_EXCLUDEFROMCAPTURE = 0x11
GWL_EXSTYLE = layered.GWL_EXSTYLE
GW_HWNDPREV = 3
HWND_TOP = 0
HWND_NOTOPMOST = -2
SWP_SHOWWINDOW = 0x0040
MONITOR_DEFAULTTONEAREST = 0x00000002


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]


def _default_wndproc(hwnd: int, msg: int, wparam: int, lparam: int) -> int:
    return int(ctypes.windll.user32.DefWindowProcW(hwnd, msg, wparam, lparam))


def _window_title(u32: Any, hwnd: int) -> str:
    n = int(u32.GetWindowTextLengthW(hwnd))
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    u32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def _window_pid(u32: Any, hwnd: int) -> int | None:
    pid = wintypes.DWORD(0)
    u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value if pid.value else None


def _is_cloaked(dwmapi: Any, hwnd: int) -> bool:
    if dwmapi is None:
        return False
    cloaked = ctypes.c_uint(0)
    with contextlib.suppress(Exception):
        hr = dwmapi.DwmGetWindowAttribute(
            wintypes.HWND(hwnd),
            wintypes.DWORD(DWMWA_CLOAKED),
            ctypes.byref(cloaked),
            ctypes.sizeof(cloaked),
        )
        if hr == 0:
            return bool(cloaked.value)
    return False


def _is_topmost(u32: Any, hwnd: int) -> bool:
    get_long = getattr(u32, "GetWindowLongPtrW", None) or u32.GetWindowLongW
    return bool(get_long(hwnd, GWL_EXSTYLE) & WS_EX_TOPMOST)


def _z_insert_after(u32: Any, target: int, own_hwnds: set[int]) -> tuple[int, bool]:
    """Return `(hWndInsertAfter, target_is_topmost)` to place strips directly above `target`."""
    target_tm = _is_topmost(u32, target)
    prev = u32.GetWindow(target, GW_HWNDPREV)
    steps = 0
    while prev and steps < 64:
        if prev in own_hwnds:
            prev = u32.GetWindow(prev, GW_HWNDPREV)
            steps += 1
            continue
        if not target_tm and _is_topmost(u32, prev):
            return HWND_TOP, False
        return prev, target_tm
    return (HWND_TOPMOST if target_tm else HWND_TOP), target_tm


def _strips_above_target(u32: Any, target: int, strips: list[int]) -> bool:
    """True when `strips` already sit contiguously right above `target` in the same Z-band."""
    if _is_topmost(u32, strips[0]) != _is_topmost(u32, target):
        return False
    cur = u32.GetWindow(target, GW_HWNDPREV)
    for h in reversed(strips):
        if cur != h:
            return False
        cur = u32.GetWindow(h, GW_HWNDPREV)
    return True


def _is_border_candidate(u32: Any, dwmapi: Any, hwnd: int, exclude: set[int]) -> bool:
    if not hwnd or hwnd in exclude or not u32.IsWindow(hwnd) or not u32.IsWindowVisible(hwnd):
        return False
    ex_style = int((getattr(u32, "GetWindowLongPtrW", None) or u32.GetWindowLongW)(hwnd, GWL_EXSTYLE))
    if ex_style & WS_EX_TOOLWINDOW:
        return False
    if _is_cloaked(dwmapi, hwnd):
        return False
    title = _window_title(u32, hwnd)
    if not title:
        return False
    pid = _window_pid(u32, hwnd)
    return self_target.refusal_reason(title, pid) is None


def _extended_bounds(u32: Any, dwmapi: Any, hwnd: int) -> border.Rect | None:
    rect = wintypes.RECT()
    ok = False
    if dwmapi is not None:
        with contextlib.suppress(Exception):
            hr = dwmapi.DwmGetWindowAttribute(
                wintypes.HWND(hwnd),
                wintypes.DWORD(DWMWA_EXTENDED_FRAME_BOUNDS),
                ctypes.byref(rect),
                ctypes.sizeof(rect),
            )
            ok = hr == 0
    if not ok and not u32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return None
    left, top, right, bottom = rect.left, rect.top, rect.right, rect.bottom
    if right - left <= 4 or bottom - top <= 4:
        return None
    return (left, top, right, bottom)


def _window_dpi_scale(u32: Any, hwnd: int) -> float:
    with contextlib.suppress(Exception):
        fn = getattr(u32, "GetDpiForWindow", None)
        if fn is not None:
            dpi = int(fn(wintypes.HWND(hwnd)))
            if dpi > 0:
                return max(1.0, dpi / 96.0)
    with contextlib.suppress(Exception):
        fn_sys = getattr(u32, "GetDpiForSystem", None)
        if fn_sys is not None:
            dpi = int(fn_sys())
            if dpi > 0:
                return max(1.0, dpi / 96.0)
    return 1.0


def _draw_inside_window(u32: Any, hwnd: int, rect: border.Rect, thickness: int) -> bool:
    if u32.IsZoomed(hwnd):
        return True
    with contextlib.suppress(Exception):
        hmon = u32.MonitorFromWindow(wintypes.HWND(hwnd), MONITOR_DEFAULTTONEAREST)
        if hmon:
            mi = _MONITORINFO()
            mi.cbSize = ctypes.sizeof(_MONITORINFO)
            if u32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                mon = mi.rcMonitor
                left, top, right, bottom = rect
                if (
                    left - mon.left < thickness
                    or top - mon.top < thickness
                    or mon.right - right < thickness
                    or mon.bottom - bottom < thickness
                ):
                    return True
    return False


class BorderController:
    """No-op target-window border controller used outside Windows or under tests."""

    def snapshot_windows(self) -> set[int]:
        return set()

    def attach_after(self, tool_name: str, before: set[int]) -> int:
        return 0

    def show(self, hwnd: int) -> None:
        return None

    def schedule_hide(self, delay_s: float = border.BORDER_LINGER_S) -> None:
        return None

    def clear(self) -> None:
        return None


class Win32BorderController(BorderController):
    """Manages four Win32 layered strip windows outlining an active target window."""

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._target_hwnd: int = 0
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._hide_timer: threading.Timer | None = None
        self._generation = 0  # bumped by clear(), so a late attach cannot redraw
        self._armed = 0
        self._pending_hide: float | None = None
        self._own_hwnds: set[int] = set()
        self._wndproc_ref: Any = None

    def snapshot_windows(self) -> set[int]:
        with self._lock:
            self._armed = self._generation
            self._pending_hide = None
        if sys.platform != "win32":
            return set()
        return set(self._visible_windows())

    def _visible_windows(self) -> list[int]:
        u32 = ctypes.windll.user32
        dwmapi = getattr(ctypes.windll, "dwmapi", None)
        with self._lock:
            exclude = set(self._own_hwnds)
        found: list[int] = []

        enum_cb = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _visit(hwnd: int, _lparam: int) -> bool:
            h = hwnd
            if _is_border_candidate(u32, dwmapi, h, exclude):
                found.append(h)
            return True

        u32.EnumWindows(enum_cb(_visit), 0)
        return found

    def _foreground_candidate(self) -> int:
        u32 = ctypes.windll.user32
        dwmapi = getattr(ctypes.windll, "dwmapi", None)
        with self._lock:
            exclude = set(self._own_hwnds)
        fg = int(u32.GetForegroundWindow() or 0)
        if _is_border_candidate(u32, dwmapi, fg, exclude):
            return fg
        visible = self._visible_windows()
        return visible[0] if visible else 0

    def attach_after(self, tool_name: str, before: set[int]) -> int:
        if sys.platform != "win32" or not border.should_outline_tool(tool_name):
            return 0
        initial_fg = self._foreground_candidate()
        if tool_name in border.LAUNCH_BORDER_TOOLS:
            deadline = self._clock() + border.LAUNCH_POLL_TIMEOUT_S
            while True:
                after = self._visible_windows()
                new_hwnd = next((h for h in after if h not in before), 0)
                if new_hwnd:
                    chosen = new_hwnd
                    break
                fg = self._foreground_candidate()
                if fg and fg != initial_fg:
                    chosen = fg
                    break
                if self._clock() >= deadline:
                    chosen = border.pick_window(before, after, fg)
                    break
                time.sleep(0.08)
        else:
            after = self._visible_windows()
            fg = self._foreground_candidate()
            chosen = border.pick_window(before, after, fg)
        if chosen and self._armed == self._generation:
            self.show(chosen)
        return chosen

    def show(self, hwnd: int) -> None:
        if sys.platform != "win32" or not hwnd:
            return
        with self._lock:
            if self._hide_timer is not None:
                self._hide_timer.cancel()
                self._hide_timer = None
            self._target_hwnd = hwnd
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop = threading.Event()
            stop_evt = self._stop
            t = threading.Thread(target=self._run_loop, args=(stop_evt,), name="dracula-border", daemon=True)
            self._thread = t
            t.start()
            if self._pending_hide is not None:  # the run finished before the window was found
                self._start_hide_timer(self._pending_hide)

    def schedule_hide(self, delay_s: float = border.BORDER_LINGER_S) -> None:
        with self._lock:
            self._pending_hide = delay_s
            if self._thread is not None and self._thread.is_alive():
                self._start_hide_timer(delay_s)

    def _start_hide_timer(self, delay_s: float) -> None:
        """Caller holds the lock."""
        if self._hide_timer is not None:
            self._hide_timer.cancel()
        self._hide_timer = threading.Timer(max(0.1, float(delay_s)), self.clear)
        self._hide_timer.daemon = True
        self._hide_timer.start()

    def clear(self) -> None:
        with self._lock:
            self._generation += 1
            self._pending_hide = None
            if self._hide_timer is not None:
                self._hide_timer.cancel()
                self._hide_timer = None
            self._target_hwnd = 0
            self._stop.set()
            thread = self._thread
            self._thread = None
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=0.5)

    def _create_strip_windows(self, u32: Any, k32: Any) -> list[int]:
        _bind_user32_signatures(u32, k32)
        hinst = k32.GetModuleHandleW(None)
        if self._wndproc_ref is None:
            self._wndproc_ref = _WNDPROC(_default_wndproc)
        wc = _WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(_WNDCLASSEXW)
        wc.style = CS_DBLCLKS
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = hinst
        wc.lpszClassName = _BORDER_CLASS_NAME
        atom = u32.RegisterClassExW(ctypes.byref(wc))
        if not atom:
            err = ctypes.get_last_error() or getattr(k32, "GetLastError", lambda: 0)()
            if err not in (0, ERROR_CLASS_ALREADY_EXISTS):
                log.debug("RegisterClassExW for border returned %s", err)

        ex_style = WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
        hwnds: list[int] = []
        for idx in range(4):
            h = u32.CreateWindowExW(
                ex_style,
                _BORDER_CLASS_NAME,
                f"DraculaBorder-{idx}",
                WS_POPUP,
                0,
                0,
                1,
                1,
                None,
                None,
                hinst,
                None,
            )
            if h:
                with contextlib.suppress(Exception):
                    u32.SetWindowDisplayAffinity(wintypes.HWND(h), wintypes.DWORD(WDA_EXCLUDEFROMCAPTURE))
                hwnds.append(int(h))
        return hwnds

    def _run_loop(self, stop_evt: threading.Event) -> None:
        u32 = ctypes.windll.user32
        g32 = ctypes.windll.gdi32
        k32 = ctypes.windll.kernel32
        dwmapi = getattr(ctypes.windll, "dwmapi", None)
        with contextlib.suppress(Exception):
            u32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))  # PER_MONITOR_AWARE_V2
        strips = self._create_strip_windows(u32, k32)
        if len(strips) != 4:
            for h in strips:
                with contextlib.suppress(Exception):
                    u32.DestroyWindow(h)
            return
        with self._lock:
            self._own_hwnds = set(strips)

        msg = wintypes.MSG()
        cached_key: tuple[border.Rect, int, bool] | None = None
        cached_fields: tuple[border.StripField, ...] = ()
        hidden = False
        interval_s = 1.0 / border.BORDER_FPS
        # perf_counter: the monotonic clock can tick in 15.6 ms steps on Windows, which stutters.
        started = time.perf_counter()
        next_frame = started
        winmm = getattr(ctypes.windll, "winmm", None)
        if winmm is not None:
            winmm.timeBeginPeriod(1)  # 1 ms sleeps while the border is visible
        tracked_target = 0

        try:
            while not stop_evt.is_set():
                while u32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_REMOVE):
                    u32.TranslateMessage(ctypes.byref(msg))
                    u32.DispatchMessageW(ctypes.byref(msg))

                with self._lock:
                    target = self._target_hwnd
                if target != tracked_target:
                    tracked_target = target
                    cached_key = None

                if not target or not u32.IsWindow(target):
                    break

                if u32.IsIconic(target) or not u32.IsWindowVisible(target):
                    if not hidden:
                        for h in strips:
                            u32.ShowWindow(h, SW_HIDE)
                        hidden = True
                    stop_evt.wait(interval_s)
                    continue

                rect = _extended_bounds(u32, dwmapi, target)
                if rect is None:
                    stop_evt.wait(interval_s)
                    continue

                scale = _window_dpi_scale(u32, target)
                thickness = max(8, round(border.BORDER_BASE_PX * scale))
                inside = _draw_inside_window(u32, target, rect, thickness)
                key = (rect, thickness, inside)
                bounds_changed = key != cached_key or hidden
                if key != cached_key:
                    cached_fields = border.build_strip_fields(rect, thickness, inside=inside)
                    cached_key = key

                phase = ((time.perf_counter() - started) / border.BORDER_TURN_S) % 1.0
                for h, field in zip(strips, cached_fields, strict=True):
                    sx, sy, sr, sb = field.rect
                    sw, sh = sr - sx, sb - sy
                    bgra = border.render_strip_bgra(field, phase)
                    layered.apply_bgra_surface(h, bgra, sw, sh, pos=(sx, sy), user32=u32, gdi32=g32)
                if bounds_changed or not _strips_above_target(u32, target, strips):
                    insert_after, target_tm = _z_insert_after(u32, target, self._own_hwnds)
                    if target_tm != _is_topmost(u32, strips[0]):
                        band = HWND_TOPMOST if target_tm else HWND_NOTOPMOST
                        for h in strips:
                            u32.SetWindowPos(h, band, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE)
                    after = insert_after
                    for h, field in zip(strips, cached_fields, strict=True):
                        sx, sy, sr, sb = field.rect
                        sw, sh = sr - sx, sb - sy
                        if bounds_changed:
                            u32.SetWindowPos(h, after, sx, sy, sw, sh, SWP_NOACTIVATE | SWP_SHOWWINDOW)
                        else:
                            u32.SetWindowPos(h, after, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE)
                        after = h
                hidden = False

                next_frame = max(next_frame + interval_s, time.perf_counter())
                stop_evt.wait(next_frame - time.perf_counter())
        except Exception:
            log.debug("border render loop exited", exc_info=True)
        finally:
            if winmm is not None:
                winmm.timeEndPeriod(1)
            with self._lock:
                self._own_hwnds = set()
                if self._stop is stop_evt:
                    self._thread = None
            for h in strips:
                with contextlib.suppress(Exception):
                    u32.DestroyWindow(h)


def create_border_controller() -> BorderController:
    """Create the active OS border controller (Win32 on Windows, no-op elsewhere)."""
    if sys.platform == "win32":
        return Win32BorderController()
    return BorderController()
