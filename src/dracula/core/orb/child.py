"""Isolated Orb child process connecting to core `/ws` with optional pipe heartbeat (C2.1 / C4.2)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import queue
import sys
import threading
import time
from pathlib import Path
from typing import Any

from ...config import DATA_DIR
from ...core.instance import _pid_alive, control_file_path
from ...supervisor import EXIT_UNAVAILABLE
from . import card_actions
from .layered import announce_state, os_reduced_motion
from .window import OrbHost, OrbWindow

log = logging.getLogger("dracula.orb.child")


def load_control_info(data_dir: Path | None = None, timeout_s: float = 10.0) -> dict[str, Any] | None:
    path = control_file_path(data_dir or DATA_DIR)
    deadline = time.monotonic() + max(0.1, timeout_s)
    while time.monotonic() < deadline:
        if path.is_file():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and data.get("url") and data.get("token"):
                    pid = data.get("pid")
                    if not isinstance(pid, int) or _pid_alive(pid):
                        return data
            except (OSError, ValueError):
                pass
        time.sleep(0.15)
    return None


async def _flush_outgoing(ws: Any, outgoing: queue.SimpleQueue[dict[str, Any]]) -> None:
    while True:
        try:
            payload = outgoing.get_nowait()
        except queue.Empty:
            return
        await ws.send(json.dumps(payload))


async def _ws_pump(
    orb_host: OrbHost,
    data_dir: Path,
    stop: threading.Event,
    *,
    emit_heartbeats: bool,
    outgoing: queue.SimpleQueue[dict[str, Any]] | None = None,
    startup_grace_s: float = 0.0,
    parent_pid: int | None = None,
) -> None:
    import websockets

    last_hb = 0.0
    last_state = orb_host.controller.state
    out_q = outgoing if outgoing is not None else queue.SimpleQueue()
    offline_since: float | None = None
    core_down_error = False
    connected_once = False

    def _exit_if_parent_gone() -> None:
        if parent_pid is not None and not _pid_alive(parent_pid):
            stop.set()
            with contextlib.suppress(Exception):
                orb_host.window.destroy()
            os._exit(0)

    def _emit_hb() -> None:
        nonlocal last_hb
        if emit_heartbeats and (time.monotonic() - last_hb) >= 1.5:
            last_hb = time.monotonic()
            print(json.dumps({"type": "heartbeat", "pid": os.getpid(), "ts": time.time()}), flush=True)

    while not stop.is_set():
        _exit_if_parent_gone()
        _emit_hb()

        info = load_control_info(data_dir=data_dir, timeout_s=0.5)
        if not info:
            if connected_once and parent_pid is not None:
                stop.set()
                with contextlib.suppress(Exception):
                    orb_host.window.destroy()
                os._exit(0)
            if offline_since is None:
                offline_since = time.monotonic()
            if connected_once or (time.monotonic() - offline_since) >= startup_grace_s:
                orb_host.on_event({"type": "error", "message": "Core offline", "code": "core_down"})
                core_down_error = True
            await asyncio.sleep(0.4)
            continue

        base_url = str(info["url"]).rstrip("/")
        ws_url = base_url.replace("http://", "ws://", 1).replace("https://", "wss://", 1) + "/ws"
        token = str(info["token"])
        try:
            async with websockets.connect(ws_url, open_timeout=5.0) as ws:
                await ws.send(json.dumps({"type": "hello", "token": token}))
                connected_once = True
                offline_since = None
                if core_down_error:
                    core_down_error = False
                    if orb_host.controller.state == "error":
                        orb_host.dismiss()
                while not stop.is_set():
                    _exit_if_parent_gone()
                    _emit_hb()
                    await _flush_outgoing(ws, out_q)
                    try:
                        raw = await asyncio.wait_for(ws.recv(), timeout=0.05)
                    except TimeoutError:
                        continue
                    msg_obj = json.loads(raw)
                    if isinstance(msg_obj, dict):
                        new_state = orb_host.on_event(msg_obj)
                        if new_state != last_state:
                            last_state = new_state
                            announcement = announce_state(
                                new_state,
                                str(msg_obj.get("detail") or msg_obj.get("message") or ""),
                            )
                            if announcement:
                                log.info("accessibility live-region: %s", announcement)
        except Exception as exc:
            log.debug("orb child ws reconnect (%s)", type(exc).__name__)
            if offline_since is None:
                offline_since = time.monotonic()
            if connected_once or (time.monotonic() - offline_since) >= startup_grace_s:
                orb_host.on_event({"type": "error", "message": "Core disconnected", "code": "core_down"})
                core_down_error = True
            _emit_hb()
            await asyncio.sleep(0.5)


def run_orb_child(
    *,
    data_dir: Path | None = None,
    emit_heartbeats: bool = True,
    startup_grace_s: float = 8.0,
    parent_pid: int | None = None,
) -> int:
    """Start the standalone orb window connected to the running Dracula core over loopback `/ws`."""
    target_dir = data_dir or DATA_DIR
    reduced = os_reduced_motion()
    outgoing: queue.SimpleQueue[dict[str, Any]] = queue.SimpleQueue()
    orb_window = OrbWindow("Dracula")

    def _on_move(x: int, y: int) -> None:
        outgoing.put({"type": "settings.set", "patch": {"orb_position": [x, y]}})

    def _on_card_action(action: str, card: Any) -> None:
        decision_pair = card_actions.decide(action, can_remember=bool(getattr(card, "can_remember", False)))  # type: ignore[arg-type]
        if decision_pair is None or not getattr(card, "approval_id", ""):
            return
        decision, remember = decision_pair
        if decision in ("allow", "deny"):
            outgoing.put(
                {
                    "type": "approval.respond",
                    "approval_id": card.approval_id,
                    "decision": decision,
                    "remember": bool(remember),
                }
            )

    orb_window.on_move = _on_move
    orb_window.on_card_action = _on_card_action
    orb_window.create(None)
    if sys.platform.startswith("linux") and not orb_window.available:
        log.warning("Linux orb overlay unavailable (%s); exiting cleanly", orb_window._overlay_mode or "headless")
        return EXIT_UNAVAILABLE
    orb_host = OrbHost(orb_window, reduced_motion=reduced)

    stop = threading.Event()

    def _bg() -> None:
        with contextlib.suppress(Exception):
            asyncio.run(
                _ws_pump(
                    orb_host,
                    target_dir,
                    stop,
                    emit_heartbeats=emit_heartbeats,
                    outgoing=outgoing,
                    startup_grace_s=startup_grace_s,
                    parent_pid=parent_pid,
                )
            )

    threading.Thread(target=_bg, name="dracula-orb-ws", daemon=True).start()

    try:
        if orb_window.available and orb_window._win32_overlay is None and sys.platform == "win32":
            import webview

            webview.start(lambda: orb_host.run_forever())
        else:
            orb_host.run_forever(max_seconds=None)
    finally:
        stop.set()
    return 0
