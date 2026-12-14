"""Linux GTK3 + Cairo ARGB + LayerShell orb overlay (R2.1).

Replaces pywebview for the orb on Linux so the floating circle and approval
card do not require WebKit2GTK:
- On X11: undecorated RGBA-visual ``Gtk.Window`` with Cairo ``FORMAT_ARGB32``
  compositing and ``input_shape_combine_region`` toggled via ``DragHandleController``.
- On Wayland with ``GtkLayerShell`` (wlroots/Sway/Hyprland/KDE 6): initializes
  ``LAYER_OVERLAY`` with ``KEYBOARD_MODE_NONE`` and corner anchors.
- On Wayland without ``GtkLayerShell`` (GNOME/Mutter): records ``"tray_fallback"``
  telemetry cleanly instead of pretending always-on-top works.
"""

from __future__ import annotations

import contextlib
import importlib
import logging
import os
from types import SimpleNamespace
from typing import Any, Literal

from PIL import Image

from .layered import DragHandleController, image_to_premultiplied_bgra

log = logging.getLogger(__name__)

OverlayMode = Literal["x11_gtk_argb", "wayland_layershell", "tray_fallback", "unavailable"]


def _detect_linux_session(session_type: str | None = None) -> str:
    if session_type is not None:
        return session_type.strip().lower()
    xdg = os.environ.get("XDG_SESSION_TYPE", "").strip().lower()
    if xdg in {"wayland", "x11"}:
        return xdg
    if os.environ.get("WAYLAND_DISPLAY"):
        return "wayland"
    if os.environ.get("DISPLAY"):
        return "x11"
    return "headless"


def _load_gtk_stack(
    *,
    gtk: Any = None,
    gdk: Any = None,
    glib: Any = None,
    cairo_mod: Any = None,
    layer_shell: Any = None,
) -> tuple[Any, Any, Any, Any, Any] | None:
    if gtk is not None and gdk is not None and cairo_mod is not None:
        return gtk, gdk, glib, cairo_mod, layer_shell
    try:
        gi = importlib.import_module("gi")
        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        gtk_mod = importlib.import_module("gi.repository.Gtk")
        gdk_mod = importlib.import_module("gi.repository.Gdk")
        glib_mod = importlib.import_module("gi.repository.GLib")
        cairo_loaded = importlib.import_module("cairo")
    except Exception:
        return None
    ls_mod = layer_shell
    if ls_mod is None:
        try:
            gi.require_version("GtkLayerShell", "0.1")
            ls_mod = importlib.import_module("gi.repository.GtkLayerShell")
        except Exception:
            ls_mod = None
    return gtk_mod, gdk_mod, glib_mod, cairo_loaded, ls_mod


def probe_overlay_mode(
    *,
    session_type: str | None = None,
    gtk_module: Any = None,
    gdk_module: Any = None,
    cairo_module: Any = None,
    layer_shell_module: Any = None,
) -> tuple[OverlayMode, str]:
    """Return ``(mode, human_detail)`` describing Linux orb overlay capability."""
    sess = _detect_linux_session(session_type)
    if sess == "headless":
        return "unavailable", "no X11/Wayland display detected"
    stack = _load_gtk_stack(
        gtk=gtk_module,
        gdk=gdk_module,
        cairo_mod=cairo_module,
        layer_shell=layer_shell_module,
    )
    if stack is None:
        if sess == "wayland":
            return "tray_fallback", "GTK3 PyGObject unavailable; tray + browser HUD fallback"
        return "unavailable", "python3-gi / GTK3 not installed"
    _gtk, _gdk, _glib, _cairo, ls = stack
    if sess == "wayland":
        supported = bool(ls is not None and getattr(ls, "is_supported", lambda: True)())
        if supported:
            return "wayland_layershell", "Wayland GtkLayerShell overlay (no-focus layer)"
        return "tray_fallback", "Wayland without zwlr_layer_shell_v1 (GNOME/Mutter); tray fallback active"
    return "x11_gtk_argb", "X11 GTK3 ARGB visual + input_shape_combine_region"


def primary_screen(
    *,
    gtk_module: Any = None,
    gdk_module: Any = None,
    cairo_module: Any = None,
) -> SimpleNamespace | None:
    """Return primary monitor bounds ``(x, y, width, height)`` using Gdk without pywebview."""
    stack = _load_gtk_stack(gtk=gtk_module, gdk=gdk_module, cairo_mod=cairo_module)
    if stack is None:
        return None
    gtk, gdk, _glib, _cairo, _ls = stack
    try:
        ok = gtk.init_check([])
        if isinstance(ok, tuple):
            ok = ok[0]
        if ok is False:
            return None
        display = gdk.Display.get_default()
        if display is None:
            return None
        get_primary = getattr(display, "get_primary_monitor", None)
        mon = get_primary() if callable(get_primary) else None
        if mon is None and hasattr(display, "get_monitor"):
            mon = display.get_monitor(0)
        if mon is not None:
            geom = mon.get_geometry()
            return SimpleNamespace(x=int(geom.x), y=int(geom.y), width=int(geom.width), height=int(geom.height))
        screen = gdk.Screen.get_default()
        if screen is not None:
            return SimpleNamespace(x=0, y=0, width=int(screen.get_width()), height=int(screen.get_height()))
    except Exception:
        log.debug("linux_overlay primary_screen probe failed", exc_info=True)
    return None


