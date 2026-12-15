"""Entry point: start the core (uvicorn on a background thread) and the HUD window (main thread)."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import logging
import logging.handlers
import os
import queue
import secrets as pysecrets
import sys
import threading
import time
from collections.abc import Callable
from typing import Any

import uvicorn

from . import __version__, crash, tray
from .config import DATA_DIR, DB_PATH, HOST, LOG_PATH, PORT, ensure_dirs, env_var
from .core.atomic import atomic_write_json
from .core.instance import (
    InstanceLock,
    _pid_alive,
    control_file_path,
    is_port_free,
    pick_free_port,
)
from .gateway import Hub, create_app
from .hotkeys import HotkeyThread
from .protocol import msg
from .secrets import redact
from .store import Store


class _RedactFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact(str(record.getMessage()))
        record.args = ()
        return True


class _JsonFormatter(logging.Formatter):
    """Emit one strict single-line JSON object per log record (C0.8)."""

    def format(self, record: logging.LogRecord) -> str:
        ts = self.formatTime(record, self.datefmt)
        payload = {
            "ts": ts,
            "level": record.levelname,
            "logger": record.name,
            "msg": redact(record.getMessage()),
        }
        if record.exc_info:
            payload["exc"] = redact(self.formatException(record.exc_info))
        return json.dumps(payload, ensure_ascii=False)


def _setup_logging(verbose: bool) -> None:
    ensure_dirs()
    handler: logging.Handler = logging.handlers.RotatingFileHandler(
        LOG_PATH, maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    fmt = _JsonFormatter()
    handlers = [handler]
    if sys.stderr is not None:  # there is no console when Windows starts Dracula at sign-in
        handlers.append(logging.StreamHandler(sys.stderr))
    for h in handlers:
        h.setFormatter(fmt)
        h.addFilter(_RedactFilter())
    logging.basicConfig(level=logging.DEBUG if verbose else logging.INFO, handlers=handlers, force=True)
    for noisy in ("httpx", "httpx2", "httpcore", "openai", "anthropic", "uvicorn.access", "pywebview"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def _add_runtime_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--no-window", action="store_true", help="run the core only and print the HUD URL")
    parser.add_argument("--background", action="store_true",
                        help="start without showing the window (used when starting at sign-in)")
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--direct", action="store_true", help="run core + HUD directly in one process")
    parser.add_argument("--safe-mode", action="store_true", help="disable optional subsystems for recovery")
    parser.add_argument("--port", type=int, default=0, help="bind core HTTP/WebSocket port")


def main() -> None:
    parser = argparse.ArgumentParser(prog="dracula", description="Dracula desktop assistant")
    _add_runtime_flags(parser)
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--doctor", action="store_true",
                        help="check what works on this computer and print a report, then exit")
    parser.add_argument("--orb-selftest", action="store_true",
                        help="render all orb states into layered overlay + PNG captures and exit")
    parser.add_argument("--bundle", action="store_true",
                        help="with --doctor: write a redacted diagnostic zip bundle")
    parser.add_argument("--json", action="store_true", help="with --doctor: print the report as JSON")
    sub = parser.add_subparsers(dest="command")
    audit_parser = sub.add_parser("audit", help="check the tamper-evident audit log (T1.8)")
    audit_parser.add_argument("action", choices=["verify"], help="verify: recompute every MAC in the chain")
    audit_parser.add_argument("--json", action="store_true", help="print the report as JSON")
    ptt_parser = sub.add_parser("push-to-talk", help="Wayland/CLI push-to-talk trigger (T6.5)")
    ptt_parser.add_argument("action", choices=["start", "stop"], help="start or stop push-to-talk")
    sub.add_parser("kill", help="trigger the kill switch on a running instance (T6.5)")
    sub.add_parser("exit-safe-mode", help="ask the supervisor to leave safe mode and restore children (R1.2)")
    core_parser = sub.add_parser("core", help="run the Dracula core process directly (C2.1)")
    _add_runtime_flags(core_parser)
    shell_parser = sub.add_parser("shell", help="run the Dracula HUD window process (C2.1)")
    shell_parser.add_argument("--background", action="store_true")
    sub.add_parser("orb", help="run the Dracula always-on-top orb overlay process (C2.1)")
    sub.add_parser("voice", help="run the Dracula voice worker process (C2.1)")
    sup_parser = sub.add_parser("supervise", help="run Dracula under the multi-process supervisor (C2.1)")
    _add_runtime_flags(sup_parser)
    args = parser.parse_args()
    cmd = getattr(args, "command", None)
    if cmd == "audit":
        sys.exit(_audit_verify(as_json=getattr(args, "json", False)))
    if cmd == "push-to-talk":
        sys.exit(_send_control(f"ptt-{args.action}"))
    if cmd == "kill":
        sys.exit(_send_control("kill"))
    if cmd == "exit-safe-mode":
        ensure_dirs()
        (DATA_DIR / "exit_safe_mode.flag").write_text("1", encoding="utf-8")
        _send_control("exit-safe-mode")
        sys.exit(0)
    if cmd == "shell":
        sys.exit(_run_shell(background=getattr(args, "background", False)))
    if cmd == "orb":
        sys.exit(_run_orb_child())
    if cmd == "voice":
        sys.exit(_run_voice_child())
    if cmd == "supervise":
        sys.exit(_run_supervisor(args))
    if args.doctor:
        from . import doctor

        sys.exit(doctor.main(as_json=args.json, bundle=args.bundle))
    if args.orb_selftest:
        from .core.orb.selftest import run_orb_selftest

        rep = run_orb_selftest()
        print(json.dumps(rep, indent=2))
        sys.exit(0 if rep.get("ok") else 1)
    if cmd is None and not args.direct:
        sys.exit(_run_supervisor(args))
    _run_core(args)


def _run_supervisor(args: argparse.Namespace) -> int:
    from .supervisor import Supervisor, build_default_specs, preferred_python_executable

    _setup_logging(getattr(args, "verbose", False))
    ensure_dirs()
    if not getattr(args, "no_window", False) and not getattr(args, "background", False) and tray.summon_running_copy():
        return 0
    requested_port = int(getattr(args, "port", 0) or PORT)
    specs = build_default_specs(
        data_dir=DATA_DIR,
        port=requested_port,
        safe_mode=bool(getattr(args, "safe_mode", False)),
        with_shell=not bool(getattr(args, "no_window", False)),
        background=bool(getattr(args, "background", False)),
        python_exe=preferred_python_executable(),
    )

    def _on_safe_mode(reason: str) -> None:
        from . import doctor

        log.critical("Dracula entered SAFE MODE: %s", reason)
        with __import__("contextlib").suppress(Exception):
            doctor.write_bundle(include_slow_doctor=False)

    _remove_control_file()
    for flag_name in ("shutdown.flag", "summon_shell.flag", "exit_safe_mode.flag"):
        with contextlib.suppress(OSError):
            (DATA_DIR / flag_name).unlink(missing_ok=True)
    log = logging.getLogger("dracula.supervisor")
    sup = Supervisor(specs, data_dir=DATA_DIR, on_safe_mode=_on_safe_mode)
    crash.install_hooks("supervisor", on_shutdown=sup.stop)
    sup.run_forever()
    return 0


def _allow_foreground_on_windows() -> None:
    """Permit sibling Dracula processes (such as `shell`) to raise their window when core handles a hotkey."""
    if sys.platform != "win32":
        return
    with contextlib.suppress(Exception):
        import ctypes

        ctypes.windll.user32.AllowSetForegroundWindow(-1)  # ASFW_ANY


def _write_summon_flag(data_dir: Any) -> None:
    with contextlib.suppress(OSError):
        data_dir.mkdir(parents=True, exist_ok=True)
        (data_dir / "summon_shell.flag").write_text("1", encoding="utf-8")


def _bring_window_forward(window_ref: dict[str, Any]) -> None:
    win = window_ref.get("win")
    if not win:
        return
    from .shell import force_foreground

    try:
        win.restore()
        win.show()
        if not force_foreground():
            logging.getLogger("dracula").warning("could not bring the Dracula window to the front")
    except Exception:
        logging.getLogger("dracula").exception("bringing the window forward failed")


def _apply_window_action(window_ref: dict[str, Any], action: str) -> None:
    win = window_ref.get("win")
    if not win:
        return
    if action == "minimize":
        win.minimize()
    elif action == "toggle_maximize":
        _toggle_max(win, window_ref)
    elif action == "close":
        win.destroy()
    elif action in ("restore", "focus"):
        _bring_window_forward(window_ref)


def _make_window_lifecycle(
    window_ref: dict[str, Any],
    background: dict[str, Any],
    *,
    get_keep_running: Callable[[], bool],
    get_status_line: Callable[[], str],
    on_close_quit: Callable[[], None] | None = None,
) -> tuple[Callable[[], bool], Callable[[], None], Callable[[], None]]:
    log = logging.getLogger("dracula")

    def hide_window() -> None:
        win = window_ref.get("win")
        if not win:
            return
        try:
            win.hide()
        except Exception:
            log.exception("hiding the window failed")
            return
        icon = background.get("icon")
        if icon is not None and not background.get("told"):
            background["told"] = True
            line = get_status_line()
            icon.notify(
                f"{icon.name} is still running",
                f"{line}. Click this icon to open it, or right-click it to quit.",
            )

    def closing() -> bool:
        icon = background.get("icon")
        if background.get("quitting") or icon is None or not icon.active:
            if on_close_quit is not None:
                on_close_quit()
            return True
        try:
            keep = bool(get_keep_running())
        except Exception:
            log.exception("could not read the background setting; closing normally")
            if on_close_quit is not None:
                on_close_quit()
            return True
        if not keep:
            if on_close_quit is not None:
                on_close_quit()
            return True
        threading.Timer(0.05, hide_window).start()
        return False

    def quit_app() -> None:
        background["quitting"] = True
        win = window_ref.get("win")
        if win:
            with contextlib.suppress(Exception):
                win.destroy()

    return closing, hide_window, quit_app


def _read_live_control_info() -> dict[str, Any] | None:
    path = _control_file()
    if not path.is_file():
        return None
    with contextlib.suppress(OSError, ValueError):
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.get("url") and data.get("token"):
            pid = data.get("pid")
            if not isinstance(pid, int) or _pid_alive(pid):
                return data
    return None


def _shell_ws_loop(
    window_ref: dict[str, Any],
    state: dict[str, Any],
    background: dict[str, Any],
    outgoing: queue.SimpleQueue[dict[str, Any]],
    stop: threading.Event,
) -> None:
    import websockets

    log = logging.getLogger("dracula.shell")

    async def _run() -> None:
        while not stop.is_set():
            info = _read_live_control_info()
            if not info:
                await asyncio.sleep(0.3)
                continue
            ws_url = str(info["url"]).rstrip("/").replace("http://", "ws://", 1).replace("https://", "wss://", 1) + "/ws"
            token = str(info["token"])
            try:
                async with websockets.connect(ws_url, open_timeout=5.0) as ws:
                    await ws.send(json.dumps({"type": "hello", "token": token}))
                    while not stop.is_set():
                        while True:
                            try:
                                out = outgoing.get_nowait()
                            except queue.Empty:
                                break
                            await ws.send(json.dumps(out))
                        try:
                            raw = await asyncio.wait_for(ws.recv(), timeout=0.1)
                        except TimeoutError:
                            continue
                        msg_obj = json.loads(raw)
                        if not isinstance(msg_obj, dict):
                            continue
                        kind = msg_obj.get("type")
                        if kind in ("ready", "settings"):
                            cfg = msg_obj.get("settings")
                            if isinstance(cfg, dict):
                                state["keep_running"] = bool((cfg.get("background") or {}).get("keep_running", True))
                                wake_on = bool((cfg.get("voice") or {}).get("wake_word", False))
                                state["wake_word"] = wake_on
                                if kind == "ready":
                                    state["status_line"] = "Listening" if wake_on else "Standing by"
                        elif kind == "ui.focus":
                            reason = str(msg_obj.get("reason") or "")
                            if reason.startswith("window."):
                                _apply_window_action(window_ref, reason.removeprefix("window."))
                            else:
                                _bring_window_forward(window_ref)
                        elif kind == "voice.session":
                            vstate = str(msg_obj.get("state") or "")
                            icon = background.get("icon")
                            if vstate == "listening":
                                state["status_line"] = "Listening"
                                if icon is not None:
                                    icon.set_state("listening", mic_active=True)
                            elif vstate == "handoff":
                                state["status_line"] = "Waiting for you"
                                if icon is not None:
                                    icon.set_state("attention", mic_active=False)
                            else:
                                state["status_line"] = "Listening" if state.get("wake_word") else "Standing by"
                                if icon is not None:
                                    icon.set_state("idle", mic_active=False)
                        elif kind == "state":
                            rstate = str(msg_obj.get("state") or "")
                            icon = background.get("icon")
                            if rstate:
                                state["status_line"] = rstate.replace("_", " ").capitalize()
                                if icon is not None:
                                    icon.set_state(rstate, mic_active=False)
                        elif kind == "approval.request":
                            state["status_line"] = "Approval needed"
                            icon = background.get("icon")
                            if icon is not None:
                                icon.set_state("attention", mic_active=False)
                        elif kind in ("assistant.done", "approval.resolved"):
                            state["status_line"] = "Listening" if state.get("wake_word") else "Standing by"
                            icon = background.get("icon")
                            if icon is not None:
                                icon.set_state("idle", mic_active=False)
                        elif kind == "error":
                            state["status_line"] = "Fault"
                            icon = background.get("icon")
                            if icon is not None:
                                icon.set_state("error", mic_active=False)
            except Exception as exc:
                log.debug("shell ws reconnect (%s)", type(exc).__name__)
                await asyncio.sleep(0.5)

    with contextlib.suppress(Exception):
        asyncio.run(_run())


def _run_shell(*, background: bool = False) -> int:
    from .supervisor import EXIT_UNAVAILABLE

    _setup_logging(False)
    crash.install_hooks("shell")
    if sys.platform.startswith("linux") and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        logging.getLogger("dracula.shell").warning("No X11/Wayland display available; shell child marked unavailable.")
        return EXIT_UNAVAILABLE
    deadline = time.monotonic() + 20.0
    info = _read_live_control_info()
    while time.monotonic() < deadline and not info:
        info = _read_live_control_info()
        if info:
            break
        time.sleep(0.2)
    if not info:
        logging.getLogger("dracula.shell").error("core did not publish control.json in time")
        return 1
    from .shell import run_window

    url = f"{info['url'].rstrip('/')}/#t={info['token']}"
    window_ref: dict[str, Any] = {}
    bg_state: dict[str, Any] = {"quitting": False, "told": False, "icon": None}
    shell_state: dict[str, Any] = {
        "keep_running": True,
        "wake_word": False,
        "status_line": "Standing by",
    }
    outgoing: queue.SimpleQueue[dict[str, Any]] = queue.SimpleQueue()
    stop_ws = threading.Event()

    def _current_info() -> dict[str, Any]:
        return _read_live_control_info() or info

    def _trigger_shutdown() -> None:
        stop_ws.set()
        _post_control_info(_current_info(), "shutdown")

    closing, _hide_window, quit_app = _make_window_lifecycle(
        window_ref,
        bg_state,
        get_keep_running=lambda: bool(shell_state["keep_running"]),
        get_status_line=lambda: str(shell_state["status_line"]),
        on_close_quit=_trigger_shutdown,
    )

    def _open_from_tray() -> None:
        _bring_window_forward(window_ref)
        _post_control_info(_current_info(), "summon")

    def _kill_from_hotkey() -> None:
        from . import speech

        speech.stop()
        _post_control_info(_current_info(), "kill")

    def _quit_from_tray() -> None:
        quit_app()
        _trigger_shutdown()

    if tray.AVAILABLE:
        icon = tray.Tray(
            "Dracula",
            on_open=_open_from_tray,
            on_quit=_quit_from_tray,
            on_toggle_wake=lambda on: outgoing.put({"type": "settings.set", "patch": {"voice": {"wake_word": bool(on)}}}),
            status=lambda: (str(shell_state["status_line"]), bool(shell_state["wake_word"])),
        )
        if icon.start():
            bg_state["icon"] = icon
        else:
            logging.getLogger("dracula.shell").warning("no notification-area icon, so closing the window will quit Dracula")

    threading.Thread(
        target=_shell_ws_loop,
        args=(window_ref, shell_state, bg_state, outgoing, stop_ws),
        name="dracula-shell-ws",
        daemon=True,
    ).start()

    mac_hotkeys = HotkeyThread(_open_from_tray, _kill_from_hotkey) if sys.platform == "darwin" else None
    hidden = background and bg_state["icon"] is not None
    try:
        run_window(
            url,
            window_ref,
            title="Dracula",
            hidden=hidden,
            on_closing=closing,
            on_start=(mac_hotkeys.start if mac_hotkeys is not None else None),
        )
    except Exception as exc:
        logging.getLogger("dracula.shell").warning("HUD window backend unavailable: %s", exc)
        return EXIT_UNAVAILABLE
    finally:
        if mac_hotkeys is not None:
            mac_hotkeys.stop()
        stop_ws.set()
        if bg_state["icon"] is not None:
            bg_state["icon"].stop()
    if window_ref.get("browser_fallback"):
        return EXIT_UNAVAILABLE
    return 0


def _run_orb_child() -> int:
    _setup_logging(False)
    crash.install_hooks("orb")
    from .core.orb.child import run_orb_child

    return run_orb_child(data_dir=DATA_DIR, emit_heartbeats=True)


def _run_voice_child() -> int:
    _setup_logging(False)
    from .core.voice_child import run_voice_child

    return run_voice_child(data_dir=DATA_DIR, emit_heartbeats=True)


def _run_core(args: argparse.Namespace) -> None:
    if not args.no_window and tray.summon_running_copy():
        return  # Dracula is already running, perhaps hidden: its window has been asked to come forward
    _setup_logging(args.verbose)
    log = logging.getLogger("dracula")
    safe_mode = bool(getattr(args, "safe_mode", False) or env_var("SAFE_MODE") == "1")
    requested_port = int(getattr(args, "port", 0) or PORT)
    active_port = requested_port if is_port_free(requested_port, HOST) else pick_free_port(requested_port, HOST)
    lock = InstanceLock(DATA_DIR)
    if not lock.acquire(port=active_port):
        if not args.no_window and tray.summon_running_copy():
            return
        log.warning("replacing existing core lock or running side-by-side on port %s", active_port)

    # A fixed token is honoured only for development so the Vite dev server can reconnect across restarts.
    token = env_var("TOKEN") or pysecrets.token_urlsafe(32)
    url = f"http://{HOST}:{active_port}/#t={token}"

    window_ref: dict[str, Any] = {}
    background: dict[str, Any] = {"quitting": False, "told": False, "icon": None}
    # T4.4: the orb lives in its own small always-on-top window, created here (before webview.start,
    # which requires every window to exist first) and placed once the loop reports the screen size.
    # `--no-window` skips it: that mode is for development, with no web view running at all.
    orb_host: Any = None
    orb_window: Any = None

    def window_control(action: str) -> None:
        _apply_window_action(window_ref, action)

    closing, _hide_window, quit_app = _make_window_lifecycle(
        window_ref,
        background,
        get_keep_running=lambda: bool((hub.store.get_settings().get("background") or {}).get("keep_running", True)),
        get_status_line=lambda: hub.background_status()[0],
    )

    hub = Hub(token, window_control=None if args.no_window else window_control, port=active_port)
    crash.install_hooks("core", fault_log=hub.faults, on_shutdown=lambda: setattr(server, "should_exit", True))
    if safe_mode:
        hub.degraded_modes = sorted({*hub.degraded_modes, "safe_mode"})
    _write_control_file(token, port=active_port)
    server = uvicorn.Server(uvicorn.Config(create_app(hub, port=active_port), host=HOST, port=active_port,
                                           log_config=None, ws_max_size=200_000, access_log=False))
    hub.on_shutdown = lambda: setattr(server, "should_exit", True)
    server_thread = threading.Thread(target=server.run, name="dracula-core", daemon=True)
    server_thread.start()
    deadline = time.monotonic() + 15
    while not server.started and server_thread.is_alive() and time.monotonic() < deadline:
        time.sleep(0.05)
    if not server.started:
        log.error("core failed to start on %s:%s (is another Dracula running?)", HOST, active_port)
        lock.release()
        _remove_control_file()
        sys.exit(1)

    def bring_forward() -> None:  # used by the wake word; it sends its own ui.focus with the reason
        _bring_window_forward(window_ref)

    def show_orb() -> None:
        """Show the orb for a summon, from whichever thread asked.

        Only sets state - `OrbHost.tick` draws on the web view's own thread - so it is safe to call
        from the gateway's asyncio thread and from the hotkey thread alike. A no-op before the window
        exists (there is none under `--no-window`) and when it failed to create.
        """
        if orb_host is not None:
            orb_host.appear()

    shell_managed = os.environ.get("DRACULA_SHELL_MANAGED") == "1"

    def summon_from_gateway() -> None:
        """The assistant was summoned by the wake word or by push-to-talk.

        **This is where the orb is shown, and it used to be where it was not.** `hub.summon` was
        bound straight to `bring_forward`, so hearing "Dracula" raised the HUD and left the orb
        hidden - only the global hotkey ever called `OrbHost.appear`. The orb is the point of the
        wake word: it is what the user is meant to watch while they speak. Found by following the
        summon path rather than by reading the orb, because every orb test passed. The composition
        lives in `summon_actions`, so a test can assert both halves run rather than only that each
        half works in isolation.
        """
        _allow_foreground_on_windows()
        if shell_managed:
            _write_summon_flag(DATA_DIR)
        summon_actions(bring_forward=bring_forward, show_orb=show_orb)()
        if args.no_window:
            hub.call_soon(lambda: hub.broadcast(msg("ui.focus", reason="wake")))

    def summon() -> None:
        log.info("summon triggered (hotkey)")
        _allow_foreground_on_windows()
        if shell_managed:
            _write_summon_flag(DATA_DIR)
        summon_actions(bring_forward=bring_forward, show_orb=show_orb)()
        hub.call_soon(lambda: hub.broadcast(msg("ui.focus", reason="hotkey")))

    def kill() -> None:
        from . import speech

        log.info("kill switch triggered (hotkey)")
        speech.stop()
        hub.call_soon(lambda: hub.trigger_kill("Stopped by kill switch."))

    # The wake word and push-to-talk both summon through the gateway; that path shows the orb too.
    hub.summon = summon_from_gateway
    hotkeys = None if (sys.platform == "darwin" and args.no_window and shell_managed) else HotkeyThread(summon, kill)
    if hotkeys is not None:
        hotkeys.start()
    if not args.no_window and tray.AVAILABLE:
        stored = hub.store.get_settings()
        name = (stored.get("assistant_name") or "Dracula").replace(".", "")
        icon = tray.Tray(name, on_open=summon, on_quit=quit_app,
                         on_toggle_wake=lambda on: hub.call_soon(lambda: hub.set_wake_word(on)),
                         status=hub.background_status)
        if icon.start():
            background["icon"] = icon
            hub.can_background = True
        else:
            log.warning("no notification-area icon, so closing the window will quit Dracula")
        try:  # keep the sign-in entry pointing at this copy if it was moved, and the setting honest if removed
            if bool((stored.get("background") or {}).get("start_at_login")) != tray.starts_at_login():
                tray.set_start_at_login(bool((stored.get("background") or {}).get("start_at_login")))
        except OSError:
            log.warning("could not update the sign-in entry", exc_info=True)
    log.info("Dracula %s core listening on %s:%s", __version__, HOST, active_port)

    try:
        if args.no_window:
            print(f"HUD: {url}", flush=True)
            while server_thread.is_alive():
                time.sleep(0.5)
        else:
            from .shell import run_window

            settings = Store(DB_PATH).get_settings()
            title = (settings.get("assistant_name") or "Dracula").replace(".", "")
            hidden = args.background and background["icon"] is not None  # never hidden with no way to reach it
            from .core.orb import OrbHost, OrbWindow

            orb_window = OrbWindow(title)
            # **The other half of the round trip.** `_saved_orb_position` reads `orb_position` and
            # nothing ever wrote it, so the remembered-position feature always found None and placed
            # the orb at the default corner as if it had never been moved - `position.moved` had
            # three tests and no caller, which is the tell. The writer is injected rather than
            # imported so `window.py` stays free of the database.
            orb_window.on_move = _orb_position_writer(hub)
            
            # The screen is not known yet, so the window is created unplaced and moved by the loop;
            # a failure leaves `available` False and the assistant still runs, without an orb.
            orb_window.create(None, saved=_saved_orb_position(hub))
            orb_host = OrbHost(orb_window, reduced_motion=_reduced_motion(settings))
            hub.on_message = orb_host.on_event
            run_window(url, window_ref, title=title, hidden=hidden, on_closing=closing,
                       on_start=orb_host.run_forever)
    except KeyboardInterrupt:
        pass
    finally:
        if background["icon"] is not None:
            background["icon"].stop()
        if hotkeys is not None:
            hotkeys.stop()
        _remove_control_file()
        lock.release()
        server.should_exit = True
        server_thread.join(timeout=8)


def _control_file() -> Any:
    return control_file_path(DATA_DIR)


def _write_control_file(token: str, *, port: int = PORT) -> None:
    ensure_dirs()
    path = _control_file()
    atomic_write_json(
        path,
        {"url": f"http://{HOST}:{port}", "host": HOST, "port": port, "token": token, "pid": os.getpid()},
        indent=None,
        mode=0o600,
    )


def _remove_control_file() -> None:
    try:
        _control_file().unlink(missing_ok=True)
    except OSError:
        pass


def _post_control_info(
    info: dict[str, Any],
    action: str,
    *,
    timeout: float = 2.0,
) -> tuple[bool, dict[str, Any] | None, str | None]:
    import urllib.error
    import urllib.request

    try:
        base = str(info["url"]).rstrip("/")
        tok = str(info["token"])
    except (KeyError, TypeError):
        return False, None, "missing control url or token"
    req = urllib.request.Request(
        f"{base}/api/control/{action}",
        data=b"{}",
        method="POST",
        headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            return bool(body.get("ok")), body, None
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return False, None, str(exc)


def _send_control(action: str) -> int:
    """Send a loopback control trigger (`ptt-start`, `ptt-stop`, `kill`) to the running core."""
    path = _control_file()
    try:
        info = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        print("Dracula core is not running (no control token file).", file=sys.stderr)
        return 1
    ok, body, err = _post_control_info(info, action, timeout=3.0)
    if err is not None:
        print(f"Could not reach Dracula core: {err}", file=sys.stderr)
        return 1
    print(json.dumps(body))
    return 0 if ok else 1


def _audit_verify(*, as_json: bool = False) -> int:
    """`dracula audit verify`: recompute the audit chain and report the first break.

    Returns a process exit code: 0 only when every row verifies. A chain that is intact but
    partly unsealed exits 2, because "could not check" must not be reported as success.
    """
    import json

    ensure_dirs()
    store = Store(DB_PATH)
    try:
        report = store.verify_audit()
    finally:
        store.close()
    if as_json:
        print(json.dumps({
            "total": report.total, "sealed": report.sealed, "unsealed": report.unsealed,
            "first_bad_id": report.first_bad_id, "reason": report.reason,
            "intact": report.intact, "ok": report.ok, "summary": report.summary(),
        }, indent=2))
    else:
        print(report.summary())
        if report.first_bad_id is not None:
            print(f"Open the Audit view in the HUD and check what ran around row {report.first_bad_id}.",
                  file=sys.stderr)
    if not report.intact:
        return 1
    return 0 if report.ok else 2


def summon_actions(*, bring_forward: Callable[[], None] | None,
                   show_orb: Callable[[], None] | None) -> Callable[[], None]:
    """Compose "the assistant was summoned" out of what it has to do, skipping what is missing.

    Module level and taking its parts as arguments, so a test can prove both halves run without a
    window, a web view or a display. That seam is the whole reason this is not a closure: the bug it
    exists to prevent was a **binding** - `hub.summon` pointed at `bring_forward` alone, so the wake
    word raised the HUD and never showed the orb, and no test could see it because every orb test
    called `OrbHost` directly.

    Either half may be None: there is no HUD under `--no-window`, and the orb window may have failed
    to create. A summon must still do whatever it can rather than raising on the missing part.
    """
    def summon() -> None:
        for step in (bring_forward, show_orb):
            if step is not None:
                step()
    return summon


def _saved_orb_position(hub: Hub) -> tuple[int, int] | None:
    """The orb's remembered position, or None if it has never been moved.

    Stored in the settings kv area rather than as a setting proper: it is not something a user
    chooses, it is something the window happens to know, and putting it in Settings would add a key
    every validation path has to learn. A malformed value is treated as "never moved" rather than
    raising, because a bad two numbers must not stop the window opening.
    """
    try:
        saved = hub.store.kv("orb_position")
    except Exception:
        logging.getLogger("dracula").debug("could not read the remembered orb position", exc_info=True)
        return None
    x, y = saved.get("x"), saved.get("y")
    if isinstance(x, int) and isinstance(y, int):
        return x, y
    return None


def _orb_position_writer(hub: Hub) -> Callable[[int, int], None]:
    """The save half of the orb's position, as a callable `OrbWindow.remember` can call.

    Kept beside `_saved_orb_position` and written the same way - one `kv` patch - so the shape that
    is written is the shape that is read. A failure is logged and swallowed: the orb is still in the
    right place for this session, it just will not be remembered next time, and a database error
    must not take down the window.
    """
    def write(x: int, y: int) -> None:
        try:
            hub.store.kv("orb_position", {"x": int(x), "y": int(y)})
        except Exception:
            logging.getLogger("dracula").warning(
                "could not save the orb position", exc_info=True)
    return write


def _reduced_motion(settings: dict[str, Any]) -> bool:
    """Whether the orb should draw without animation: the user's setting, or the operating system's.

    Two sources because either is a real reason to stop moving things: a person who ticked "reduce
    motion" in Dracula's settings, and a person who set that preference in Windows and expects every
    app to honour it.
    """
    configured = settings.get("reduce_motion")
    if isinstance(configured, bool):
        return configured
    if sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Control Panel\Desktop\WindowMetrics") as key:
                # "MinAnimate" is 0 when the user has asked Windows not to animate windows.
                value, _ = winreg.QueryValueEx(key, "MinAnimate")
                return str(value) == "0"
        except OSError:
            return False
    return False


def _toggle_max(win: Any, ref: dict[str, Any]) -> None:
    if ref.get("maximized"):
        win.restore()
    else:
        win.maximize()
    ref["maximized"] = not ref.get("maximized")


if __name__ == "__main__":
    main()
