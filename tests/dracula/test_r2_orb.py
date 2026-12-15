"""R2 Orb visual fidelity, Linux GTK3/LayerShell overlay & brand consistency tests."""

from __future__ import annotations

import builtins
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from dracula import doctor, host
from dracula.config import ROOT
from dracula.core.orb import card as card_mod
from dracula.core.orb import linux_overlay, render, window
from dracula.core.orb.child import run_orb_child
from dracula.supervisor import EXIT_UNAVAILABLE


class _FakeWindow:
    def __init__(self, *, type=None) -> None:
        self.type = type
        self.decorated = True
        self.app_paintable = False
        self.skip_taskbar = False
        self.skip_pager = False
        self.keep_above = False
        self.accept_focus = True
        self.focus_on_map = True
        self.resizable = True
        self.visual = None
        self.size = (0, 0)
        self.pos = (0, 0)
        self.events = 0
        self.signals: dict[str, object] = {}
        self.input_regions: list[object] = []
        self.draw_queued = 0
        self.shown = False
        self.destroyed = False

    def set_title(self, _title: str) -> None:
        pass

    def set_decorated(self, val: bool) -> None:
        self.decorated = val

    def set_app_paintable(self, val: bool) -> None:
        self.app_paintable = val

    def set_skip_taskbar_hint(self, val: bool) -> None:
        self.skip_taskbar = val

    def set_skip_pager_hint(self, val: bool) -> None:
        self.skip_pager = val

    def set_keep_above(self, val: bool) -> None:
        self.keep_above = val

    def set_accept_focus(self, val: bool) -> None:
        self.accept_focus = val

    def set_focus_on_map(self, val: bool) -> None:
        self.focus_on_map = val

    def set_resizable(self, val: bool) -> None:
        self.resizable = val

    def set_type_hint(self, _hint: object) -> None:
        pass

    def get_screen(self) -> object:
        return SimpleNamespace(get_rgba_visual=lambda: "rgba-visual")

    def set_visual(self, visual: object) -> None:
        self.visual = visual

    def set_default_size(self, w: int, h: int) -> None:
        self.size = (w, h)

    def resize(self, w: int, h: int) -> None:
        self.size = (w, h)

    def move(self, x: int, y: int) -> None:
        self.pos = (x, y)

    def get_position(self) -> tuple[int, int]:
        return self.pos

    def add_events(self, mask: int) -> None:
        self.events |= mask

    def connect(self, name: str, cb: object) -> None:
        self.signals[name] = cb

    def input_shape_combine_region(self, region: object) -> None:
        self.input_regions.append(region)

    def queue_draw(self) -> None:
        self.draw_queued += 1

    def show_all(self) -> None:
        self.shown = True

    def hide(self) -> None:
        self.shown = False

    def destroy(self) -> None:
        self.destroyed = True


class _FakeCairo:
    FORMAT_ARGB32 = 0
    OPERATOR_SOURCE = 1
    OPERATOR_OVER = 2

    class Region:
        def __init__(self, rect=None) -> None:
            self.rect = rect

    class RectangleInt:
        def __init__(self, x: int, y: int, w: int, h: int) -> None:
            self.x, self.y, self.width, self.height = x, y, w, h

    class ImageSurface:
        @staticmethod
        def create_for_data(buf: bytearray, fmt: int, w: int, h: int, stride: int) -> SimpleNamespace:
            return SimpleNamespace(buf=bytes(buf), fmt=fmt, w=w, h=h, stride=stride)


def _fake_gtk_gdk(*, init_ok: bool = True):
    gtk = SimpleNamespace(
        WindowType=SimpleNamespace(TOPLEVEL=0),
        Window=_FakeWindow,
        init_check=lambda _argv=None: (init_ok, []),
        events_pending=lambda: False,
        main_iteration_do=lambda _block=False: False,
    )
    gdk = SimpleNamespace(
        WindowTypeHint=SimpleNamespace(UTILITY=4),
        EventMask=SimpleNamespace(
            BUTTON_PRESS_MASK=1,
            BUTTON_RELEASE_MASK=2,
            POINTER_MOTION_MASK=4,
            ENTER_NOTIFY_MASK=8,
            LEAVE_NOTIFY_MASK=16,
        ),
        Display=SimpleNamespace(
            get_default=lambda: SimpleNamespace(
                get_primary_monitor=lambda: SimpleNamespace(
                    get_geometry=lambda: SimpleNamespace(x=0, y=0, width=1920, height=1080)
                )
            )
        ),
    )
    return gtk, gdk, _FakeCairo()


