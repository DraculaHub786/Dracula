"""Running in the background (Windows): a notification-area icon, one running copy, and starting at sign-in.

When the HUD window is closed Dracula keeps running so the wake word and the summon hotkey still work. The icon
is how the user sees that it is running, whether the microphone is in use, and how they quit for real.

Built on pywin32 only. On other systems `AVAILABLE` is False and closing the window quits, as before.
"""

from __future__ import annotations

import importlib.util
import logging
import os
import sys
import threading
from collections.abc import Callable
from pathlib import Path

from .config import DATA_DIR, PORT, ROOT

log = logging.getLogger("dracula.tray")

_IS_LINUX = sys.platform.startswith("linux")
AVAILABLE = sys.platform == "win32" or (
    _IS_LINUX
    and bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
    and importlib.util.find_spec("pystray") is not None
)
_CLASS = "DraculaBackground"
_TITLE = f"DraculaBackground-{PORT}"  # per port, so a development copy does not answer for the installed one
_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_RUN_NAME = "Dracula"

_WM_APP = 0x8000
_WM_TRAY = _WM_APP + 1
_WM_SUMMON = _WM_APP + 2
_WM_NOTIFY = _WM_APP + 3
_WM_STATE = _WM_APP + 4
_OPEN, _WAKE, _QUIT = 1001, 1002, 1003


TRAY_STATES = ("idle", "listening", "thinking", "acting", "speaking", "attention", "error", "off")


def is_mono_tray_preferred() -> bool:
    """Use white mono tray icons on GNOME/Unity panels, colour elsewhere (C4.7)."""
    if not _IS_LINUX:
        return False
    desktop = (os.environ.get("XDG_CURRENT_DESKTOP") or "").lower()
    return any(tok in desktop for tok in ("gnome", "unity", "pantheon", "budgie"))


def win_icon_path() -> Path:
    """Return the Windows application icon, preferring supplied Dracula design assets (R2.4)."""
    for candidate in (
        ROOT / "design" / "app_icon" / "dracula.ico",
        ROOT / "packaging" / "icons" / "dracula.ico",
        ROOT / "assets" / "logo.ico",
    ):
        if candidate.is_file():
            return candidate
    return ROOT / "assets" / "logo.ico"


def tray_icon_path(state: str = "idle", *, mono: bool | None = None, size: int = 32) -> Path:
    """Resolve the supplied tray PNG asset for `state` (`design/tray/tray_<state>[_mono]_<size>.png`)."""
    clean_state = state if state in TRAY_STATES else ("attention" if state in ("awaiting_approval", "handoff") else "idle")
    use_mono = is_mono_tray_preferred() if mono is None else bool(mono)
    suffix = "_mono" if use_mono else ""
    valid_size = min((16, 22, 24, 32, 48, 64), key=lambda s: abs(s - size))
    candidate = ROOT / "design" / "tray" / f"tray_{clean_state}{suffix}_{valid_size}.png"
    if candidate.is_file():
        return candidate
    return ROOT / "packaging" / "icons" / "dracula_icon_64.png"


def effective_tray_state(raw_state: str, *, mic_active: bool) -> str:
    """Guarantee the tray `listening` icon matches real microphone state (Design Guide Rule #2)."""
    if raw_state == "listening" and not mic_active:
        return "idle"
    if raw_state in TRAY_STATES:
        return raw_state
    if raw_state in ("awaiting_approval", "handoff"):
        return "attention"
    if raw_state == "hidden":
        return "idle"
    return "idle"


def summon_running_copy() -> bool:
    """Ask a copy of Dracula that is already running to show its window. True if one was found."""
    if not AVAILABLE:
        return False
    import win32gui

    try:
        hwnd = win32gui.FindWindow(_CLASS, _TITLE)
    except win32gui.error:
        return False
    if not hwnd:
        return False
    try:
        win32gui.PostMessage(hwnd, _WM_SUMMON, 0, 0)
    except win32gui.error:
        return False
    return True


def login_command() -> str:
    """The command Windows runs at sign-in: no console window, and the HUD stays hidden until summoned."""
    exe = Path(sys.executable)
    windowless = exe.with_name("pythonw.exe")
    return f'"{windowless if windowless.exists() else exe}" -m dracula --background'


def _linux_autostart_path() -> Path:
    config_home = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return config_home / "autostart" / "dracula.desktop"


def starts_at_login() -> bool:
    if _IS_LINUX:
        entry = _linux_autostart_path()
        return entry.is_file() and login_command() in entry.read_text(encoding="utf-8", errors="replace")
    if not AVAILABLE or sys.platform != "win32":
        return False
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as key:
            value, _ = winreg.QueryValueEx(key, _RUN_NAME)
    except OSError:
        return False
    return str(value) == login_command()