class GtkOrbOverlay:
    """GTK3 ARGB window hosting the orb and approval card on Linux."""

    def __init__(
        self,
        title: str = "Dracula",
        *,
        gtk: Any = None,
        gdk: Any = None,
        glib: Any = None,
        cairo_mod: Any = None,
        layer_shell: Any = None,
        session_type: str | None = None,
        drag_controller: DragHandleController | None = None,
    ) -> None:
        self.title = title
        self._gtk = gtk
        self._gdk = gdk
        self._glib = glib
        self._cairo = cairo_mod
        self._layer_shell = layer_shell
        self._session_type = session_type
        self._drag_handle = drag_controller or DragHandleController()

        self.window: Any = None
        self.mode: OverlayMode = "unavailable"
        self.mode_detail: str = ""
        self.available: bool = False
        self._surface: Any = None
        self._pixel_buf: bytearray | None = None
        self._width: int = 56
        self._height: int = 56
        self._x: int = 0
        self._y: int = 0
        self._click_through: bool = True
        self._drag_origin: tuple[int, int] | None = None
        self._drag_window: tuple[int, int] | None = None
        self._dragging: bool = False
        self.on_move: Any = None

    @property
    def x(self) -> int:
        if self.window is not None and hasattr(self.window, "get_position"):
            try:
                pos = self.window.get_position()
                return int(pos[0])
            except Exception:
                pass
        return self._x

    @property
    def y(self) -> int:
        if self.window is not None and hasattr(self.window, "get_position"):
            try:
                pos = self.window.get_position()
                return int(pos[1])
            except Exception:
                pass
        return self._y

    @property
    def width(self) -> int:
        return self._width

    @property
    def height(self) -> int:
        return self._height

    def create(self, width: int, height: int, x: int | None = None, y: int | None = None) -> bool:
        """Create the undecorated GTK3 ARGB overlay window. Returns False on failure."""
        mode, detail = probe_overlay_mode(
            session_type=self._session_type,
            gtk_module=self._gtk,
            gdk_module=self._gdk,
            cairo_module=self._cairo,
            layer_shell_module=self._layer_shell,
        )
        self.mode = mode
        self.mode_detail = detail
        if mode == "unavailable":
            return False

        stack = _load_gtk_stack(
            gtk=self._gtk,
            gdk=self._gdk,
            glib=self._glib,
            cairo_mod=self._cairo,
            layer_shell=self._layer_shell,
        )
        if stack is None:
            self.mode = "unavailable"
            return False
        gtk, gdk, _glib, _cairo_mod, ls = stack
        self._gtk, self._gdk, self._glib, self._cairo, self._layer_shell = stack

        try:
            ok = gtk.init_check([])
            if isinstance(ok, tuple):
                ok = ok[0]
            if ok is False:
                self.mode = "unavailable"
                self.mode_detail = "Gtk.init_check failed (no graphical display)"
                return False

            win = gtk.Window(type=gtk.WindowType.TOPLEVEL)
            win.set_title(self.title)
            win.set_decorated(False)
            win.set_app_paintable(True)
            win.set_skip_taskbar_hint(True)
            win.set_skip_pager_hint(True)
            win.set_keep_above(True)
            win.set_accept_focus(False)
            win.set_focus_on_map(False)
            win.set_resizable(False)
            if hasattr(gdk, "WindowTypeHint"):
                with contextlib.suppress(Exception):
                    win.set_type_hint(gdk.WindowTypeHint.UTILITY)

            screen = win.get_screen()
            if screen is not None:
                rgba = screen.get_rgba_visual()
                if rgba is not None:
                    win.set_visual(rgba)

            self._width = max(1, int(width))
            self._height = max(1, int(height))
            win.set_default_size(self._width, self._height)

            if mode == "wayland_layershell" and ls is not None:
                ls.init_for_window(win)
                ls.set_layer(win, ls.Layer.OVERLAY)
                ls.set_keyboard_mode(win, ls.KeyboardMode.NONE)
                ls.set_exclusive_zone(win, -1)
                ls.set_anchor(win, ls.Edge.RIGHT, True)
                ls.set_anchor(win, ls.Edge.BOTTOM, True)
                ls.set_margin(win, ls.Edge.RIGHT, 24)
                ls.set_margin(win, ls.Edge.BOTTOM, 24)
            elif x is not None and y is not None:
                self._x, self._y = int(x), int(y)
                win.move(self._x, self._y)

            mask = (
                gdk.EventMask.BUTTON_PRESS_MASK
                | gdk.EventMask.BUTTON_RELEASE_MASK
                | gdk.EventMask.POINTER_MOTION_MASK
                | gdk.EventMask.ENTER_NOTIFY_MASK
                | gdk.EventMask.LEAVE_NOTIFY_MASK
            )
            win.add_events(mask)
            win.connect("draw", self._on_draw)
            win.connect("realize", lambda *_a: self.set_click_through(self._click_through))
            win.connect("button-press-event", self._on_button_press)
            win.connect("motion-notify-event", self._on_motion)
            win.connect("button-release-event", self._on_button_release)
        except Exception:
            log.exception("failed to initialize GTK3 orb overlay")
            self.window = None
            self.available = False
            return False

        self.window = win
        self.available = True
        self.set_click_through(True)
        return True

    def _on_draw(self, _widget: Any, cr: Any) -> bool:
        cairo_mod = self._cairo
        if cairo_mod is None:
            return False
        cr.set_operator(cairo_mod.OPERATOR_SOURCE)
        cr.set_source_rgba(0.0, 0.0, 0.0, 0.0)
        cr.paint()
        if self._surface is not None:
            cr.set_operator(cairo_mod.OPERATOR_OVER)
            cr.set_source_surface(self._surface, 0, 0)
            cr.paint()
        return False

    def _on_button_press(self, _widget: Any, event: Any) -> bool:
        if getattr(event, "button", 0) != 1:
            return False
        self._dragging = True
        self._drag_origin = (int(getattr(event, "x_root", 0)), int(getattr(event, "y_root", 0)))
        self._drag_window = (self.x, self.y)
        return True

    def _on_motion(self, _widget: Any, event: Any) -> bool:
        if not self._dragging or self._drag_origin is None or self._drag_window is None:
            return False
        dx = int(getattr(event, "x_root", 0)) - self._drag_origin[0]
        dy = int(getattr(event, "y_root", 0)) - self._drag_origin[1]
        self.move(self._drag_window[0] + dx, self._drag_window[1] + dy)
        return True

    def _on_button_release(self, _widget: Any, _event: Any) -> bool:
        if not self._dragging:
            return False
        self._dragging = False
        self._drag_origin = None
        self._drag_window = None
        if callable(self.on_move):
            with contextlib.suppress(Exception):
                self.on_move(self.x, self.y)
        return True

    def set_image(self, image: Image.Image) -> bool:
        """Upload a Pillow RGBA frame into an ARGB32 Cairo surface and queue redraw."""
        if not self.available or self.window is None or self._cairo is None:
            return False
        rgba = image if image.mode == "RGBA" else image.convert("RGBA")
        buf = bytearray(image_to_premultiplied_bgra(rgba))
        w, h = rgba.width, rgba.height
        self._pixel_buf = buf
        self._surface = self._cairo.ImageSurface.create_for_data(buf, self._cairo.FORMAT_ARGB32, w, h, w * 4)
        if (w, h) != (self._width, self._height):
            self.resize(w, h)
        self.window.queue_draw()
        return True

    def set_click_through(self, enabled: bool) -> bool:
        """Apply GTK input shape: empty region for click-through, full rect when interactive."""
        self._click_through = bool(enabled)
        if not self.available or self.window is None or self._cairo is None:
            return False
        try:
            if enabled:
                region = self._cairo.Region()
            else:
                rect = self._cairo.RectangleInt(0, 0, max(1, self._width), max(1, self._height))
                region = self._cairo.Region(rect)
            self.window.input_shape_combine_region(region)
            return True
        except Exception:
            log.debug("GTK input_shape_combine_region failed", exc_info=True)
            return False

    def move(self, x: int, y: int) -> None:
        self._x = int(x)
        self._y = int(y)
        if self.window is not None and self.mode != "wayland_layershell":
            self.window.move(self._x, self._y)

    def resize(self, width: int, height: int) -> None:
        self._width = max(1, int(width))
        self._height = max(1, int(height))
        if self.window is not None:
            self.window.resize(self._width, self._height)
            self.set_click_through(self._click_through)

    def show(self) -> None:
        if self.window is not None:
            self.window.show_all()

    def hide(self) -> None:
        if self.window is not None:
            self.window.hide()

    def destroy(self) -> None:
        if self.window is not None:
            with contextlib.suppress(Exception):
                self.window.destroy()
        self.window = None
        self.available = False
        self._surface = None
        self._pixel_buf = None

    def pump_events(self, *, max_iterations: int = 32) -> None:
        """Drain pending GTK UI events without blocking."""
        if not self.available or self._gtk is None:
            return
        for _ in range(max_iterations):
            if not self._gtk.events_pending():
                break
            self._gtk.main_iteration_do(False)