def test_r21_gtk_x11_overlay_visual_input_shape_and_draw() -> None:
    gtk, gdk, cairo_mod = _fake_gtk_gdk()
    ov = linux_overlay.GtkOrbOverlay(
        "Dracula",
        gtk=gtk,
        gdk=gdk,
        cairo_mod=cairo_mod,
        session_type="x11",
    )
    assert ov.create(84, 84, 1800, 960) is True
    assert ov.mode == "x11_gtk_argb"
    assert ov.window.visual == "rgba-visual"
    assert ov.window.decorated is False
    assert ov.window.keep_above is True
    assert ov.window.accept_focus is False

    # Initial input shape is click-through (empty cairo.Region)
    assert len(ov.window.input_regions) == 1
    assert ov.window.input_regions[-1].rect is None

    # Card interaction switches to full rectangle input shape
    assert ov.set_click_through(False) is True
    rect = ov.window.input_regions[-1].rect
    assert rect is not None and (rect.width, rect.height) == (84, 84)

    # Rendering an orb frame populates an ARGB32 surface and queues draw
    frame = render.render("listening", 0.1, level=0.4)
    assert ov.set_image(frame) is True
    assert ov._surface.w == frame.width and ov._surface.h == frame.height
    assert ov.window.draw_queued >= 1

    # Simulated draw callback clears with OPERATOR_SOURCE and composites surface with OPERATOR_OVER
    ops: list[tuple[str, tuple[float, ...]]] = []

    class _FakeContext:
        def set_operator(self, op: int) -> None:
            ops.append(("op", (float(op),)))

        def set_source_rgba(self, r: float, g: float, b: float, a: float) -> None:
            ops.append(("rgba", (r, g, b, a)))

        def set_source_surface(self, _surf: object, x: float, y: float) -> None:
            ops.append(("surface", (float(x), float(y))))

        def paint(self) -> None:
            ops.append(("paint", ()))

    ov._on_draw(ov.window, _FakeContext())
    assert ("op", (float(cairo_mod.OPERATOR_SOURCE),)) in ops
    assert ("op", (float(cairo_mod.OPERATOR_OVER),)) in ops


def test_r21_wayland_layershell_and_gnome_tray_fallback() -> None:
    gtk, gdk, cairo_mod = _fake_gtk_gdk()
    ls_calls: list[tuple[str, object]] = []
    layer_shell = SimpleNamespace(
        Layer=SimpleNamespace(OVERLAY=3),
        KeyboardMode=SimpleNamespace(NONE=0),
        Edge=SimpleNamespace(RIGHT=1, BOTTOM=2),
        is_supported=lambda: True,
        init_for_window=lambda w: ls_calls.append(("init", w)),
        set_layer=lambda _w, layer: ls_calls.append(("layer", layer)),
        set_keyboard_mode=lambda _w, km: ls_calls.append(("kb", km)),
        set_exclusive_zone=lambda _w, z: ls_calls.append(("zone", z)),
        set_anchor=lambda _w, edge, val: ls_calls.append(("anchor", (edge, val))),
        set_margin=lambda _w, edge, px: ls_calls.append(("margin", (edge, px))),
    )
    ov_ls = linux_overlay.GtkOrbOverlay(
        "Dracula",
        gtk=gtk,
        gdk=gdk,
        cairo_mod=cairo_mod,
        layer_shell=layer_shell,
        session_type="wayland",
    )
    assert ov_ls.create(84, 84, 100, 100) is True
    assert ov_ls.mode == "wayland_layershell"
    assert ("layer", 3) in ls_calls and ("kb", 0) in ls_calls

    # GNOME/Mutter: LayerShell not supported -> explicit tray_fallback telemetry
    gnome_ls = SimpleNamespace(is_supported=lambda: False)
    mode, detail = linux_overlay.probe_overlay_mode(
        session_type="wayland",
        gtk_module=gtk,
        gdk_module=gdk,
        cairo_module=cairo_mod,
        layer_shell_module=gnome_ls,
    )
    assert mode == "tray_fallback"
    assert "tray fallback" in detail.lower()


def test_r21_orb_window_uses_gtk_on_linux_without_pywebview(monkeypatch: pytest.MonkeyPatch) -> None:
    gtk, gdk, cairo_mod = _fake_gtk_gdk()

    monkeypatch.setattr(window.sys, "platform", "linux")
    monkeypatch.setattr(linux_overlay, "_load_gtk_stack", lambda **_k: (gtk, gdk, None, cairo_mod, None))
    monkeypatch.setattr(linux_overlay, "_detect_linux_session", lambda _s=None: "x11")

    orig_import = builtins.__import__

    def _forbid_webview(name: str, *args, **kwargs):
        if name == "webview" or name.startswith("webview."):
            raise AssertionError("pywebview must not be imported for Linux orb overlay")
        return orig_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _forbid_webview)

    orb = window.OrbWindow("Dracula")
    screen = linux_overlay.primary_screen()
    assert screen is not None and screen.width == 1920
    assert orb.create(screen) is True
    assert orb.available is True
    assert orb._overlay_mode == "x11_gtk_argb"
    assert orb.apply_key() is True

    orb.render("idle", t=0.1)
    assert orb._linux_overlay.window.shown is True
    assert orb._linux_overlay._click_through is True

    card = card_mod.ApprovalCard(
        approval_id="c1",
        tool="file_delete",
        summary="Delete temp.txt",
        args={"path": "temp.txt"},
        tier=2,
    )
    orb.render_card(card)
    assert orb._linux_overlay._click_through is False
    assert orb._linux_overlay._width == card_mod.CARD_WIDTH_PX
    orb.destroy()


def test_r21_headless_linux_orb_child_exits_unavailable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(window.sys, "platform", "linux")
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setattr(linux_overlay, "_detect_linux_session", lambda _s=None: "headless")
    assert run_orb_child(data_dir=tmp_path, emit_heartbeats=False) == EXIT_UNAVAILABLE