def set_start_at_login(enabled: bool) -> None:
    """Add or remove Dracula's own entry in the current user's sign-in list. Nothing system-wide is touched."""
    if _IS_LINUX:
        entry = _linux_autostart_path()
        legacy_entry = entry.with_name("jarvis.desktop")  # legacy-migration-shim
        if enabled:
            entry.parent.mkdir(parents=True, exist_ok=True)
            entry.write_text(
                "[Desktop Entry]\nType=Application\nName=Dracula\n"
                f"Exec={login_command()}\nX-GNOME-Autostart-enabled=true\n",
                encoding="utf-8",
            )
            if legacy_entry.exists():
                legacy_entry.unlink()
        else:
            for item in (entry, legacy_entry):
                if item.exists():
                    item.unlink()
        return
    if not AVAILABLE or sys.platform != "win32":
        return
    import winreg

    # A brand-new Windows account may not have this key yet, so it is created when missing.
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, _RUN_NAME, 0, winreg.REG_SZ, login_command())
            try:
                winreg.DeleteValue(key, "Jarvis")  # legacy-migration-shim
            except FileNotFoundError:
                pass
            return
        for val_name in (_RUN_NAME, "Jarvis"):  # legacy-migration-shim
            try:
                winreg.DeleteValue(key, val_name)
            except FileNotFoundError:
                pass


