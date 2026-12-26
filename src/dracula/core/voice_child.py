"""Isolated supervised Voice worker (`dracula voice`, R1.3).

Owns microphone capture, VAD, wake verification, and STT outside the core gateway
so PortAudio/ONNX crashes never bring down text chat or tool execution. Communicates
with the running core over authenticated loopback WebSocket `/ws`.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import queue
import threading
import time
from pathlib import Path
from typing import Any

from .. import ack, crash, speech
from ..config import DATA_DIR, DB_PATH, ensure_dirs
from ..core import names as _names
from ..store import Store
from ..wake import WakeListener, find_wake, normalise_phrase
from .orb.child import load_control_info

log = logging.getLogger("dracula.voice.child")


def _apply_voice_settings(wake: WakeListener, settings: dict[str, Any]) -> None:
    voice = settings.get("voice") or {}
    aliases = list(voice.get("wake_aliases") or [])
    custom_name = settings.get("assistant_name") or ""
    if custom_name and custom_name not in ("Dracula",):
        aliases.insert(0, custom_name.replace(".", "").strip())

    enabled = bool(voice.get("wake_word")) or bool(str(voice.get("ptt_keys") or "").strip())
    wake.apply(
        enabled,
        float(voice.get("wake_sensitivity", 0.5)),
        aliases,
        str(voice.get("stt_model") or "base.en"),
        voice.get("corrections") or {},
        language=str(voice.get("language") or "auto"),
        wake_name=custom_name,
    )
    wake.wake_word_on = bool(voice.get("wake_word"))
    wake.capture_enabled = bool(voice.get("wake_listen", True))
    wake.listen_window = float(voice.get("listen_window_s", 10))
    wake.listen_pause = float(voice.get("listen_pause_s", 1.0))

    raw_engine = str(voice.get("stt_engine") or "auto")
    engine = speech.resolve_stt_engine(raw_engine, settings)
    if engine != "local" and settings.get("privacy_mode") != "local":
        model = str(voice.get("stt_cloud_model") or "") if raw_engine == engine else ""
        wake.request_stt = lambda pcm, _eng=engine, _mod=model: speech.transcribe(
            pcm, _eng, settings, _mod, vad=wake.vad
        )
    else:
        wake.request_stt = None


async def _voice_ws_loop(
    data_dir: Path,
    outbound: queue.SimpleQueue[dict[str, Any]],
    wake: WakeListener,
    stop: threading.Event,
    *,
    emit_heartbeats: bool,
    on_command: Any = None,
) -> None:
    import websockets

    last_hb = 0.0
    while not stop.is_set():
        if emit_heartbeats and (time.monotonic() - last_hb) >= 1.5:
            last_hb = time.monotonic()
            print(json.dumps({"type": "heartbeat", "pid": os.getpid(), "ts": time.time()}), flush=True)

        info = load_control_info(data_dir=data_dir, timeout_s=1.0)
        if not info:
            await asyncio.sleep(0.25)
            continue

        base_url = str(info["url"]).rstrip("/")
        ws_url = base_url.replace("http://", "ws://", 1).replace("https://", "wss://", 1) + "/ws/voice"
        token = str(info["token"])
        try:
            async with websockets.connect(ws_url, open_timeout=5.0) as ws:
                await ws.send(json.dumps({"type": "hello", "token": token}))
                outbound.put({"type": "wake.status", "status": wake.status()})
                while not stop.is_set():
                    if emit_heartbeats and (time.monotonic() - last_hb) >= 1.5:
                        last_hb = time.monotonic()
                        print(json.dumps({"type": "heartbeat", "pid": os.getpid(), "ts": time.time()}), flush=True)

                    while not outbound.empty():
                        payload = outbound.get_nowait()
                        await ws.send(json.dumps(payload))

                    try:
                        raw = await asyncio.wait_for(ws.recv(), timeout=0.1)
                    except TimeoutError:
                        continue
                    msg_obj = json.loads(raw)
                    if isinstance(msg_obj, dict):
                        if msg_obj.get("type") == "settings":
                            cfg = msg_obj.get("settings")
                            if isinstance(cfg, dict):
                                _apply_voice_settings(wake, cfg)
                                if callable(on_command):
                                    on_command(msg_obj)
                        elif callable(on_command):
                            on_command(msg_obj)
        except Exception as exc:
            log.debug("voice child ws reconnect (%s)", type(exc).__name__)
            await asyncio.sleep(0.5)


def _parent_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes

        SYNCHRONIZE = 0x00100000
        handle = ctypes.windll.kernel32.OpenProcess(SYNCHRONIZE, False, pid)
        if not handle:
            return False
        try:
            return ctypes.windll.kernel32.WaitForSingleObject(handle, 0) == 258
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def run_voice_child(
    *,
    data_dir: Path | None = None,
    emit_heartbeats: bool = True,
    parent_pid: int | None = None,
) -> int:
    """Run real supervised voice worker: WakeListener/VAD/STT + loopback WS + pipe heartbeat."""
    ensure_dirs()
    target_dir = data_dir or DATA_DIR
    stop = threading.Event()
    crash.install_hooks("voice", on_shutdown=stop.set)

    if parent_pid is not None and parent_pid > 0:
        def _watch_parent() -> None:
            while not stop.is_set():
                if not _parent_alive(parent_pid):
                    stop.set()
                    return
                time.sleep(1.0)

        threading.Thread(target=_watch_parent, name="dracula-voice-parent-watch", daemon=True).start()

    outbound: queue.SimpleQueue[dict[str, Any]] = queue.SimpleQueue()
    last_level_emit = [0.0, -1.0]
    last_settings: dict[str, Any] = {}
    wake_ack_on = [True]

    def _on_level(level: float) -> None:
        now = time.monotonic()
        clamped = round(max(0.0, min(1.0, float(level))), 3)
        if (now - last_level_emit[0]) < 0.05 and abs(clamped - last_level_emit[1]) < 0.05:
            return
        last_level_emit[0] = now
        last_level_emit[1] = clamped
        outbound.put({"type": "voice.level", "level": clamped})

    def _on_wake(score: float, text: str, stage: str) -> None:
        clean = text.strip()
        if stage == "early":
            if wake_ack_on[0]:
                ack.chime()
            outbound.put(
                {
                    "type": "voice.session",
                    "state": "listening",
                    "text": "",
                    "window_s": wake.listen_window,
                }
            )
        elif stage in ("wake", "listening", "partial"):
            outbound.put({"type": "voice.session", "state": "listening", "text": clean[:400]})
        elif stage == "ended":
            outbound.put({"type": "voice.session", "state": "ended", "text": ""})
        elif stage in ("final", "ptt"):
            if clean:
                outbound.put({"type": "voice.session", "state": "final", "text": clean[:2000]})
                outbound.put({"type": "user.message", "text": clean[:2000]})
            else:
                outbound.put({"type": "voice.session", "state": "ended", "text": ""})

    def _on_status() -> None:
        outbound.put({"type": "wake.status", "status": wake.status()})

    wake = WakeListener(_on_wake, _on_status)
    wake.on_level = _on_level

    def _ensure_mic_open() -> bool:
        if wake.state == "listening":
            return True
        if wake.state == "off":
            voice_cfg = last_settings.get("voice") or {}
            custom_name = last_settings.get("assistant_name") or ""
            aliases = list(voice_cfg.get("wake_aliases") or [])
            if custom_name and custom_name not in ("Dracula",):
                aliases.insert(0, custom_name.replace(".", "").strip())
            wake.apply(
                True,
                float(voice_cfg.get("wake_sensitivity", 0.5)),
                aliases,
                str(voice_cfg.get("stt_model") or "base.en"),
                voice_cfg.get("corrections") or {},
                language=str(voice_cfg.get("language") or "auto"),
                wake_name=custom_name,
            )
            wake.wake_word_on = bool(voice_cfg.get("wake_word"))
        deadline = time.monotonic() + 2.5
        while time.monotonic() < deadline:
            if wake.state == "listening":
                return True
            if wake.state == "error":
                return False
            time.sleep(0.05)
        return wake.state == "listening"

    def _on_command(msg_obj: dict[str, Any]) -> None:
        kind = msg_obj.get("type")
        if kind == "settings":
            cfg = msg_obj.get("settings")
            if isinstance(cfg, dict):
                last_settings.clear()
                last_settings.update(cfg)
                wake_ack_on[0] = bool((cfg.get("voice") or {}).get("wake_ack", True))
                _on_status()
            return
        if kind == "ptt.start":
            def _start() -> None:
                if _ensure_mic_open() and wake.begin_ptt():
                    outbound.put({"type": "voice.session", "state": "listening", "text": "", "focus": True})
                else:
                    outbound.put({"type": "voice.session", "state": "ended", "text": ""})
            threading.Thread(target=_start, name="dracula-voice-ptt", daemon=True).start()
            return
        if kind == "ptt.stop":
            wake.end_ptt()
            return
        if kind in ("ptt.cancel", "kill"):
            wake.cancel_capture()
            speech.stop()
            outbound.put({"type": "voice.session", "state": "ended", "text": ""})
            return
        if kind == "wake.calibrate":
            custom = str(last_settings.get("assistant_name") or "")
            wake_names = _names.WakeNames.from_setting(custom)

            def _cal_done(heard: list[str]) -> None:
                aliases = tuple(wake.aliases or ())
                items = [
                    {
                        "text": t[:120],
                        "recognised": find_wake(t, aliases, wake_names)[0],
                        "alias": " ".join(normalise_phrase(t).split()[:3]),
                    }
                    for t in heard
                ]
                outbound.put({"type": "wake.calibration", "state": "done", "items": items})

            if _ensure_mic_open() and wake.calibrate(_cal_done):
                outbound.put({"type": "wake.calibration", "state": "listening", "items": []})
            else:
                outbound.put({"type": "wake.calibration", "state": "unavailable", "items": []})

    db_file = target_dir / "dracula.db" if data_dir is not None else DB_PATH
    try:
        store = Store(db_file)
        try:
            settings = store.get_settings()
        finally:
            store.close()
        last_settings.update(settings)
        wake_ack_on[0] = bool((settings.get("voice") or {}).get("wake_ack", True))
        _apply_voice_settings(wake, settings)
    except Exception as exc:
        log.warning("voice child could not load initial settings: %s", exc)

    try:
        asyncio.run(
            _voice_ws_loop(
                target_dir,
                outbound,
                wake,
                stop,
                emit_heartbeats=emit_heartbeats,
                on_command=_on_command,
            )
        )
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        with contextlib.suppress(Exception):
            wake.stop()
    return 0