def test_r21_doctor_reports_linux_overlay_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(host, "IS_LINUX", True)
    monkeypatch.setattr(host, "IS_WINDOWS", False)
    monkeypatch.setattr(host, "IS_MAC", False)
    monkeypatch.setattr(host, "linux", SimpleNamespace(session_type=lambda: "wayland"), raising=False)
    monkeypatch.setattr(linux_overlay, "probe_overlay_mode", lambda **_k: ("tray_fallback", "GNOME fallback"))

    st, detail = doctor._platform()
    assert st == doctor.WARN
    assert "orb_overlay=tray_fallback" in detail

    monkeypatch.setattr(host, "linux", SimpleNamespace(session_type=lambda: "x11"), raising=False)
    monkeypatch.setattr(linux_overlay, "probe_overlay_mode", lambda **_k: ("x11_gtk_argb", "X11 ARGB"))
    st_x11, detail_x11 = doctor._platform()
    assert st_x11 == doctor.OK
    assert "orb_overlay=x11_gtk_argb" in detail_x11


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Real GTK3/Xvfb probe runs on Linux only")
def test_r21_real_gtk3_overlay_when_display_available() -> None:
    mode, _detail = linux_overlay.probe_overlay_mode()
    if mode == "unavailable":
        pytest.skip("No X11/Wayland display or GTK3 bindings in this Linux shell")
    ov = linux_overlay.GtkOrbOverlay("Dracula-Real")
    assert ov.create(68, 68, 20, 20) is True
    assert ov.set_image(render.render("idle", 0.0)) is True
    assert ov.set_click_through(True) is True
    assert ov.set_click_through(False) is True
    ov.show()
    ov.pump_events()
    ov.hide()
    ov.destroy()


# -- R2.2: Design fidelity golden tests & live supervised voice level plumbing --------------------


def _premultiplied_rgba_error(a_im: Image.Image, b_im: Image.Image) -> float:
    pa = list(a_im.get_flattened_data())
    pb = list(b_im.get_flattened_data())
    total = 0.0
    for (r1, g1, b1, a1), (r2, g2, b2, a2) in zip(pa, pb):
        p1 = (r1 * a1 / 255.0, g1 * a1 / 255.0, b1 * a1 / 255.0, float(a1))
        p2 = (r2 * a2 / 255.0, g2 * a2 / 255.0, b2 * a2 / 255.0, float(a2))
        total += sum(abs(x - y) for x, y in zip(p1, p2))
    return total / (len(pa) * 4.0 * 255.0)


@pytest.mark.parametrize(
    ("state", "kwargs"),
    [
        ("idle", {}),
        ("listening", {"level": 0.5, "t": 1.0}),
        ("thinking", {"t": 0.9}),
        ("acting", {"step": (2, 5), "t": 0.3}),
        ("speaking", {"level": 0.7, "t": 0.7}),
        ("awaiting_approval", {}),
        ("handoff", {}),
        ("success", {"p": 0.3}),
        ("error", {}),
    ],
)
def test_r22_golden_match_against_design_sprites(state: str, kwargs: dict[str, object]) -> None:
    """Every orb state renders within <= 2% normalized premultiplied RGBA error vs design/orb/png."""
    ref = Image.open(ROOT / "design" / "orb" / "png" / f"{state}@112.png").convert("RGBA")
    actual = render.render(state, dpi=1.0, with_glow=True, **kwargs)  # type: ignore[arg-type]
    assert actual.size == ref.size == (112, 112)
    err = _premultiplied_rgba_error(ref, actual)
    assert err <= 0.02, f"{state} diverged from design sprite: {err:.4f} > 0.02"


def test_r22_golden_appear_and_error_shake_sequences() -> None:
    """Frame sequences `appear_0..7` and `error_0..7` match design/orb/frames within <= 2%."""
    scales = (0.30, 0.55, 0.80, 1.0, 1.06, 1.04, 1.01, 1.0)
    for idx, sc in enumerate(scales):
        ref = Image.open(ROOT / "design" / "orb" / "frames" / f"appear_{idx}.png").resize((112, 112), Image.Resampling.LANCZOS)
        cur = render.render("idle", t=0.0, dpi=1.0, appear=sc, with_glow=True)
        fade = min(1.0, idx / 3.0)
        cur.putalpha(cur.getchannel("A").point(lambda v, q=fade: round(v * q)))
        err = _premultiplied_rgba_error(ref, cur)
        assert err <= 0.02, f"appear_{idx} diverged: {err:.4f}"

    shakes = (0, -16, 16, -12, 12, -6, 6, 0)
    for idx, sx in enumerate(shakes):
        ref = Image.open(ROOT / "design" / "orb" / "frames" / f"error_{idx}.png").resize((112, 112), Image.Resampling.LANCZOS)
        cur = render.render("error", t=0.0, dpi=1.0, shake=float(sx), with_glow=True)
        err = _premultiplied_rgba_error(ref, cur)
        assert err <= 0.02, f"error_{idx} diverged: {err:.4f}"


