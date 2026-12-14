"""Isolated Orb child process connecting to core `/ws` with optional pipe heartbeat (C2.1 / C4.2)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any

from ...config import DATA_DIR
from ...core.instance import control_file_path
from ...supervisor import EXIT_UNAVAILABLE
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
                    return data
            except (OSError, ValueError):
                pass
        time.sleep(0.15)
    return None


async def _ws_pump(
    orb_host: OrbHost,
    data_dir: Path,
    stop: threading.Event,
    *,
    emit_heartbeats: bool,
) -> None:
    import websockets

    last_hb = 0.0
    last_state = orb_host.controller.state
    while not stop.is_set():
        if emit_heartbeats and (time.monotonic() - last_hb) >= 1.5:
            last_hb = time.monotonic()
            print(json.dumps({"type": "heartbeat", "pid": os.getpid(), "ts": time.time()}), flush=True)

        info = load_control_info(data_dir=data_dir, timeout_s=1.0)
        if not info:
            orb_host.on_event({"type": "error", "message": "Core offline", "code": "core_down"})
            await asyncio.sleep(0.5)
            continue

        base_url = str(info["url"]).rstrip("/")
        ws_url = base_url.replace("http://", "ws://", 1).replace("https://", "wss://", 1) + "/ws"
        token = str(info["token"])
        try:
            async with websockets.connect(ws_url, open_timeout=5.0) as ws:
                await ws.send(json.dumps({"type": "hello", "token": token}))
                while not stop.is_set():
                    if emit_heartbeats and (time.monotonic() - last_hb) >= 1.5:
                        last_hb = time.monotonic()
                        print(json.dumps({"type": "heartbeat", "pid": os.getpid(), "ts": time.time()}), flush=True)
                    try:
                        raw = await asyncio.wait_for(ws.recv(), timeout=1.0)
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
            orb_host.on_event({"type": "error", "message": "Core disconnected", "code": "core_down"})
            if emit_heartbeats and (time.monotonic() - last_hb) >= 1.5:
                last_hb = time.monotonic()
                print(json.dumps({"type": "heartbeat", "pid": os.getpid(), "ts": time.time()}), flush=True)
            await asyncio.sleep(0.75)


def run_orb_child(*, data_dir: Path | None = None, emit_heartbeats: bool = True) -> int:
    """Start the standalone orb window connected to the running Dracula core over loopback `/ws`."""
    target_dir = data_dir or DATA_DIR
    reduced = os_reduced_motion()
    orb_window = OrbWindow("Dracula")
    orb_window.create(None)
    if sys.platform.startswith("linux") and not orb_window.available:
        log.warning("Linux orb overlay unavailable (%s); exiting cleanly", orb_window._overlay_mode or "headless")
        return EXIT_UNAVAILABLE
    orb_host = OrbHost(orb_window, reduced_motion=reduced)

    stop = threading.Event()

    def _bg() -> None:
        with contextlib.suppress(Exception):
            asyncio.run(_ws_pump(orb_host, target_dir, stop, emit_heartbeats=emit_heartbeats))

    threading.Thread(target=_bg, name="dracula-orb-ws", daemon=True).start()

    try:
        if orb_window.available and sys.platform == "win32":
            import webview

            webview.start(lambda: orb_host.run_forever())
        else:
            orb_host.run_forever(max_seconds=None)
    finally:
        stop.set()
    return 0