class Tray:
    """The notification-area icon. Callbacks run on the icon's own thread and must not block for long.

    `status` returns (line shown in the tooltip and menu, whether the wake word is on).
    """

    def __init__(self, name: str, on_open: Callable[[], None], on_quit: Callable[[], None],
                 on_toggle_wake: Callable[[bool], None], status: Callable[[], tuple[str, bool]]) -> None:
        self.name = name
        self._on_open, self._on_quit, self._on_toggle_wake, self._status = on_open, on_quit, on_toggle_wake, status
        self._hwnd = 0
        self._icon = 0
        self._default_icon = 0
        self._win_icons: dict[str, int] = {}
        self._tip = ""
        self._tray_state = "idle"
        self._mic_active = False
        self._pending: tuple[str, str] | None = None
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, name="dracula-tray", daemon=True)
        self.active = False

    def start(self) -> bool:
        if not AVAILABLE:
            return False
        if _IS_LINUX:
            return self._start_linux()
        self._thread.start()
        self._ready.wait(5)
        return self.active

    def _load_linux_image(self, state: str = "idle"):
        from PIL import Image, ImageDraw

        path = tray_icon_path(state, mono=is_mono_tray_preferred(), size=64)
        if path.is_file():
            try:
                return Image.open(path).convert("RGBA")
            except OSError:
                pass
        image = Image.new("RGBA", (64, 64), (10, 14, 20, 255))
        draw = ImageDraw.Draw(image)
        draw.ellipse((6, 6, 57, 57), outline=(255, 255, 255, 255), width=4)
        return image

    def _start_linux(self) -> bool:
        try:
            import pystray  # type: ignore[import-not-found]
        except ImportError:
            return False

        image = self._load_linux_image(self._tray_state)

        def _toggle_wake(_icon: object, _item: object) -> None:
            _, wake_on = self._status()
            self._call(lambda: self._on_toggle_wake(not wake_on))

        menu = pystray.Menu(
            pystray.MenuItem(f"Open {self.name}", lambda _i, _m: self._call(self._on_open), default=True),
            pystray.MenuItem("Toggle wake word", _toggle_wake),
            pystray.MenuItem(f"Quit {self.name}", lambda _i, _m: self._call(self._on_quit)),
        )
        self._icon = pystray.Icon("dracula", image, self.name, menu)
        self._thread = threading.Thread(target=self._icon.run, name="dracula-linux-tray", daemon=True)
        self._thread.start()
        self.active = True
        return True

    def set_state(self, state: str, *, mic_active: bool = False) -> str:
        """Update tray state/icon using the `design/tray/` indicator set (C4.7)."""
        resolved = effective_tray_state(state, mic_active=mic_active)
        self._mic_active = bool(mic_active)
        if resolved == self._tray_state:
            return resolved
        self._tray_state = resolved
        if _IS_LINUX and self._icon:
            try:
                self._icon.icon = self._load_linux_image(resolved)
            except Exception:
                pass
        elif sys.platform == "win32" and self._hwnd:
            import win32gui

            try:
                win32gui.PostMessage(self._hwnd, _WM_STATE, 0, 0)
            except win32gui.error:
                pass
        return resolved

    def _load_win_state_icon(self, state: str) -> int:
        if state in self._win_icons:
            return self._win_icons[state]
        if state == "idle":
            if self._default_icon:
                self._win_icons[state] = self._default_icon
            return self._default_icon
        png_path = tray_icon_path(state, mono=False, size=32)
        if not png_path.is_file():
            return self._default_icon
        import win32con
        import win32gui
        from PIL import Image

        ico_dir = DATA_DIR / "tray_icons"
        ico_dir.mkdir(parents=True, exist_ok=True)
        ico_path = ico_dir / f"tray_{state}.ico"
        try:
            Image.open(png_path).convert("RGBA").save(ico_path, format="ICO", sizes=[(32, 32)])
            hicon = int(win32gui.LoadImage(0, str(ico_path), win32con.IMAGE_ICON, 32, 32, win32con.LR_LOADFROMFILE))
            if hicon:
                self._win_icons[state] = hicon
                return hicon
        except Exception:
            log.debug("could not load Win32 tray state icon for %s", state, exc_info=True)
        return self._default_icon

    def stop(self) -> None:
        if _IS_LINUX and self._icon:
            try:
                self._icon.stop()
            except Exception:
                pass
            self.active = False
            return
        if self._hwnd:
            import win32con
            import win32gui

            try:
                win32gui.PostMessage(self._hwnd, win32con.WM_CLOSE, 0, 0)
            except win32gui.error:
                pass
            self._thread.join(timeout=3)

    def notify(self, title: str, text: str) -> None:
        """Show a Windows notification from the icon."""
        if not self._hwnd:
            return
        import win32gui

        self._pending = (title[:63], text[:255])
        try:
            win32gui.PostMessage(self._hwnd, _WM_NOTIFY, 0, 0)
        except win32gui.error:
            pass

    # -- everything below runs on the icon's thread ---------------------------------------------

    def _tooltip(self) -> str:
        line, _ = self._status()
        return f"{self.name} · {line}"[:127] if line else self.name[:127]

    def _icon_data(self, flags: int, tip: str) -> tuple:
        return (self._hwnd, 0, flags, _WM_TRAY, self._icon, tip)

    def _add_icon(self) -> None:
        import win32gui

        self._tip = self._tooltip()
        flags = win32gui.NIF_ICON | win32gui.NIF_MESSAGE | win32gui.NIF_TIP
        try:
            win32gui.Shell_NotifyIcon(win32gui.NIM_ADD, self._icon_data(flags, self._tip))
            self.active = True
        except win32gui.error:
            # No taskbar yet (very early in sign-in). Explorer announces itself later and the icon is added then.
            log.info("the notification area is not ready yet; the icon will be added when it is")

    def _run(self) -> None:
        import win32api
        import win32con
        import win32gui

        try:
            instance = win32api.GetModuleHandle(None)
            taskbar_created = win32gui.RegisterWindowMessage("TaskbarCreated")
            window_class = win32gui.WNDCLASS()
            window_class.hInstance = instance
            window_class.lpszClassName = _CLASS
            window_class.lpfnWndProc = {
                _WM_TRAY: self._on_icon, _WM_SUMMON: self._on_summon, _WM_NOTIFY: self._on_notify,
                _WM_STATE: self._on_state,
                win32con.WM_TIMER: self._on_timer, win32con.WM_DESTROY: self._on_destroy,
                taskbar_created: self._on_taskbar_created,
            }
            win32gui.RegisterClass(window_class)
            self._hwnd = win32gui.CreateWindow(_CLASS, _TITLE, 0, 0, 0, 0, 0, 0, 0, instance, None)
            try:
                self._icon = win32gui.LoadImage(
                    0, str(win_icon_path()), win32con.IMAGE_ICON, 0, 0,
                    win32con.LR_LOADFROMFILE | win32con.LR_DEFAULTSIZE)
            except win32gui.error:
                self._icon = win32gui.LoadIcon(0, win32con.IDI_APPLICATION)
            self._default_icon = self._icon
            self._add_icon()
            import ctypes

            ctypes.windll.user32.SetTimer(self._hwnd, 1, 4000, None)  # keeps the tooltip's microphone line current
        except Exception:
            log.exception("the notification-area icon could not be created")
            self.active = False
            self._ready.set()
            return
        self._ready.set()
        win32gui.PumpMessages()

    def _on_taskbar_created(self, hwnd: int, message: int, wparam: int, lparam: int) -> int:
        self._add_icon()  # Explorer restarted and forgot every icon
        return 0

    def _on_timer(self, hwnd: int, message: int, wparam: int, lparam: int) -> int:
        import win32gui

        tip = self._tooltip()
        if tip != self._tip and self.active:
            self._tip = tip
            try:
                win32gui.Shell_NotifyIcon(win32gui.NIM_MODIFY, self._icon_data(win32gui.NIF_TIP, tip))
            except win32gui.error:
                pass
        return 0

    def _on_state(self, hwnd: int, message: int, wparam: int, lparam: int) -> int:
        import win32gui

        if not self.active:
            return 0
        self._icon = self._load_win_state_icon(self._tray_state)
        self._tip = self._tooltip()
        try:
            win32gui.Shell_NotifyIcon(
                win32gui.NIM_MODIFY,
                self._icon_data(win32gui.NIF_ICON | win32gui.NIF_TIP, self._tip),
            )
        except win32gui.error:
            pass
        return 0

    def _on_notify(self, hwnd: int, message: int, wparam: int, lparam: int) -> int:
        import win32gui

        pending, self._pending = self._pending, None
        if pending and self.active:
            title, text = pending
            try:
                win32gui.Shell_NotifyIcon(win32gui.NIM_MODIFY, (
                    self._hwnd, 0, win32gui.NIF_INFO, _WM_TRAY, self._icon, self._tip, text, 10, title,
                    win32gui.NIIF_INFO))
            except win32gui.error:
                log.debug("notification failed", exc_info=True)
        return 0

    def _on_summon(self, hwnd: int, message: int, wparam: int, lparam: int) -> int:
        self._call(self._on_open)
        return 0

    def _on_icon(self, hwnd: int, message: int, wparam: int, lparam: int) -> int:
        import win32con

        if lparam in (win32con.WM_LBUTTONUP, win32con.WM_LBUTTONDBLCLK):
            self._call(self._on_open)
        elif lparam == win32con.WM_RBUTTONUP:
            self._menu()
        return 0

    def _menu(self) -> None:
        import win32con
        import win32gui

        line, wake_on = self._status()
        menu = win32gui.CreatePopupMenu()
        try:
            if line:
                win32gui.AppendMenu(menu, win32con.MF_STRING | win32con.MF_GRAYED, 0, line)
                win32gui.AppendMenu(menu, win32con.MF_SEPARATOR, 0, "")
            win32gui.AppendMenu(menu, win32con.MF_STRING, _OPEN, f"Open {self.name}")
            win32gui.AppendMenu(menu, win32con.MF_STRING | (win32con.MF_CHECKED if wake_on else 0), _WAKE,
                                f"Listen for “{self.name}”")
            win32gui.AppendMenu(menu, win32con.MF_SEPARATOR, 0, "")
            win32gui.AppendMenu(menu, win32con.MF_STRING, _QUIT, f"Quit {self.name}")
            win32gui.SetMenuDefaultItem(menu, 0 if not line else 2, 1)
            x, y = win32gui.GetCursorPos()
            try:
                win32gui.SetForegroundWindow(self._hwnd)  # otherwise the menu will not close on a click elsewhere
            except win32gui.error:
                pass
            chosen = win32gui.TrackPopupMenu(
                menu, win32con.TPM_RIGHTBUTTON | win32con.TPM_RETURNCMD | win32con.TPM_NONOTIFY, x, y, 0,
                self._hwnd, None)
            win32gui.PostMessage(self._hwnd, win32con.WM_NULL, 0, 0)
        finally:
            win32gui.DestroyMenu(menu)
        if chosen == _OPEN:
            self._call(self._on_open)
        elif chosen == _WAKE:
            self._call(lambda: self._on_toggle_wake(not wake_on))
        elif chosen == _QUIT:
            self._call(self._on_quit)

    def _on_destroy(self, hwnd: int, message: int, wparam: int, lparam: int) -> int:
        import win32gui

        try:
            win32gui.Shell_NotifyIcon(win32gui.NIM_DELETE, (self._hwnd, 0))
        except win32gui.error:
            pass
        for hicon in set(self._win_icons.values()):
            if hicon and hicon != self._default_icon:
                try:
                    win32gui.DestroyIcon(hicon)
                except win32gui.error:
                    pass
        self._win_icons.clear()
        self.active = False
        win32gui.PostQuitMessage(0)
        return 0

    @staticmethod
    def _call(action: Callable[[], None]) -> None:
        try:
            action()
        except Exception:
            log.exception("a notification-area action failed")