def test_r22_listening_level_reactive_and_voice_child_ws_forwards_to_orb(tmp_path: Path) -> None:
    """In supervised mode `/ws/voice` forwards real RMS voice.level to `/ws` orb listeners."""
    from fastapi.testclient import TestClient

    from dracula.core.orb.controller import OrbController
    from dracula.gateway import Hub, create_app
    from dracula.providers import Router
    from dracula.store import Store

    quiet = render.render("listening", t=0.2, level=0.05)
    loud = render.render("listening", t=0.2, level=0.95)
    assert quiet.tobytes() != loud.tobytes()

    store = Store(tmp_path / "r22.db")
    hub = Hub("r22-token-12345678", router=Router(store.get_settings), store=store)
    observed: list[dict] = []
    ctrl = OrbController()

    def _on_msg(payload: dict) -> None:
        observed.append(payload)
        ctrl.on_event(payload)

    hub.on_message = _on_msg
    app = create_app(hub, port=47832)
    try:
        with TestClient(app) as client, client.websocket_connect(
            "/ws/voice", headers={"Host": "127.0.0.1:47832"}
        ) as ws_voice:
            ws_voice.send_json({"type": "hello", "token": "r22-token-12345678"})
            init = ws_voice.receive_json()
            assert init["type"] == "settings"
            ws_voice.send_json({"type": "voice.session", "state": "listening", "text": ""})
            ws_voice.send_json({"type": "voice.level", "level": 0.67})
            # Drain until in-process observer sees voice.level (delivered asynchronously on ASGI loop)
            with client.websocket_connect("/ws", headers={"Host": "127.0.0.1:47832"}) as ws_ui:
                ws_ui.send_json({"type": "hello", "token": "r22-token-12345678"})
                _ready = ws_ui.receive_json()
                ws_voice.send_json({"type": "voice.level", "level": 0.72})
                evt = {}
                for _ in range(6):
                    evt = ws_ui.receive_json()
                    if evt.get("type") == "voice.level":
                        break
                assert evt.get("type") == "voice.level" and evt["level"] == pytest.approx(0.72)
                assert ctrl.state == "listening"
                assert ctrl.level == pytest.approx(0.72)
    finally:
        store.close()


# -- R2.3: Visual orb selftest runner & Win32 UpdateLayeredWindow probe --------------------------


def test_r23_orb_selftest_renders_all_states_and_exercises_win32_layered(tmp_path: Path) -> None:
    """`run_orb_selftest` writes 9 orb PNGs + card + report.json and tests real layered apply on Win32."""
    from dracula.core.orb import selftest

    rep = selftest.run_orb_selftest(output_dir=tmp_path, live_window=(sys.platform == "win32"), hold_s=0.0)
    assert rep["ok"] is True
    assert (tmp_path / "report.json").is_file()
    assert (tmp_path / "approval_card.png").is_file()
    for st in ("idle", "listening", "thinking", "acting", "speaking", "awaiting_approval", "handoff", "success", "error"):
        assert (tmp_path / f"orb_{st}.png").is_file()
    if sys.platform == "win32":
        assert rep["window"]["supported"] is True
        assert rep["window"]["mode"] == "win32_layered"
        assert all(rep["window"]["states_applied"].values())


# -- R2.4: Brand icon & packaging asset parity ---------------------------------------------------


def test_r24_tray_shell_and_packaging_icons_match_design_assets() -> None:
    """Tray/HUD icons load Dracula design assets and packaging icons/scripts stay in sync."""
    from dracula import tray

    win_ico = tray.win_icon_path()
    assert win_ico == ROOT / "design" / "app_icon" / "dracula.ico"
    assert win_ico.read_bytes() == (ROOT / "packaging" / "icons" / "dracula.ico").read_bytes()

    for design_file in (ROOT / "design" / "app_icon").iterdir():
        if design_file.is_file():
            pkg_file = ROOT / "packaging" / "icons" / design_file.name
            assert pkg_file.is_file(), f"missing packaging icon {pkg_file.name}"
            assert pkg_file.read_bytes() == design_file.read_bytes()

    desktop = (ROOT / "packaging" / "dracula.desktop").read_text(encoding="utf-8")
    metainfo = (ROOT / "packaging" / "io.dracula.assistant.metainfo.xml").read_text(encoding="utf-8")
    build_sh = (ROOT / "packaging" / "build_linux.sh").read_text(encoding="utf-8")
    assert "Icon=dracula" in desktop
    assert "<icon type=\"stock\">dracula</icon>" in metainfo
    assert "dracula_icon_256.png" in build_sh
    assert "dracula_256.png" not in build_sh


@pytest.mark.skipif(sys.platform != "win32", reason="Win32 layered overlay test")
def test_win32_orb_window_uses_layered_alpha_overlay_without_green_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """Win32 OrbWindow creates a native WS_EX_LAYERED HWND with transparent corners and clickable cards."""
    from dracula.core.orb import win32_overlay

    screen = SimpleNamespace(x=0, y=0, width=1920, height=1040)
    monkeypatch.setattr(window, "primary_screen", lambda: screen)
    orb = window.OrbWindow("DraculaWin32Test")
    actions: list[tuple[str, str]] = []
    orb.on_card_action = lambda act, c: actions.append((act, c.approval_id))

    assert orb.create(screen)
    try:
        assert orb._overlay_mode == "win32_layered"
        assert orb._win32_overlay is not None
        assert orb._win32_overlay.hwnd != 0

        orb.render("idle", t=0.2)
        img = orb._win32_overlay._image
        assert img is not None
        assert img.mode == "RGBA"
        assert img.getpixel((0, 0))[3] == 0
        assert (0, 255, 0) not in set(img.convert("RGB").get_flattened_data())
        assert orb._win32_overlay._click_through is True

        card = card_mod.ApprovalCard(
            approval_id="appr-win32",
            tool="file_delete",
            summary="Delete temporary build artifact",
            args={"path": "C:/tmp/test.txt"},
            tier=3,
        )
        orb.render_card(card)
        assert orb._win32_overlay._click_through is False
        boxes = win32_overlay.card_button_boxes(card, dpi=orb.dpi)
        approve_box = next(b for b in boxes if b.action == "approve")
        cx = (approve_box.left + approve_box.right) // 2
        cy = (approve_box.top + approve_box.bottom) // 2
        lparam = (cy << 16) | (cx & 0xFFFF)
        orb._win32_overlay._wndproc(orb._win32_overlay.hwnd, win32_overlay.WM_LBUTTONDOWN, 0, lparam)
        orb._win32_overlay._wndproc(orb._win32_overlay.hwnd, win32_overlay.WM_LBUTTONUP, 0, lparam)
        assert actions == [("approve", "appr-win32")]

        orb.render("hidden")
        assert orb._win32_overlay._click_through is True
    finally:
        orb.destroy()


