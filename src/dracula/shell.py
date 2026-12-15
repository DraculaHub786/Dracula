"""HUD window on the system web view (WebView2 on Windows, WKWebView on macOS).

Isolated here so the shell can be swapped later (ADR 2).
"""

from __future__ import annotations

import importlib
import logging
import sys
import webbrowser
from collections.abc import Callable
from typing import Any

import webview

from .config import DATA_DIR

log = logging.getLogger(__name__)


def force_foreground() -> bool:
    """Raise and focus the HUD window, even though another app has focus."""
    if sys.platform == "darwin":
        return _activate_macos()
    if sys.platform != "win32":
        return False
    return _force_foreground_windows()


def _activate_macos() -> bool:
    try:
        ns_application = importlib.import_module("AppKit").NSApplication
        app_helper = importlib.import_module("PyObjCTools.AppHelper")
    except ImportError:
        return False
    # AppKit may only be touched from the main thread; the wake word and hotkeys call from others.
    app_helper.callAfter(lambda: ns_application.sharedApplication().activateIgnoringOtherApps_(True))
    return True


def _force_foreground_windows() -> bool:
    """Windows refuses SetForegroundWindow from a background process unless that process just received input,
    so a synthetic Alt tap is sent first; a brief always-on-top flip guarantees the window is at least
    visible above everything else if focus is still refused.
    """
    import ctypes
    import os

    import win32con
    import win32gui
    import win32process

    target: list[int] = []
    my_pid = os.getpid()

    def visit(hwnd: int, _: object) -> bool:
        if win32gui.IsWindow(hwnd) and win32gui.IsWindowVisible(hwnd):
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            if pid == my_pid and win32gui.GetWindowText(hwnd):
                target.append(hwnd)
                return False
        return True

    try:
        win32gui.EnumWindows(visit, None)
    except win32gui.error:
        pass  # EnumWindows reports an error when the callback stops it early
    if not target:
        return False
    hwnd = target[0]
    # Never restore or show the window from here: doing that with raw Win32 calls leaves the embedded WebView2
    # un-painted (a black window). The caller restores through pywebview first; this only raises and focuses.
    flags = win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_SHOWWINDOW
    win32gui.SetWindowPos(hwnd, win32con.HWND_TOPMOST, 0, 0, 0, 0, flags)
    win32gui.SetWindowPos(hwnd, win32con.HWND_NOTOPMOST, 0, 0, 0, 0, flags)
    ctypes.windll.user32.keybd_event(0x12, 0, 0, 0)
    ctypes.windll.user32.keybd_event(0x12, 0, 2, 0)
    try:
        win32gui.SetForegroundWindow(hwnd)
    except win32gui.error:
        fg = win32gui.GetForegroundWindow()
        fg_tid = win32process.GetWindowThreadProcessId(fg)[0] if fg else 0
        cur_tid = ctypes.windll.kernel32.GetCurrentThreadId()
        if fg_tid and fg_tid != cur_tid:
            attached = bool(ctypes.windll.user32.AttachThreadInput(fg_tid, cur_tid, True))
            try:
                win32gui.BringWindowToTop(hwnd)
                win32gui.SetForegroundWindow(hwnd)
            except win32gui.error:
                return False
            finally:
                if attached:
                    ctypes.windll.user32.AttachThreadInput(fg_tid, cur_tid, False)
            return True
        return False
    return True


def run_window(url: str, window_ref: dict[str, Any], title: str = "Dracula", hidden: bool = False,
               on_closing: Callable[[], bool] | None = None,
               on_start: Callable[[], None] | None = None) -> None:
    """Blocks on the main thread until the window is closed (Linux falls back to browser on WebView errors)."""
    try:
        webview.settings["ALLOW_DOWNLOADS"] = True
        window = webview.create_window(
            title, url, width=1280, height=800, min_size=(1100, 680),
            frameless=True, easy_drag=False, background_color="#05080D", text_select=True, hidden=hidden,
        )
        window_ref["win"] = window
        if on_closing is not None:
            window.events.closing += on_closing
        options: dict[str, Any] = {"private_mode": False, "storage_path": str(DATA_DIR / "webview")}
        if sys.platform == "win32":
            from .tray import win_icon_path

            options["icon"] = str(win_icon_path())
        if on_start is not None:
            webview.start(on_start, **options)
            return
        webview.start(**options)
    except Exception as exc:
        if not sys.platform.startswith("linux"):
            raise
        log.warning("pywebview HUD unavailable on Linux (%s); falling back to browser HUD at %s", type(exc).__name__, url)
        window_ref["browser_fallback"] = True
        if not hidden:
            webbrowser.open(url)
        if on_start is not None:
            on_start()