def test_orb_controller_ui_focus_wakes_orb_and_ignores_window_actions() -> None:
    """Only non-window ui.focus reasons wake a hidden orb."""
    from dracula.core.orb.controller import OrbController

    ctrl = OrbController()
    assert ctrl.on_event({"type": "ui.focus", "reason": "window.minimize"}) == "hidden"
    assert ctrl.on_event({"type": "ui.focus", "reason": "hotkey"}) == "idle"


def test_orb_child_startup_grace_suppresses_early_offline_error(tmp_path: Path) -> None:
    """During initial boot grace window, orb child stays hidden instead of flashing red Core offline."""
    import asyncio
    import threading

    from dracula.core.orb.child import _ws_pump

    orb_host = window.OrbHost(window.OrbWindow("Dracula"))
    stop = threading.Event()

    async def _probe() -> None:
        task = asyncio.create_task(
            _ws_pump(orb_host, tmp_path, stop, emit_heartbeats=False, startup_grace_s=5.0)
        )
        await asyncio.sleep(0.2)
        stop.set()
        await asyncio.wait_for(task, timeout=3.0)

    asyncio.run(_probe())
    assert orb_host.controller.state == "hidden"


def test_supervisor_shutdown_flag_and_shell_managed_env(tmp_path: Path) -> None:
    """`shutdown.flag` stops Supervisor cleanly, and default shell specs set DRACULA_SHELL_MANAGED."""
    from dracula.supervisor import Supervisor, build_default_specs

    specs = {s.name: s for s in build_default_specs(data_dir=tmp_path, with_shell=True)}
    assert specs["core"].env and specs["core"].env.get("DRACULA_SHELL_MANAGED") == "1"

    sup = Supervisor([], data_dir=tmp_path)
    flag = tmp_path / "shutdown.flag"
    flag.write_text("1", encoding="utf-8")
    sup.step()
    assert sup._stop.is_set()
    assert not flag.exists()


def test_gateway_supervised_window_control_and_shutdown(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Supervised gateway exposes has_window, broadcasts window control & summon, and writes shutdown.flag."""
    import time

    from fastapi.testclient import TestClient

    from dracula.gateway import Hub, create_app
    from dracula.store import Store

    monkeypatch.setenv("DRACULA_SHELL_MANAGED", "1")
    store = Store(tmp_path / "dracula.db")
    tok = "t" * 32
    hub = Hub(tok, store=store, window_control=None)
    shutdown_called: list[bool] = []
    hub.on_shutdown = lambda: shutdown_called.append(True)

    try:
        with TestClient(create_app(hub, port=47821), base_url="http://127.0.0.1:47821") as client:
            with client.websocket_connect(
                "/ws",
                headers={"origin": "http://127.0.0.1:47821", "host": "127.0.0.1:47821"},
            ) as ws:
                ws.send_json({"type": "hello", "token": tok})
                ready = ws.receive_json()
                assert ready["type"] == "ready"
                assert ready["has_window"] is True

                ws.send_json({"type": "window.control", "action": "minimize"})
                focus_msg = ws.receive_json()
                assert focus_msg["type"] == "ui.focus"
                assert focus_msg["reason"] == "window.minimize"

                r_sum = client.post(
                    "/api/control/summon",
                    headers={"Authorization": f"Bearer {tok}", "Host": "127.0.0.1:47821"},
                )
                assert r_sum.status_code == 200
                sum_msg = ws.receive_json()
                assert sum_msg["type"] == "ui.focus"
                assert sum_msg["reason"] == "summon"

            r_shut = client.post(
                "/api/control/shutdown",
                headers={"Authorization": f"Bearer {tok}", "Host": "127.0.0.1:47821"},
            )
            assert r_shut.status_code == 200
            for _ in range(20):
                if (tmp_path / "shutdown.flag").is_file() and shutdown_called:
                    break
                time.sleep(0.02)
            assert (tmp_path / "shutdown.flag").is_file()
            assert shutdown_called == [True]
    finally:
        store.close()


def test_gateway_external_voice_worker_status_and_ptt_forwarding(tmp_path: Path) -> None:
    """External `/ws/voice` workers populate `integrations()['wake']` and receive forwarded PTT triggers."""
    import time

    from fastapi.testclient import TestClient

    from dracula.gateway import Hub, create_app
    from dracula.store import Store

    store = Store(tmp_path / "dracula.db")
    tok = "v" * 32
    hub = Hub(tok, store=store)
    try:
        with TestClient(create_app(hub, port=47833), base_url="http://127.0.0.1:47833") as client:
            with client.websocket_connect(
                "/ws/voice",
                headers={"origin": "http://127.0.0.1:47833", "host": "127.0.0.1:47833"},
            ) as ws_voice:
                ws_voice.send_json({"type": "hello", "token": tok})
                init = ws_voice.receive_json()
                assert init["type"] == "settings"

                ws_voice.send_json(
                    {
                        "type": "wake.status",
                        "status": {"state": "listening", "device": "TestMic", "speech": "ready", "silent": False},
                    }
                )
                # Trigger PTT start & stop over HTTP and confirm forwarding reaches `/ws/voice`.
                r_start = client.post(
                    "/api/control/ptt-start",
                    headers={"Authorization": f"Bearer {tok}", "Host": "127.0.0.1:47833"},
                )
                assert r_start.status_code == 200
                assert r_start.json()["active"] is True
                cmd1 = ws_voice.receive_json()
                assert cmd1["type"] == "ptt.start"

                r_stop = client.post(
                    "/api/control/ptt-stop",
                    headers={"Authorization": f"Bearer {tok}", "Host": "127.0.0.1:47833"},
                )
                assert r_stop.status_code == 200
                cmd2 = ws_voice.receive_json()
                assert cmd2["type"] == "ptt.stop"

                assert hub._external_wake_status is not None
                assert hub._external_wake_status["state"] == "listening"

                submitted: list[str] = []

                async def _fake_submit(text: str) -> None:
                    submitted.append(text)

                hub.orchestrator.submit = _fake_submit  # type: ignore[method-assign]
                ws_voice.send_json({"type": "user.message", "text": "open chrome"})
                ws_voice.send_json({"type": "voice.session", "state": "ended", "text": ""})
                for _ in range(25):
                    if submitted:
                        break
                    time.sleep(0.02)
                assert submitted == ["open chrome"]
                assert hub._speak_reply is True
    finally:
        store.close()


def test_wake_default_enabled_soft_vad_and_dracula_typo_match() -> None:
    """Hands-free wake defaults active, tolerates soft laptop mics, and matches 1-edit `dracula` typos."""
    from dracula.config import DEFAULT_SETTINGS
    from dracula.core.names import WakeNames
    from dracula.wake import WakeListener, find_wake

    assert DEFAULT_SETTINGS["voice"]["wake_word"] is True
    listener = WakeListener(lambda *_: None)
    assert listener.vad.energy_threshold <= 50.0
    woke, cmd = find_wake("dracla open chrome", (), WakeNames.from_setting("DRACULA"))
    assert woke is True and cmd == "open chrome"


def test_live3d_dynamic_frames_and_circumstance_reactivity() -> None:
    """`live3d.render_3d` renders distinct animated 3D frames and reacts to level/step without edge clipping."""
    from dracula.core.orb import live3d

    for st in ("idle", "listening", "thinking", "acting", "speaking"):
        f0 = live3d.render_3d(st, 0.0, dpi=1.0, level=0.4, step=(1, 4))  # type: ignore[arg-type]
        f1 = live3d.render_3d(st, 0.25, dpi=1.0, level=0.4, step=(1, 4))  # type: ignore[arg-type]
        assert f0.size == (112, 112)
        assert f0.tobytes() != f1.tobytes(), f"{st} did not animate over time"
        w, h = f1.size
        edge_a = max(
            [f1.getpixel((x, 0))[3] for x in range(w)]
            + [f1.getpixel((x, h - 1))[3] for x in range(w)]
            + [f1.getpixel((0, y))[3] for y in range(h)]
            + [f1.getpixel((w - 1, y))[3] for y in range(h)]
        )
        assert edge_a == 0, f"{st} clipped outer edge"

    assert live3d.render_3d("listening", 0.2, level=0.05).tobytes() != live3d.render_3d("listening", 0.2, level=0.95).tobytes()
    assert live3d.render_3d("speaking", 0.2, level=0.05).tobytes() != live3d.render_3d("speaking", 0.2, level=0.95).tobytes()
    assert live3d.render_3d("acting", 0.2, step=(1, 4)).tobytes() != live3d.render_3d("acting", 0.2, step=(4, 4)).tobytes()


def test_orb_host_continuous_spring_animation_and_reduced_motion() -> None:
    """`OrbHost.tick` steps critically-damped springs at 60 fps and freezes cleanly under reduced motion."""

    class _Clock:
        def __init__(self, t: float = 100.0) -> None:
            self.t = t

        def __call__(self) -> float:
            return self.t

    class _RecorderWindow:
        def __init__(self) -> None:
            self.motion_states: list[dict[str, object]] = []
            self.frames: list[tuple[str, float, float]] = []

        def set_motion_state(self, **kwargs: object) -> None:
            self.motion_states.append(dict(kwargs))

        def render(self, state: str, *, level: float = 0.0, step=None, reduced_motion: bool = False, t: float = 0.0) -> None:
            self.frames.append((state, level, t))

        def render_card(self, _approval: object) -> None:
            pass

    clock = _Clock()
    win = _RecorderWindow()
    host = window.OrbHost(win, reduced_motion=False)
    host._clock = clock
    host.appear()
    host.tick()
    host.on_event({"type": "voice.session", "state": "listening"})
    host.on_event({"type": "voice.level", "level": 0.85})
    for _ in range(5):
        clock.t += 1.0 / 60.0
        host.tick()

    assert len(win.frames) == 6
    assert win.motion_states[-1]["spin_phase"] > win.motion_states[1]["spin_phase"]  # type: ignore[operator]
    assert 0.0 < float(win.motion_states[-1]["smooth_level"]) < 0.85  # type: ignore[arg-type]

    # Reduced motion renders state changes without redrawing idle frames across time.
    win_rm = _RecorderWindow()
    host_rm = window.OrbHost(win_rm, reduced_motion=True)
    host_rm._clock = clock
    host_rm.appear()
    host_rm.tick()
    count_before = len(win_rm.frames)
    for _ in range(5):
        clock.t += 1.0 / 60.0
        host_rm.tick()
    assert len(win_rm.frames) == count_before


def test_voice_prepare_audio_and_auto_stt_routing(monkeypatch: pytest.MonkeyPatch) -> None:
    """Click pops do not crush quiet speech, VAD allows short fricatives, and 'auto' resolves ready keys."""
    import numpy as np

    from dracula import secrets, speech
    from dracula.config import DEFAULT_SETTINGS
    from dracula.core.vad import VoiceActivityDetector
    from dracula.wake import _prepare_audio

    assert DEFAULT_SETTINGS["voice"]["stt_engine"] == "auto"
    assert DEFAULT_SETTINGS["voice"]["listen_pause_s"] == 1.0

    # 1 second of quiet speech + DC offset + single huge 25000 sample click spike.
    t = np.linspace(0, 1.0, 16000, endpoint=False)
    pcm = (np.sin(2 * np.pi * 220 * t) * 400.0 + 300.0).astype(np.int16)
    pcm[100] = 25000
    prepped = _prepare_audio(pcm)
    assert abs(float(np.median(np.abs(prepped)))) > 0.20, "click spike crushed quiet speech"

    vad = VoiceActivityDetector(energy_threshold=35.0)
    assert vad.min_speech_ms == 120.0
    fricative = (np.sin(2 * np.pi * 4500 * np.linspace(0, 0.16, 2560)) * 250.0).astype(np.int16)
    assert vad.is_speech(fricative) is True

    monkeypatch.setattr(secrets, "has_key", lambda eid: eid == "gemini")
    assert speech.resolve_stt_engine("auto", {"privacy_mode": "cloud"}) == "gemini"
    assert speech.resolve_stt_engine("auto", {"privacy_mode": "local"}) == "local"
    assert speech.resolve_stt_engine("local", {"privacy_mode": "cloud"}) == "local"


def test_quiet_noise_is_not_boosted_and_phantom_fillers_are_dropped() -> None:
    """Faint room hum is not amplified to loud static and Whisper phantom fillers never hijack capture."""
    import numpy as np

    from dracula.wake import WakeListener, _prepare_audio

    hum = np.full(8000, 15, dtype=np.int16)
    hum[::2] = -15
    assert float(np.abs(_prepare_audio(hum)).max()) < 0.05

    delivered: list[tuple[float, str, str]] = []
    wl = WakeListener(lambda s, t, st: delivered.append((s, t, st)))
    wl._fire_final(0.0, "", False, "I'm going to be off now.")
    wl._fire_early(0.9, "speech")
    wl._fire_final(0.0, "", False, "Thank you very much.")
    wl._fire_final(1.0, "open Chrome", True, "Dracula, open Chrome")
    wl._finish_capture()
    assert delivered[-1][2] == "final"
    assert delivered[-1][1] == "open Chrome"


def test_cmd_launch_contract_type_and_telemetry_interfaces() -> None:
    """`apps_search('cmd')` prioritizes Command Prompt, 'run command' grants `type`, and telemetry includes IPv4 interfaces."""
    import sys

    from dracula import fast_path, telemetry, tools
    from dracula.core import build_contract, effects_from_utterance
    from dracula.tools import desktop

    if sys.platform == "win32":
        builtin = desktop._builtin_win_app("cmd")
        assert builtin is not None and builtin[0] == "Command Prompt" and builtin[1] == ("cmd.exe",)

    eff = effects_from_utterance("open cmd and run the command for network scan")
    assert {"read", "navigate", "type"} <= eff
    contract = build_contract("open cmd and run the command for network scan")
    assert contract.permits_tool("ui_type", tools.effects_for("ui_type"))
    assert fast_path.match("open cmd and run ipconfig") is None

    validated = tools.REGISTRY["ui_type"].validate({"text": "ipconfig /all", "enter": True, "window": "Command Prompt"})
    assert validated.window == "Command Prompt" and validated.enter is True

    snap = telemetry.sample()
    assert isinstance(snap.get("interfaces"), list)


@pytest.mark.asyncio
async def test_router_rate_limit_retries_after_side_effects_and_nat64_public_ip(tmp_path: Path) -> None:
    """Same-route 429 rate_limit recovers after side effects start; NAT64 public IPv4 is permitted while loopback stays blocked."""
    from dracula.core.effects import effects_from_utterance
    from dracula.core.net_guard import validate_public_ip
    from dracula.providers import Completion, ProviderError, Router
    from dracula.providers.router import ProviderStatus
    from dracula.store import Store
    from dracula.tools.registry import ToolError

    # Effects check
    assert "type" in effects_from_utterance("Open CMD and do a network scan")
    assert "click" in effects_from_utterance("open chrome go on youtube and play mere rashke kamar")

    # NAT64 public vs loopback IPv4 check
    assert str(validate_public_ip("64:ff9b::14cc:f4c0")) == "64:ff9b::14cc:f4c0"
    with pytest.raises(ToolError):
        validate_public_ip("64:ff9b::7f00:1")

    # Router 429 recovery with allow_fallback=False (no cross-provider replay)
    store = Store(tmp_path / "rl.db")
    try:
        class _Primary:
            def __init__(self) -> None:
                self.calls = 0

            async def stream(self, model, system, messages, tools_):
                self.calls += 1
                if self.calls == 1:
                    raise ProviderError("Gemini rate limit reached.", retryable=True, kind="rate_limit", retry_after_s=0.0)
                yield Completion("ok after 429")

            async def aclose(self) -> None:
                pass

        class _Backup:
            def __init__(self) -> None:
                self.calls = 0

            async def stream(self, model, system, messages, tools_):
                self.calls += 1
                yield Completion("wrong backup")

            async def aclose(self) -> None:
                pass

        primary = _Primary()
        backup = _Backup()
        router = Router(
            store.get_settings,
            factory=lambda s, _k: primary if s.id == "anthropic" else backup,
            key_lookup=lambda _pid: "k",
        )
        router._status["anthropic"] = ProviderStatus(
            id="anthropic", label="Anthropic", local=False, needs_key=True, has_key=True,
            key_help="", state="ok", model="m1", fast_model="m1",
        )
        router._status["openai"] = ProviderStatus(
            id="openai", label="OpenAI", local=False, needs_key=True, has_key=True,
            key_help="", state="ok", model="m2", fast_model="m2",
        )
        events = [e async for e in router.stream("sys", [{"role": "user", "content": "hi"}], [], allow_fallback=False)]
        assert events[-1].text == "ok after 429"
        assert primary.calls == 2 and backup.calls == 0
    finally:
        store.close()


def test_wake_cancel_capture_aborts_ptt_and_capture_window(monkeypatch: pytest.MonkeyPatch) -> None:
    """Kill switch capture abort stops speech and clears PTT/wake capture without transcribing."""
    from dracula import speech
    from dracula import wake as wake_mod

    stopped: list[bool] = []
    monkeypatch.setattr(speech, "stop", lambda: stopped.append(True))
    stages: list[str] = []
    listener = wake_mod.WakeListener(lambda _s, _t, st: stages.append(st))
    listener._ptt_active = True
    listener._ptt_frames = [b"chunk"]
    listener._capture_until = 999999.0
    listener._capture_parts = [b"speech"]
    listener._capture_closing = True

    listener.cancel_capture()

    assert stopped == [True]
    assert listener._ptt_active is False
    assert listener._ptt_frames == []
    assert listener._capture_until == 0.0
    assert listener._capture_parts == []
    assert listener._capture_closing is False
    assert stages == ["ended"]


def test_trigger_kill_stops_speech_aborts_external_voice_and_notifies_when_idle(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """/api/control/kill and WS run.cancel stop speech, send kill to `/ws/voice`, and broadcast notice."""
    from fastapi.testclient import TestClient

    from dracula import speech
    from dracula.gateway import Hub, create_app
    from dracula.store import Store

    stopped: list[bool] = []
    monkeypatch.setattr(speech, "stop", lambda: stopped.append(True))

    store = Store(tmp_path / "dracula.db")
    tok = "k" * 32
    hub = Hub(tok, store=store)
    try:
        with TestClient(create_app(hub, port=47834), base_url="http://127.0.0.1:47834") as client:
            with client.websocket_connect(
                "/ws/voice",
                headers={"origin": "http://127.0.0.1:47834", "host": "127.0.0.1:47834"},
            ) as voice_ws, client.websocket_connect(
                "/ws",
                headers={"origin": "http://127.0.0.1:47834", "host": "127.0.0.1:47834"},
            ) as hud_ws:
                voice_ws.send_json({"type": "hello", "token": tok})
                assert voice_ws.receive_json()["type"] == "settings"
                hud_ws.send_json({"type": "hello", "token": tok})
                assert hud_ws.receive_json()["type"] == "ready"

                resp = client.post(
                    "/api/control/kill",
                    headers={"Authorization": f"Bearer {tok}", "Host": "127.0.0.1:47834"},
                )
                assert resp.status_code == 200
                assert resp.json()["ok"] is True
                assert stopped
                assert voice_ws.receive_json() == {"type": "kill"}

                seen = [hud_ws.receive_json() for _ in range(3)]
                assert any(m.get("type") == "speech.level" and m.get("level") == 0.0 for m in seen)
                assert any(m.get("type") == "voice.session" and m.get("state") == "ended" for m in seen)
                assert any(m.get("type") == "notice" and "kill switch" in m.get("message", "").lower() for m in seen)

                hud_ws.send_json({"type": "run.cancel"})
                assert voice_ws.receive_json() == {"type": "kill"}
                seen2 = [hud_ws.receive_json() for _ in range(3)]
                assert any(m.get("type") == "notice" and "kill switch" in m.get("message", "").lower() for m in seen2)
    finally:
        store.close()


def test_supervisor_summon_flag_clears_background_flag_on_stopped_shell(tmp_path: Path) -> None:
    """Writing summon_shell.flag strips --background when waking a stopped shell child."""
    from dracula.supervisor import ChildSpec, Supervisor

    specs = [
        ChildSpec(name="core", argv=["python", "-c", "pass"], critical=True),
        ChildSpec(name="shell", argv=["python", "-c", "pass", "--background"], exit_policy="on-failure"),
    ]
    sup = Supervisor(specs, data_dir=tmp_path)
    sup._children["core"].proc = None
    sup._children["shell"].status = "stopped"
    sup._children["shell"].next_start_at = float("inf")
    # Prevent actual spawning during step() by removing next_start_at check side effects on core:
    sup._children["core"].status = "unavailable"

    (tmp_path / "summon_shell.flag").write_text("1", encoding="utf-8")
    # Mark shell unavailable only after flag processing? No, inspect argv right after step by avoiding spawn:
    sup._spawn_child = lambda rt: setattr(rt, "status", "spawned")  # type: ignore[method-assign]
    sup.step()

    assert "--background" not in sup._children["shell"].spec.argv
    assert sup._children["shell"].status == "spawned"









