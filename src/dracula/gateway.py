"""FastAPI gateway: loopback WebSocket with token + Origin checks, static HUD, telemetry push (SEC-2)."""

from __future__ import annotations

import asyncio
import hmac
import inspect
import json
import logging
import os
import re
import tempfile
from collections.abc import Callable
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any

import psutil
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError

from . import (
    __version__,
    ack,
    crash,
    doctor,
    host,
    mcp_oauth,
    protocol,
    secrets,
    selfheal,
    speech,
    telemetry,
    tray,
    voice_training,
    workflows,
)
from . import wake as wake_mod
from .agents import AgentManager, PlanManager
from .background_tasks import BackgroundTaskEngine, TaskRunner
from .clipboard import ClipboardHistory
from .config import (
    DATA_DIR,
    DB_PATH,
    DEV,
    DEV_ORIGINS,
    HOST,
    NAME_RE,
    PORT,
    PROTOCOL_VERSION,
    PROVIDER_BY_ID,
    RESERVED_SECRETS,
    UI_DIST,
    ensure_dirs,
)
from .confirmation import ConfirmationGate, UndoStack
from .core import keystate, ptt
from .core.browser import launch as chrome_launch
from .core.browser import profiles as chrome_profiles
from .core.browser import register as chrome_register
from .core.task_supervisor import Backoff, TaskSupervisor, spawn_tracked
from .errors import ToolError
from .file_index import FileIndex
from .mcp_client import McpManager
from .memory import MemoryStore
from .model_ladder import ModelLadder
from .orchestrator import Orchestrator
from .outcome_verify import OutcomeVerifier
from .policy import normalise_web_url
from .protocol import msg
from .providers import Router
from .providers.base import Completion
from .scheduler import Scheduler
from .skills import SkillRegistry
from .store import Store, now_iso
from .timers import TimerManager
from .tools import browser as browser_tools
from .tools import context as tool_context
from .tools.registry import REGISTRY, default_allowlist
from .wake import WakeListener

log = logging.getLogger(__name__)

HOTKEYS = host.HOTKEYS
_SETTINGS_KEYS = {"onboarding_complete", "assistant_name", "privacy_mode", "routing", "models", "voice",
                  "max_steps", "autonomy", "email", "mcp_servers", "custom_providers", "integrations",
                  "theme", "persona", "response_style", "background", "advanced", "specialists"}


def allowed_origins(port: int = PORT) -> set[str]:
    origins = {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}
    if DEV:
        origins.update(DEV_ORIGINS)
    return origins


def allowed_hosts(port: int = PORT) -> set[str]:
    return {f"127.0.0.1:{port}", f"localhost:{port}"}


def _launchable_profiles(roots: list[chrome_profiles.ChromeRoot]) -> list[chrome_profiles.Profile]:
    """Every profile with a folder that exists, from every Chrome installation found."""
    return [p for root in roots for p in chrome_profiles.launchable(root)]


def _choose_profile(root: chrome_profiles.ChromeRoot, wanted: str) -> tuple[chrome_profiles.Profile, bool]:
    """Resolve a profile name/folder for onboarding, using the same rules as the tool.

    A duplicate display name resolves to neither: opening the wrong browser is worse than asking.
    """
    name = (wanted or "").strip()
    if not name:
        chosen, ambiguous = chrome_profiles.resolve_default(root)
        if chosen is None:
            raise ToolError("Chrome has no usable profiles on this machine.")
        return chosen, ambiguous
    by_dir = root.by_directory(name)
    if by_dir is not None:
        if not by_dir.available:
            raise ToolError(f"The Chrome profile “{name}” no longer exists on disk.")
        return by_dir, False
    matches = root.all_named(name)
    if len(matches) == 1:
        return matches[0], False
    if len(matches) > 1:
        folders = ", ".join(p.directory for p in matches)
        raise ToolError(f"There is more than one Chrome profile called “{name}” ({folders}). "
                        "Ask which folder to open.")
    raise ToolError(f"No Chrome profile matches “{name}”.")


def validate_settings_patch(patch: dict[str, Any]) -> dict[str, Any]:
    """Accept only known keys with sane shapes; the HUD is not trusted to write arbitrary settings."""
    clean: dict[str, Any] = {}
    for key, value in patch.items():
        if key not in _SETTINGS_KEYS:
            raise ValueError(f"unknown setting: {key}")
        if key == "specialists":
            if not isinstance(value, dict) or not set(value) <= {"browser_use", "ufo2", "noca"}:
                raise ValueError("invalid specialists settings")
            if not all(isinstance(v, bool) for v in value.values()):
                raise ValueError("specialists values must be true or false")
            clean[key] = dict(value)
        elif key == "privacy_mode":
            if value not in ("local", "hybrid", "cloud"):
                raise ValueError("privacy_mode must be local, hybrid or cloud")
        elif key == "routing":
            if not isinstance(value, dict) or not set(value) <= {"mode", "order", "manual_provider", "daily_token_cap"}:
                raise ValueError("invalid routing settings")
            if "mode" in value and value["mode"] not in ("auto", "manual"):
                raise ValueError("routing.mode must be auto or manual")
            if "order" in value and not (isinstance(value["order"], list)
                                         and all(isinstance(p, str) and NAME_RE.match(p) for p in value["order"])):
                raise ValueError("routing.order contains an unknown provider")
            manual = value.get("manual_provider")
            if manual is not None and not (isinstance(manual, str) and NAME_RE.match(manual)):
                raise ValueError("unknown provider")
            if "daily_token_cap" in value and not (
                isinstance(value["daily_token_cap"], int)
                and not isinstance(value["daily_token_cap"], bool)
                and 0 <= value["daily_token_cap"] <= 100_000_000
            ):
                raise ValueError("routing.daily_token_cap must be 0–100,000,000")
        elif key == "models":
            if not isinstance(value, dict) or not all(
                isinstance(k, str) and NAME_RE.match(k) and (v is None or (isinstance(v, str) and 0 < len(v) <= 200))
                for k, v in value.items()
            ):
                raise ValueError("invalid model selection")
        elif key == "voice":
            if not isinstance(value, dict) or not set(value) <= {"speak", "auto_send", "quiet_ms", "wake_word",
                                                                  "wake_sensitivity", "wake_keys", "ptt_keys",
                                                                  "wake_ack", "wake_reply",
                                                                  "wake_aliases", "stt_model", "corrections",
                                                                  "trained_at", "tts_voice", "wake_listen", "stt_engine",
                                                                  "stt_cloud_model", "tts_engine", "tts_cloud_model",
                                                                  "tts_cloud_voice", "language",
                                                                  "listen_window_s", "listen_pause_s"}:
                raise ValueError("invalid voice settings")
            if "ptt_keys" in value:
                # Parsed here rather than in the listener: a chord that only fails on the key-down path
                # would accept the setting, show it as saved, and then silently never fire.
                from .core import keystate
                text = value["ptt_keys"]
                if not isinstance(text, str) or len(text) > 40:
                    raise ValueError("ptt_keys must be a short key combination such as ctrl+space")
                try:
                    keystate.parse(text)
                except keystate.ChordError as exc:
                    raise ValueError(str(exc)) from exc
            if "language" in value:
                from .core.languages import BY_CODE
                if value["language"] != "auto" and value["language"] not in BY_CODE:
                    raise ValueError(f"voice.language must be 'auto' or one of {', '.join(sorted(BY_CODE))}")
            if "wake_sensitivity" in value and not (isinstance(value["wake_sensitivity"], int | float)
                                                    and 0.1 <= value["wake_sensitivity"] <= 0.85):
                raise ValueError("wake_sensitivity must be 0.1–0.85")
            if "wake_keys" in value and not (isinstance(value["wake_keys"], str)
                                             and re.fullmatch(r"[A-Za-z0-9+ ]{0,40}", value["wake_keys"])):
                raise ValueError("wake_keys must be a key combination such as ctrl+win+space")
            for name in ("stt_engine", "tts_engine"):
                if name in value and not (isinstance(value[name], str) and (value[name] in ("local", "system")
                                                                              or NAME_RE.match(value[name]))):
                    raise ValueError(f"voice.{name} must be an engine id")
            for name in ("stt_cloud_model", "tts_cloud_model", "tts_cloud_voice"):
                if name in value and not (isinstance(value[name], str) and re.fullmatch(r"[\w./:\-]{0,80}", value[name])):
                    raise ValueError(f"voice.{name} must be a short model or voice id")
            for flag in ("wake_word", "wake_ack", "wake_listen"):
                if flag in value and not isinstance(value[flag], bool):
                    raise ValueError(f"voice.{flag} must be true or false")
            if "listen_window_s" in value and not (isinstance(value["listen_window_s"], int | float)
                                                   and 3 <= value["listen_window_s"] <= 30):
                raise ValueError("listen_window_s must be 3–30 seconds")
            if "listen_pause_s" in value and not (isinstance(value["listen_pause_s"], int | float)
                                                  and (value["listen_pause_s"] == 0 or 1 <= value["listen_pause_s"] <= 10)):
                raise ValueError("listen_pause_s must be 0 (use the full time) or 1–10 seconds")
            if "tts_voice" in value and not (isinstance(value["tts_voice"], str)
                                             and re.fullmatch(r"[\w ()\-.,]{0,80}", value["tts_voice"])):
                raise ValueError("invalid voice name")
            # Multilingual models are needed once a non-English language is selected (T2.1), so
            # this is no longer the .en family alone. Matched as a Whisper name rather than against
            # a fixed list, so a model the user has already downloaded is not rejected.
            if "stt_model" in value and not (isinstance(value["stt_model"], str)
                                             and re.fullmatch(r"(tiny|base|small|medium|large)(\.en)?(-v\d+)?",
                                                              value["stt_model"])):
                raise ValueError("unknown speech model")
            if "corrections" in value and not (isinstance(value["corrections"], dict) and len(value["corrections"]) <= 150
                                               and all(isinstance(k, str) and isinstance(v, str)
                                                       and re.fullmatch(r"[a-z']{2,30}", k) and re.fullmatch(r"[a-z']{2,30}", v)
                                                       for k, v in value["corrections"].items())):
                raise ValueError("corrections must map lowercase words to lowercase words")
            if "trained_at" in value and not (value["trained_at"] is None or isinstance(value["trained_at"], str)):
                raise ValueError("invalid trained_at")
            if "wake_reply" in value and not (isinstance(value["wake_reply"], str)
                                              and re.fullmatch(r"[\w ,.!?'-]{0,60}", value["wake_reply"])):
                raise ValueError("wake_reply must be a short phrase")
            if "wake_aliases" in value and not (isinstance(value["wake_aliases"], list) and len(value["wake_aliases"]) <= 12
                                                and all(isinstance(a, str) and re.fullmatch(r"[a-z']+( [a-z']+){0,2}", a)
                                                        and 3 <= len(a) <= 40 for a in value["wake_aliases"])):
                raise ValueError("wake_aliases must be up to 12 short lowercase phrases")
            if "quiet_ms" in value and not (isinstance(value["quiet_ms"], int) and 400 <= value["quiet_ms"] <= 5000):
                raise ValueError("quiet_ms must be 400–5000")
            for flag in ("speak", "auto_send"):
                if flag in value and not isinstance(value[flag], bool):
                    raise ValueError(f"voice.{flag} must be true or false")
        elif key == "autonomy":
            if value not in ("guarded", "trusted"):
                raise ValueError("autonomy must be guarded or trusted")
        elif key == "email":
            if not isinstance(value, dict) or not set(value) <= {"address", "imap_host", "imap_port", "smtp_host", "smtp_port"}:
                raise ValueError("invalid email settings")
            for field in ("address", "imap_host", "smtp_host"):
                if field in value and not (isinstance(value[field], str) and len(value[field]) <= 200
                                           and not any(c.isspace() for c in value[field])):
                    raise ValueError(f"email.{field} is not valid")
            for field in ("imap_port", "smtp_port"):
                if field in value and not (isinstance(value[field], int) and 1 <= value[field] <= 65535):
                    raise ValueError(f"email.{field} must be a port number")
        elif key == "mcp_servers":
            if not isinstance(value, dict) or len(value) > 20:
                raise ValueError("invalid MCP server list")
            for name, cfg in value.items():
                if cfg is None:
                    continue  # null removes a server
                if not (isinstance(name, str) and name.isidentifier() and len(name) <= 32):
                    raise ValueError("MCP server names must be short identifiers (letters, digits, underscore)")
                if not isinstance(cfg, dict) or not (("command" in cfg) ^ ("url" in cfg)):
                    raise ValueError(f"MCP server {name} needs either a command or a url")
                if "url" in cfg and not (isinstance(cfg["url"], str) and cfg["url"].startswith(("http://", "https://"))):
                    raise ValueError(f"MCP server {name}: url must be http(s)")
                for bag in ("headers", "env"):
                    extra = cfg.get(bag, {})
                    if not (isinstance(extra, dict) and len(extra) <= 20 and all(
                            isinstance(k, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]{0,63}", k)
                            and isinstance(v, str) and len(v) <= 2000 and "\n" not in v and "\r" not in v
                            for k, v in extra.items())):
                        raise ValueError(f"MCP server {name}: invalid {bag}")
                if "command" in cfg and not (isinstance(cfg["command"], str) and cfg["command"].strip()
                                             and isinstance(cfg.get("args", []), list)
                                             and all(isinstance(a, str) for a in cfg.get("args", []))
                                             and isinstance(cfg.get("env", {}), dict)):
                    raise ValueError(f"MCP server {name}: invalid command definition")
        elif key == "custom_providers":
            if not isinstance(value, dict) or len(value) > 20:
                raise ValueError("invalid custom provider list")
            for pid, cfg in value.items():
                if cfg is None:
                    continue
                if not (isinstance(pid, str) and NAME_RE.match(pid)) or pid in PROVIDER_BY_ID or pid in RESERVED_SECRETS:
                    raise ValueError("provider ids use lowercase letters, digits and underscore, and must not reuse a built-in name")
                if not isinstance(cfg, dict) or not set(cfg) <= {"label", "base_url", "needs_key"}:
                    raise ValueError(f"custom provider {pid}: invalid definition")
                base = cfg.get("base_url")
                if not (isinstance(base, str) and normalise_web_url(base) and len(base) <= 300):
                    raise ValueError(f"custom provider {pid}: base URL must be a plain http(s) address")
        elif key == "integrations":
            if not isinstance(value, dict) or not set(value) <= {"homeassistant", "telegram", "file_index", "clipboard",
                                                                   "screen_history"}:
                raise ValueError("invalid integrations settings")
        elif key == "background":
            if not isinstance(value, dict) or not set(value) <= {"keep_running", "start_at_login"} or not all(
                    isinstance(v, bool) for v in value.values()):
                raise ValueError("background settings must be true or false")
        elif key == "max_steps":
            if not (isinstance(value, int) and 1 <= value <= 40):
                raise ValueError("max_steps must be 1–40")
        elif key == "theme":
            if value not in ("dracula", "ion", "holographic", "sovereign"):
                raise ValueError("theme must be dracula, ion, holographic or sovereign")
        elif key == "onboarding_complete":
            if not isinstance(value, bool):
                raise ValueError("onboarding_complete must be true or false")
        elif key == "assistant_name":
            if not isinstance(value, str) or not 1 <= len(value.strip()) <= 40:
                raise ValueError("assistant_name must be 1–40 characters")
        elif key == "persona":
            if not isinstance(value, str) or len(value) > 2000:
                raise ValueError("persona must be a string under 2000 chars")
        elif key == "response_style":
            if not isinstance(value, dict) or not set(value) <= {"name", "instruction"}:
                raise ValueError("invalid response_style")
        elif key == "advanced":
            if not isinstance(value, dict) or not set(value) <= {"self_repair"} or not all(
                isinstance(v, bool) for v in value.values()
            ):
                raise ValueError("invalid advanced settings")
        clean[key] = value
    return clean


class _HudFiles(StaticFiles):
    """index.html must never be cached, or a rebuilt HUD keeps loading the previous hashed assets."""

    async def get_response(self, path: str, scope: Any) -> Any:
        response = await super().get_response(path, scope)
        if response.headers.get("content-type", "").startswith("text/html"):
            response.headers["Cache-Control"] = "no-store"
        return response


class Hub:
    """Owns the long-lived services and the set of authenticated HUD connections."""

    def __init__(self, token: str, store: Store | None = None, router: Router | None = None,
                 window_control: Callable[[str], None] | None = None,
                 faults: selfheal.FaultLog | None = None,
                 port: int = PORT) -> None:
        ensure_dirs()
        self.token = token
        self.port = int(port)
        self.store = store or Store(DB_PATH)
        self.router = router or Router(
            self.store.get_settings, bench_store=lambda patch: self.store.kv("model_bench", patch))
        self.router.on_change = self.refresh_providers
        self.orchestrator = Orchestrator(self.store, self.router, self.broadcast)
        tool_context.bind_settings(self.store.get_settings)
        tool_context._hub = self  # type: ignore[attr-defined]

        self.memory = MemoryStore(DATA_DIR / "memory.db")
        self.scheduler = Scheduler(DATA_DIR / "scheduler.db")
        self.file_index = FileIndex(DATA_DIR / "file_index.db")
        self.clipboard = ClipboardHistory(DATA_DIR / "clipboard.db")
        self.skills = SkillRegistry(DATA_DIR / "skills")
        self.agents = AgentManager()
        self.plans = PlanManager()
        self.timers = TimerManager(DATA_DIR / "reminders.db", on_fire=self._on_timer_fire)

        # Mark-LVII systems
        self.bg_engine = BackgroundTaskEngine(DATA_DIR / "bg_tasks.db")
        self.bg_runner = TaskRunner(self.bg_engine, on_update=self._on_bg_update)
        self.bg_runner.register_runner(workflows.WORKFLOW_GOAL, workflows.run_task)
        self.undo_stack = UndoStack()
        self.confirm_gate = ConfirmationGate()
        self.ladder = ModelLadder()
        self.verifier = OutcomeVerifier()

        self.ha = None
        self.telegram = None

        # T5.2: the bridge the browser extension's native host connects to. Created in start(), so
        # constructing a Hub in a test never binds a port. None until then, which every browser tool
        # reads as "no browser connected" rather than an error.
        self.browser_bridge: Any = None
        # T5.4: the extension-to-profile pairing store. The Hub serves the nonce page and redeems
        # what the extension sends back; `pairing_profile` is the profile this core opened the page
        # in, and is the only thing a nonce can ever be redeemed against.
        from .core.browser.pairing import Coordinator, PairingStore
        self.pairing = Coordinator(
            PairingStore(DATA_DIR / "pairings.json"), port=self.port)
        self.pairing_profile: str | None = None
        # T5.5: what onboarding can honestly show. `extension_connected` mirrors the bridge's
        # live port and `extension_version` is whatever the extension last said in `hello`.
        self.extension_connected = False
        self.extension_version = ""

        self.mcp = McpManager()
        self.mcp.on_change = self.broadcast_integrations
        self._trainer: voice_training.Trainer | None = None
        self._speak_reply = False  # the request in flight was spoken, so its answer should be spoken too
        self._reply_text = ""
        # The language this reply is in, decided from the utterance (T2.4). It selects the voice,
        # so a Hindi answer is not read aloud by the English voice. "en" until a run says otherwise.
        self._reply_language = "en"
        self._ui_speaks = False
        # T4.1: what the voice is doing, so the orb can show it. The level itself comes from the
        # audio actually playing (`speech.set_play_observer`), never from a timer.
        self._speaking = False
        self._wake_ack: tuple[bool, str, str] = (True, "Yes?", "")
        self._dictation_keys = ""
        self._ptt_keys = ""  # the chord, canonicalised, or "" when push-to-talk is off
        self._ptt: ptt.KeyStatePoller | None = None
        self._ptt_warned = False  # whether the "cannot read key state here" note has already been logged
        self._voice_settings: dict[str, Any] = {}
        self._user_messages = 0  # how many requests have arrived (to tell whether the dictation app delivered one)
        self.summon: Callable[[], None] | None = None  # set by the entry point: brings the window forward
        self.wake = WakeListener(self._on_wake, lambda: self.call_soon(self.broadcast_integrations))
        self.wake.on_level = self._on_level
        self.window_control = window_control
        self.can_background = False  # set by the entry point once the notification-area icon is up
        self.on_shutdown: Callable[[], None] | None = None
        # A hub given its own store (tests) must not write faults into the real data folder.
        self.faults = faults or selfheal.FaultLog(None if store is None else Path(tempfile.mkdtemp()) / "faults.json")
        self.faults.on_change = lambda: self.call_soon(self.broadcast_selfheal)
        self.healer = selfheal.Healer(self.faults, self._ask_model)
        self._fault_handler = selfheal.FaultHandler(self.faults)
        self.clients: set[WebSocket] = set()
        self.voice_clients: set[WebSocket] = set()
        self._external_wake_status: dict[str, Any] | None = None
        self.loop: asyncio.AbstractEventLoop | None = None
        self.tasks = TaskSupervisor(
            on_fault=lambda name, exc: self.faults.record(type(exc).__name__, f"[{name}] {exc}", "", source="task")
        )
        self.degraded_modes: list[str] = []
        self._startup_notices: list[str] = []
        # T4.4: an in-process observer of every server message, so the orb window sees what the HUD
        # sees without opening a second WebSocket. Called on the event loop, before any client is
        # sent to, and never allowed to break a broadcast - an orb is a viewer, not a dependency.
        self.on_message: Callable[[dict[str, Any]], None] | None = None

    async def start(self) -> None:
        self.loop = asyncio.get_running_loop()
        crash.install_loop_exception_handler(self.loop, self.faults, source="core")
        # Every spoken word - cloud voice, the Windows voice - reaches the device through
        # `speech.play`, so this is the single place to watch for it (T4.1).
        speech.set_play_observer(self._on_play)
        self.tasks.spawn("telemetry", self._telemetry_loop, restart=Backoff())
        self.tasks.spawn("probe", self._probe_loop, restart=Backoff())
        self.tasks.spawn("heal", self._heal_loop, restart=Backoff())
        logging.getLogger().addHandler(self._fault_handler)
        settings = await asyncio.to_thread(self.store.get_settings)
        if getattr(self.store, "recovered_from_backup", False):
            self._startup_notices.append(self.store.recovery_detail)
        interrupted = await asyncio.to_thread(self.store.reconcile_interrupted_runs)
        if interrupted:
            last = interrupted[-1]
            what = str(last.get("summary") or last.get("tool") or "a task")
            self._startup_notices.append(f"I was interrupted while doing {what}; I did not retry it.")
        try:
            boot = await asyncio.to_thread(doctor.boot_check)
            self.degraded_modes = list(boot.get("degraded_modes") or [])
        except Exception:
            self.degraded_modes = []
        await self.mcp.sync(settings.get("mcp_servers") or {})
        self._apply_wake(settings)

        await self._start_browser_bridge()

        self.clipboard.start()
        self.healer.register_service(
            selfheal.ServiceWatchdog(
                "Clipboard monitor",
                is_failed=lambda: (
                    not self.clipboard.is_alive(),
                    "clipboard thread stopped",
                ) if self.clipboard._running else (False, ""),
                restart=lambda: (self.clipboard.stop(), self.clipboard.start()),
                heartbeat=lambda: self.clipboard.last_heartbeat,
                stall_after_s=30.0,
            )
        )
        self.timers.start()
        self.tasks.spawn("scheduler", self.scheduler.run_loop, restart=Backoff())
        self.tasks.spawn("bg_runner", self.bg_runner.run_loop, restart=Backoff())
        self._init_routines()
        self._register_agent_runner()
        self._init_integrations(settings)
        for note in self._startup_notices:
            await self.broadcast(msg("notice", level="warn", message=note))

    async def _start_browser_bridge(self) -> None:
        """Open the port the extension's native host connects to, and route what arrives.

        A failure is logged and swallowed. A browser integration that cannot start must not stop
        Dracula answering questions; the tools then say "no browser connected", which is the same
        sentence a closed browser gives and true in both cases.
        """
        from .core.browser.bridge import Bridge, token_path_for

        try:
            bridge = Bridge(self._on_extension_message, token_path_for(DATA_DIR))
            await bridge.start()
        except OSError as exc:
            log.warning("the browser bridge could not start: %s", exc)
            return
        self.browser_bridge = bridge
        tool_context.set_browser_bridge(bridge)

    async def _on_extension_message(self, message: dict[str, Any]) -> None:
        """What the extension says unasked: `hello`, and its own errors.

        `hello` is how the core learns which extension version is live. A worker-level `error` is the
        extension reporting on itself - a payload it could not send, a tab that vanished - and belongs
        in the log rather than in the chat.
        """
        if str(message.get("type") or "") == "hello":
            log.info("browser extension connected, version %s", message.get("version"))
            self.extension_connected = True
            self.extension_version = str(message.get("version") or "")
            await self.broadcast_integrations()
            return
        if str(message.get("type") or "") == "pair":
            # The page never names a profile. It returns only the nonce, and the profile is the
            # one this core recorded when it opened the page in a particular profile.
            profile = self.pairing_profile
            nonce = str(message.get("nonce") or "")
            if not profile:
                log.warning("a pairing nonce arrived with no pairing in progress")
                return
            outcome = self.pairing.redeem(nonce, profile=profile)
            if outcome.get("ok"):
                log.info("paired Chrome profile %s to the extension", profile)
                self.pairing_profile = None
            else:
                log.warning("pairing nonce refused: %s", outcome.get("reason"))
            return
        if message.get("reason") == "core_not_running":
            return  # the host's own explanation; it has already logged this on its side
        log.warning("the browser extension reported: %s", json.dumps(message, default=str)[:300])

    def _register_agent_runner(self) -> None:
        from collections.abc import Awaitable

        from .agents import AgentTask

        async def _default_runner(task: AgentTask, report: Callable[[str, float], Awaitable[None]]) -> Any:
            await report("Starting sub-agent...", 0.1)
            try:
                result = await self.orchestrator.run_headless(task.goal)
                await report("Completed", 1.0)
                await self.broadcast(msg("agent.update", task_id=task.id, status="done",
                                         result=str(result)[:500]))
                return result
            except Exception as exc:
                await self.broadcast(msg("agent.update", task_id=task.id, status="failed",
                                         error=str(exc)[:300]))
                raise

        self.agents.register_runner("default", _default_runner)

    def _init_routines(self) -> None:
        from .routines import RoutineEngine
        self.routines = RoutineEngine(
            self.scheduler,
            run_model_fn=self.orchestrator.run_headless,
            broadcast_fn=self.broadcast,
        )
        self.routines.register_handlers()
        self.routines.register(workflows.ROUTINE_TYPE, self._run_scheduled_reconciliation)

    async def _run_scheduled_reconciliation(self, payload: dict[str, Any]) -> dict[str, str]:
        run_id = await asyncio.to_thread(workflows.enqueue_scheduled, self.bg_engine, payload)
        return {"run_id": run_id, "summary": f"Queued reconciliation {run_id}."}

    def _on_timer_fire(self, kind: str, message: str) -> None:
        if self.loop and self.loop.is_running():
            asyncio.run_coroutine_threadsafe(
                self.broadcast(msg("notice", level="info", message=f"[{kind}] {message}")),
                self.loop,
            )

    async def _on_bg_update(self, task_id: str, task: dict[str, Any]) -> None:
        await self.broadcast(msg("bg_task.update", task_id=task_id, status=task.get("status"),
                                  progress=task.get("progress", 0), name=task.get("name", "")))

    def _init_integrations(self, settings: dict[str, Any]) -> None:
        integrations = settings.get("integrations") or {}
        ha_cfg = integrations.get("homeassistant") or {}
        if ha_cfg.get("url") and ha_cfg.get("token"):
            try:
                from .homeassistant import HomeAssistant
                self.ha = HomeAssistant(ha_cfg["url"], ha_cfg["token"])
            except Exception:
                log.warning("Home Assistant init failed", exc_info=True)
        tg_cfg = integrations.get("telegram") or {}
        if tg_cfg.get("token"):
            try:
                from .telegram_bot import TelegramBot
                allowed = tg_cfg.get("allowed_users", [])
                self.telegram = TelegramBot(tg_cfg["token"], allowed, self._on_telegram)
                self._telegram_start_task = spawn_tracked(self.telegram.start(), name="telegram:start")
            except Exception:
                log.warning("Telegram bot init failed", exc_info=True)

    async def _on_telegram(self, text: str, chat_id: str) -> str:
        reply_parts: list[str] = []
        done_event = asyncio.Event()
        capture_id = id(done_event)

        self._telegram_captures = getattr(self, "_telegram_captures", {})
        self._telegram_captures[capture_id] = (reply_parts, done_event)

        _original_broadcast = Hub.broadcast

        async def _intercept_broadcast(hub_self: Any, message: dict[str, Any]) -> None:
            for cap_id, (parts, evt) in list(getattr(hub_self, "_telegram_captures", {}).items()):
                kind = message.get("type")
                if kind == "assistant.delta":
                    parts.append(str(message.get("text", "")))
                elif kind in ("assistant.done", "error"):
                    if kind == "error":
                        parts.append(f"Error: {message.get('message', 'unknown')}")
                    evt.set()
            await _original_broadcast(hub_self, message)

        self.broadcast = lambda message: _intercept_broadcast(self, message)  # type: ignore[assignment]
        try:
            await self.orchestrator.submit(text)
            await asyncio.wait_for(done_event.wait(), timeout=120)
        except TimeoutError:
            reply_parts.append("(timed out)")
        finally:
            self._telegram_captures.pop(capture_id, None)
            if not self._telegram_captures:
                self.broadcast = _original_broadcast.__get__(self, Hub)  # type: ignore[assignment]
        return "".join(reply_parts) or "Done."

    async def stop(self) -> None:
        await self.orchestrator.cancel("Dracula is shutting down.")
        logging.getLogger().removeHandler(self._fault_handler)
        self.clipboard.stop()
        self.timers.close()
        if self.telegram:
            await self.telegram.stop()
        await self.tasks.cancel_all(timeout=3.0)
        await self.bg_runner.stop()
        self.bg_engine.close()
        self.scheduler.close()
        await asyncio.to_thread(self.wake.stop)
        await self.mcp.aclose()
        await browser_tools.shutdown()
        if self.browser_bridge is not None:
            await self.browser_bridge.stop()
            self.browser_bridge = None
            tool_context.set_browser_bridge(None)
        await self.router.aclose()
        if getattr(tool_context, "_hub", None) is self:
            tool_context.bind_settings(tool_context.default_settings)
            tool_context._hub = None  # type: ignore[attr-defined]
        self.store.close()

    def _track_reply(self, message: dict[str, Any]) -> None:
        """Speak the answer to a request that was made by voice (once, when the final turn completes)."""
        kind = message.get("type")
        if kind == "state" and message.get("state") not in (None, "speaking", "idle"):
            # A run has taken the machine back (T4.1): whatever was being said is no longer the
            # newest fact about the agent, so a finishing clip must not restore `speaking` over it.
            self._speaking = False
        if kind == "assistant.start":
            self._reply_text = ""
        elif kind == "assistant.delta":
            self._reply_text += str(message.get("text", ""))
        elif kind == "assistant.done":
            # T2.4: the orchestrator decided which language this reply is in. Record it before
            # speaking, so the voice that reads the words is the voice for that language.
            self._reply_language = str(message.get("reply_language") or "en")
            if self._speak_reply and not message.get("cancelled") and not message.get("has_tools"):
                self._speak_reply = False
                plain = re.sub(r"[*_`#>]+", "", self._reply_text).strip()
                if plain and not self._ui_speaks:  # the HUD speaks every reply itself when that setting is on
                    self._say(plain[:700])
        elif kind == "error" or (kind == "approval.request" and self._speak_reply):
            if kind == "error":
                self._speak_reply = False
            else:
                self._say("I need your approval to continue.")

    async def broadcast(self, message: dict[str, Any]) -> None:
        self._track_reply(message)
        # T4.4: the orb window is an in-process viewer rather than a second WebSocket client. It is
        # told about every message *before* the early return below, so the orb keeps working when no
        # HUD tab is open - which is the normal case for a background assistant. A failure here is
        # logged and swallowed: an orb that cannot draw must not stop the assistant answering.
        if self.on_message is not None:
            try:
                self.on_message(message)
            except Exception:
                log.debug("the orb observer failed", exc_info=True)
        if not self.clients and not (self.voice_clients and message.get("type") == "settings"):
            return
        data = json.dumps(message, default=str, ensure_ascii=False)
        for ws in list(self.clients):
            try:
                await ws.send_text(data)
            except (WebSocketDisconnect, RuntimeError, OSError):
                self.clients.discard(ws)
        if message.get("type") == "settings" and self.voice_clients:
            for ws in list(self.voice_clients):
                try:
                    await ws.send_text(data)
                except (WebSocketDisconnect, RuntimeError, OSError):
                    self.voice_clients.discard(ws)

    async def _send_voice_cmd(self, payload: dict[str, Any]) -> bool:
        """Send a control command (`ptt.start`, `ptt.stop`, `kill`, `wake.calibrate`) to connected voice workers."""
        if not self.voice_clients:
            return False
        data = json.dumps(payload, default=str, ensure_ascii=False)
        sent = False
        for ws in list(self.voice_clients):
            try:
                await ws.send_text(data)
                sent = True
            except (WebSocketDisconnect, RuntimeError, OSError):
                self.voice_clients.discard(ws)
        return sent

    async def trigger_kill(self, reason: str = "Stopped by kill switch.") -> bool:
        """Stop speech playback, abort voice capture, cancel active runs, and reset orb/HUD state."""
        speech.stop()
        self._speak_reply = False
        with suppress(Exception):
            self.wake.cancel_capture()
        if self.voice_clients:
            await self._send_voice_cmd({"type": "kill"})
        cancelled = await self.orchestrator.cancel(reason)
        await self.broadcast(msg("speech.level", level=0.0))
        await self.broadcast(msg("voice.session", state="ended", text=""))
        if not cancelled:
            if self.orchestrator.state != "idle":
                await self.orchestrator._set_state("idle")
            await self.broadcast(msg("notice", level="warn", message=reason))
        return cancelled

    def call_soon(self, coro_fn: Callable[[], Any]) -> None:
        """Schedule a coroutine (or run a synchronous callback safely) from another thread."""
        if self.loop and self.loop.is_running():
            def _dispatch() -> None:
                res = coro_fn()
                if inspect.isawaitable(res):
                    self.tasks.spawn_once("call_soon", res)

            self.loop.call_soon_threadsafe(_dispatch)

    async def _telemetry_loop(self) -> None:
        await asyncio.to_thread(telemetry.sample)  # prime CPU and network deltas
        while True:
            self.tasks.heartbeat("telemetry")
            await asyncio.sleep(1.0)
            if self.clients:
                try:
                    sample = await asyncio.to_thread(telemetry.sample)
                    sample["wake"] = self.wake.live()
                    await self.broadcast(msg("telemetry", **sample))
                except Exception:
                    log.exception("telemetry sample failed")

    async def _probe_loop(self) -> None:
        while True:
            self.tasks.heartbeat("probe")
            try:
                await self.refresh_providers()
            except Exception:
                log.exception("provider probe tick failed")
            await asyncio.sleep(30.0)

    async def refresh_providers(self, retest: bool = False) -> None:
        statuses = await self.router.probe(retest=retest)
        await self.broadcast(msg("providers", providers=[s.to_json() for s in statuses]))

    async def broadcast_selfheal(self) -> None:
        await self.broadcast(msg("selfheal", **self.faults.snapshot()))

    async def _ask_model(self, system: str, user: str) -> str:
        """One plain question to the best available model (used by self-repair). No tools are offered."""
        text = ""
        async for event in self.router.stream(system, [{"role": "user", "content": user}], [], "smart"):
            if isinstance(event, Completion):
                text = event.text or text
        return text

    async def _heal_loop(self) -> None:
        """Recovery: restart services that have stopped. Code is never changed from here."""
        while True:
            self.tasks.heartbeat("heal")
            await asyncio.sleep(5.0)
            try:
                settings = await asyncio.to_thread(self.store.get_settings)
                wanted = bool((settings.get("voice") or {}).get("wake_word"))
                failed = wanted and self.wake.state == "error" and "microphone" not in self.wake.error.lower()
                await asyncio.to_thread(self.healer.recover, "Wake word listener", failed,
                                        lambda s=settings: self._apply_wake(s), self.wake.error)
                await asyncio.to_thread(self.healer.recover_all)
            except Exception:
                log.debug("heal loop tick failed", exc_info=True)

    async def set_wake_word(self, enabled: bool) -> None:
        """Turn the wake word on or off from outside the HUD (the notification-area menu)."""
        settings = await asyncio.to_thread(
            self.store.update_settings, validate_settings_patch({"voice": {"wake_word": enabled}}))
        self._apply_wake(settings)
        await self.broadcast(msg("settings", settings=settings))
        await self.broadcast_integrations()

    def background_status(self) -> tuple[str, bool]:
        """One line on what the microphone is doing, and whether the wake word is on. Any thread."""
        voice = getattr(self, "_voice_settings", {}).get("voice") or {}
        if not voice.get("wake_word"):
            return "Wake word off · microphone not in use", False
        if self.wake.state == "listening":
            return "Microphone on · listening for the wake word", True
        if self.wake.state == "error":
            return "Wake word is on but the microphone is not working", True
        return "Wake word starting", True

    def _apply_wake(self, settings: dict[str, Any]) -> None:
        voice = settings.get("voice") or {}
        aliases = list(voice.get("wake_aliases") or [])
        custom_name = settings.get("assistant_name") or ""
        if custom_name and custom_name not in ("Dracula", "J.A.R.V.I.S"):
            aliases.insert(0, custom_name.replace(".", "").strip())
        self._wake_ack = (bool(voice.get("wake_ack", True)), str(voice.get("wake_reply", "Yes?")),
                          str(voice.get("tts_voice") or ""))
        self._ui_speaks = bool(voice.get("speak"))
        self._dictation_keys = str(voice.get("wake_keys") or "").strip()
        self._apply_ptt(str(voice.get("ptt_keys") or "").strip())
        self.wake.capture_enabled = bool(voice.get("wake_listen", True)) or bool(self._dictation_keys)
        self._voice_settings = settings
        self.wake.wake_word_on = bool(voice.get("wake_word"))
        if os.environ.get("DRACULA_VOICE_EXTERNAL") == "1" or os.environ.get("PYTEST_CURRENT_TEST"):
            return
        self.wake.apply(bool(voice.get("wake_word")), float(voice.get("wake_sensitivity", 0.5)),
                        aliases, str(voice.get("stt_model") or "base.en"),
                        voice.get("corrections") or {},
                        language=str(voice.get("language") or "auto"),
                        wake_name=custom_name)
        # With push-to-talk bound, the microphone has to be running even when the wake word is off -
        # the recording comes from the wake listener's stream (a second stream on the same device
        # fails on Windows). `wake_word_on` decides whether ordinary speech may still wake Dracula.
        self.wake.wake_word_on = bool(voice.get("wake_word"))
        if self._ptt_keys:
            self.wake.apply(True, float(voice.get("wake_sensitivity", 0.5)), aliases,
                            str(voice.get("stt_model") or "base.en"), voice.get("corrections") or {},
                            language=str(voice.get("language") or "auto"), wake_name=custom_name)
        raw_engine = str(voice.get("stt_engine") or "auto")
        engine = speech.resolve_stt_engine(raw_engine, settings)
        if engine != "local" and settings.get("privacy_mode") != "local":
            model = str(voice.get("stt_cloud_model") or "") if raw_engine == engine else ""
            self.wake.request_stt = lambda pcm, _eng=engine, _mod=model: speech.transcribe(
                pcm, _eng, settings, _mod, vad=self.wake.vad
            )
        else:
            self.wake.request_stt = None
        self.wake.listen_window = float(voice.get("listen_window_s", 10))
        self.wake.listen_pause = float(voice.get("listen_pause_s", 1.0))

    def _apply_ptt(self, chord: str) -> None:
        """Start, retune or stop the push-to-talk key poller. Called on every settings change.

        Stopping before comparing is deliberate: the chord cannot be changed on a running poller,
        and a stale poller would keep firing on the old keys after the setting showed a new one.
        """
        from .core import ptt

        wanted = chord
        if wanted:
            try:
                keys = keystate.parse(wanted)
            except keystate.ChordError:
                log.warning("push-to-talk chord %r is not valid; it will not be used", wanted)
                wanted = ""
            else:
                wanted = keystate.describe(keys)
        if not keystate.available():
            if wanted and not self._ptt_warned:
                self._ptt_warned = True
                log.info("push-to-talk needs Windows for key state; the chord is saved but inactive")
            wanted = ""  # saved, but nothing to start: the platform cannot report key state
        if wanted == self._ptt_keys and (self._ptt is None or self._ptt.is_alive()):
            return
        if self._ptt is not None:
            self._ptt.stop()
            self._ptt = None
        self._ptt_keys = wanted
        if not wanted:
            return
        poller = ptt.KeyStatePoller(keystate.parse(wanted), self._on_ptt)
        try:
            poller.start()
        except Exception:
            log.exception("push-to-talk could not start")
            return
        self._ptt = poller
        log.info("push-to-talk bound to %s", wanted)

    def _on_ptt(self, transition: ptt.Transition) -> None:
        """Key pressed or released. Runs on the poller thread, so it only ever schedules work."""
        if self.wake.state != "listening" and not self.voice_clients and transition.action == "started":
            # Nothing to record from. Say so once rather than leaving the user holding a key in silence.
            log.info("push-to-talk pressed, but the microphone is not running yet")
            return
        if transition.action == "started":
            if self.voice_clients:
                self.call_soon(lambda: self._send_voice_cmd({"type": "ptt.start"}))
            elif not self.wake.begin_ptt():
                return
            self.call_soon(lambda: self.broadcast(msg("voice.session", state="listening", text="")))
            if self.summon:
                self.summon()
            self.call_soon(lambda: self.broadcast(msg("ui.focus", reason="ptt", text="")))
            return
        if transition.action == "too_short":
            if self.voice_clients:
                self.call_soon(lambda: self._send_voice_cmd({"type": "ptt.stop"}))
            else:
                self.wake.cancel_ptt()
            return
        if self.voice_clients:
            self.call_soon(lambda: self._send_voice_cmd({"type": "ptt.stop"}))
        else:
            self.wake.end_ptt()

    def _say(self, text: str) -> None:
        """Speak with the chosen voice engine; the Windows voice is the fallback.

        `_reply_language` is the language the run decided its answer is in (T2.4), carried on
        `assistant.done`. Without it the voice comes from Settings alone, so a Hindi answer
        written for a Hindi question would be read aloud by the English voice.
        """
        speech.say(text, getattr(self, "_voice_settings", {}),
                   lambda: ack.speak(text, self._wake_ack[2]), reply_language=self._reply_language)

    async def _finish_dictation(self, heard: str) -> None:
        """Stop the dictation app, then make sure the request arrives even if that app delivered nothing."""
        before = self._user_messages
        await self._after_wake(delay=0.0)  # the same shortcut ends hands-free dictation; the app then types the text
        await self.broadcast(msg("voice.session", state="ended", text=""))
        await asyncio.sleep(5.0)
        if heard and self._user_messages == before and not self.orchestrator.busy:
            log.info("the dictation app delivered nothing; using Dracula's own transcript")
            await self.broadcast(msg("voice.session", state="final", text=heard[:2000]))

    def _on_wake(self, score: float, text: str, stage: str) -> None:
        """Runs on a listener thread. Stages are documented on wake.WakeHandler."""
        ack_on, reply, voice = getattr(self, "_wake_ack", (True, "Yes?", ""))
        listening_mode = self.wake.capture_enabled
        if stage == "ptt":
            # Push-to-talk: the user already held a key, so there is no name to acknowledge and the
            # whole recording is the request. Handled before the dictation-app branch below, which
            # treats a spoken request as text for another application to type.
            if not text:
                return
            self._speak_reply = True
            self.call_soon(lambda: self.broadcast(msg("voice.session", state="final", text=text[:2000])))
            self.call_soon(lambda: self.orchestrator.submit(text[:2000]))
            return
        if stage == "early":
            if ack_on:
                ack.chime()  # immediate: the user knows they were heard before they finish speaking
            if listening_mode:
                window = self.wake.listen_window
                self.call_soon(lambda: self.broadcast(msg("voice.session", state="listening", text="", window_s=window)))
            if self._dictation_keys:
                self.call_soon(self._after_wake)  # start the dictation app (Wispr Flow hands-free)
            return
        if stage == "partial":
            self.call_soon(lambda: self.broadcast(msg("voice.session", state="listening", text=text[:400])))
            return
        if self._dictation_keys and stage in ("ended", "final"):
            self._speak_reply = bool(text)
            self.call_soon(lambda: self._finish_dictation(text))
            return
        if stage == "ended":
            self.call_soon(lambda: self.broadcast(msg("voice.session", state="ended", text="")))
            return
        if text:
            # The whole request has been heard: hand it to the agent, and answer aloud when it is done.
            self._speak_reply = True
            self.call_soon(lambda: self.broadcast(msg("voice.session", state="final", text=text[:2000])))
            self.call_soon(lambda: self.orchestrator.submit(text[:2000]))
            return
        if ack_on:
            ack.speak(reply, voice)  # listening mode is off: acknowledge the name by voice

    def _on_level(self, level: float) -> None:
        self.call_soon(lambda: self.broadcast(msg("voice.level", level=round(level, 3))))

    def _on_play(self, active: bool, level: float) -> None:
        """The playback thread reporting what the voice is doing (T4.1). Runs off the event loop.

        `active` is True for each level while the clip plays, then False once it has stopped. The
        level is the reply's own envelope, so the orb moves with the words rather than to a wave
        this code invented.

        A run in flight keeps the state it set: `thinking` or `acting` is a fact about the agent, and
        a spoken sentence in the middle of it - "I need your approval to continue" - does not change
        that. The level is still sent, because the orb can show sound without being told the agent
        changed state.
        """
        rounded = round(level, 3)
        if active:
            self.call_soon(lambda: self.broadcast(msg("speech.level", level=rounded)))
            if not self._speaking and not self.orchestrator.busy:
                self._speaking = True
                self.call_soon(lambda: self.broadcast(msg("state", state="speaking", detail="")))
            return
        self.call_soon(lambda: self.broadcast(msg("speech.level", level=0.0)))
        if self._speaking:
            self._speaking = False
            self.call_soon(lambda: self.broadcast(msg("state", state="idle", detail="")))

    async def _after_wake(self, delay: float = 0.45) -> None:
        """Press the user's dictation shortcut (Wispr Flow hands-free): once to start, once more to finish."""
        keys = self._dictation_keys
        if not keys:
            return
        from .tools import computer

        await asyncio.sleep(delay)  # let the window come forward and the command bar take focus
        try:
            await computer.ui_hotkey(computer.HotkeyArgs(keys=keys))
        except Exception as exc:
            log.warning("could not press the dictation shortcut: %s", exc)

    # -- voice training ---------------------------------------------------------------------------------

    def _training_state(self, state: str, **extra: Any) -> dict[str, Any]:
        t = self._trainer
        return msg("voice.training", state=state, index=t.index if t else 0, total=len(voice_training.PASSAGE),
                   sentence=t.sentence() if t else "", **extra)

    async def _voice_train(self, ws: WebSocket, action: str) -> None:
        if action == "start":
            if self._trainer is not None:
                return
            self._trainer = voice_training.Trainer()
            if not self.wake.set_training(self._training_utterance):
                self._trainer = None
                await ws.send_text(json.dumps(msg("voice.training", state="unavailable", index=0, total=0, sentence="")))
                return
            await self.broadcast(self._training_state("reading"))
        elif action == "skip" and self._trainer is not None:
            self._trainer.skip()
            await self._training_advance({})
        elif action == "cancel" and self._trainer is not None:
            self.wake.set_training(None)
            self._trainer = None
            await self.broadcast(msg("voice.training", state="cancelled", index=0, total=0, sentence=""))

    def _training_utterance(self, pcm: Any, text: str) -> None:
        """Runs on the transcriber thread for each utterance while a training run is reading."""
        trainer = self._trainer
        if trainer is None or trainer.finished:
            return
        verdict = trainer.offer(pcm, text)
        self.call_soon(lambda: self._training_advance(verdict))

    async def _training_advance(self, verdict: dict[str, Any]) -> None:
        trainer = self._trainer
        if trainer is None:
            return
        if not trainer.finished:
            await self.broadcast(self._training_state("reading", heard=verdict.get("heard", ""),
                                                      note=verdict.get("note", ""), accepted=verdict.get("accepted", True)))
            return
        self.wake.set_training(None)
        await self.broadcast(self._training_state("evaluating", heard=verdict.get("heard", "")))
        try:
            result = await asyncio.to_thread(self._training_finish, trainer)
        except Exception:
            log.exception("voice training evaluation failed")
            self._trainer = None
            await self.broadcast(msg("voice.training", state="failed", index=0, total=0, sentence=""))
            return
        self._trainer = None
        settings = await asyncio.to_thread(self.store.get_settings)
        voice = settings["voice"]
        aliases = list(dict.fromkeys([*voice.get("wake_aliases", []), *result["aliases"]]))[:12]
        merged = {**voice.get("corrections", {}), **result["corrections"]}
        patch = {"voice": {"wake_aliases": aliases, "corrections": dict(list(merged.items())[:150]),
                           "stt_model": result["model"], "trained_at": now_iso()}}
        settings = await asyncio.to_thread(self.store.update_settings, validate_settings_patch(patch))
        self._apply_wake(settings)
        await self.broadcast(msg("settings", settings=settings))
        await self.broadcast(msg("voice.training", state="done", index=len(voice_training.PASSAGE),
                                 total=len(voice_training.PASSAGE), sentence="", result=result))

    def _training_finish(self, trainer: voice_training.Trainer) -> dict[str, Any]:
        """Score the run, learn from it, and try the larger model on the same audio. Blocking."""
        if not trainer.heard:
            return {"sentences": 0, "skipped": len(trainer.skipped), "model": self.wake.model_name, "models": [],
                    "aliases": [], "corrections": {}, "before": 0.0, "after": 0.0}
        current = self.wake.model_name
        scores: dict[str, float] = {}
        transcripts: dict[str, list[str]] = {current: trainer.heard}
        scores[current], _ = trainer.score(trainer.heard)
        other = next((m for m in voice_training.MODELS if m != current), None)
        free_gb = psutil.virtual_memory().available / 1073741824
        if other and free_gb >= 3.0 and (scores[current] < 0.97 or current != "base.en"):
            try:
                model = wake_mod.load_stt(other)  # downloads once (small.en is about 480 MB)
                transcripts[other] = [wake_mod.transcribe(model, pcm) for pcm in trainer.audio]
                scores[other], _ = trainer.score(transcripts[other])
                del model
            except Exception as exc:
                log.warning("could not evaluate %s: %s", other, exc)
        # Prefer the smaller, faster model unless the larger one is clearly better for this voice.
        best = current
        for name, value in scores.items():
            margin = 0.03 if voice_training.MODELS.index(name) > voice_training.MODELS.index(best) else -0.03
            if value > scores[best] + margin:
                best = name
        before, alignments = trainer.score(transcripts[best])
        aliases, corrections = voice_training.learn(alignments)
        after, _ = trainer.score(transcripts[best], corrections)
        names = sum(1 for s in trainer.kept_sentences() for w in voice_training.words(s) if w == "dracula")
        heard_names = sum(1 for t in transcripts[best] if wake_mod.find_wake(t, tuple(aliases))[0])
        return {"sentences": len(trainer.heard), "skipped": len(trainer.skipped), "model": best,
                "models": [{"name": n, "accuracy": round(v, 3)} for n, v in scores.items()],
                "aliases": aliases, "corrections": corrections, "before": round(before, 3), "after": round(after, 3),
                "name_sentences": sum(1 for s in trainer.kept_sentences() if "dracula" in s.lower()),
                "name_recognised": heard_names, "name_total": names}

    async def integrations(self) -> dict[str, Any]:
        settings = await asyncio.to_thread(self.store.get_settings)
        mail = settings.get("email") or {}
        return {
            "email": {"configured": bool(mail.get("address") and mail.get("imap_host") and mail.get("smtp_host")),
                      "has_password": await asyncio.to_thread(secrets.has_key, "email")},
            "mcp": self.mcp.status(),
            # Only what the model is actually offered (T0.5). `registered` shows the
            # full tree so the difference is visible rather than silently dropped.
            "tool_count": len(default_allowlist()),
            "tool_count_registered": len(REGISTRY),
            "tools": [
                {"name": t.name, "description": t.description, "tier": int(t.tier),
                 "module": (t.handler.__module__ or "").rsplit(".", 1)[-1].replace("_tools", "").replace("_", " ")}
                for t in sorted(REGISTRY.values(), key=lambda t: t.name)
                if t.name in default_allowlist()
            ],
            "wake": self._external_wake_status or self.wake.status(),
            "voices": await asyncio.to_thread(ack.list_voices),
            "default_voice": await asyncio.to_thread(ack.default_voice),
            "vault": sorted((await asyncio.to_thread(self.store.kv, "vault")).keys()),
            "speech": await asyncio.to_thread(speech.catalogue, settings),
            "browser": await self.browser_status(),
            "specialists": await self.specialists_status(),
        }

    async def specialists_status(self) -> dict[str, Any]:
        """Availability of optional isolated specialist workers (Browser Use, UFO², NOCA)."""
        from .core.integrations import BrowserUseAdapter, NocaAdapter, UFO2Adapter

        bu = BrowserUseAdapter()
        ufo = UFO2Adapter()
        noca = NocaAdapter()
        bu_installed = bu.worker_python.is_file()
        ufo_installed = host.IS_WINDOWS and ufo.worker_python.is_file()
        bu_health = await bu.health_check() if bu_installed else {
            "available": False, "engine": "browser_use", "detail": "Not installed",
        }
        ufo_health = await ufo.health_check() if ufo_installed else {
            "available": False, "engine": "ufo2",
            "detail": "Not installed" if host.IS_WINDOWS else "Windows-only",
        }
        noca_health = await noca.health_check() if host.IS_WINDOWS else {
            "available": False, "engine": "noca", "detail": "Windows-only",
        }
        return {
            "browser_use": {"installed": bu_installed, **bu_health},
            "ufo2": {"installed": ufo_installed, **ufo_health},
            "noca": {"installed": bool(noca_health.get("available")), **noca_health},
        }

    async def browser_status(self) -> dict[str, Any]:
        """The live browser-extension state onboarding and `doctor` both read.

        One source of truth, so the HUD's "connected" and doctor's "not set up" can never
        disagree about the same machine.
        """
        host = await asyncio.to_thread(chrome_register.status)
        roots = await asyncio.to_thread(chrome_profiles.find_roots)
        profiles = [
            {"directory": p.directory, "name": p.name, "label": p.label}
            for p in _launchable_profiles(roots)
        ]
        paired = self.pairing._store.mapping()
        paired_profiles = [
            {"directory": directory, "paired_at": row.get("paired_at", "")}
            for directory, row in sorted(paired.items())
        ]
        return {
            "extension": {
                "state": "connected" if self.extension_connected else "disconnected",
                "version": self.extension_version,
            },
            "host": host,
            "profiles": profiles,
            "paired": {
                "state": "paired" if paired_profiles else "unpaired",
                "profiles": paired_profiles,
            },
            "pairing_in_progress": self.pairing_profile is not None,
        }

    async def start_pairing(self, wanted: str = "") -> dict[str, Any]:
        """Mint a nonce and open its page in the profile the user chose.

        The profile the page is opened in is the core's own record; the nonce proves the extension
        that reads it is the one in that profile.
        """
        roots = await asyncio.to_thread(chrome_profiles.find_roots)
        if not roots:
            return {"ok": False, "reason": "no_chrome", "detail": "Chrome profiles could not be found."}
        try:
            chosen, _ambiguous = _choose_profile(roots[0], wanted)
        except ToolError as exc:
            return {"ok": False, "reason": "profile", "detail": str(exc)}
        pending = await asyncio.to_thread(self.pairing._store.mint, profile=chosen.directory)
        self.pairing_profile = chosen.directory
        url = self.pairing.url_for(pending)
        try:
            await asyncio.to_thread(
                lambda: chrome_launch.launch(chrome_launch.build_plan(chosen.directory, url)))
        except (FileNotFoundError, ValueError) as exc:
            self.pairing_profile = None
            return {"ok": False, "reason": "launch", "detail": str(exc)}
        return {"ok": True, "profile": chosen.directory, "label": chosen.label, "url": url}

    async def verify_extension(self) -> dict[str, Any]:
        """Ask the extension to prove the whole path works, rather than reading a flag."""
        if self.browser_bridge is None or not self.browser_bridge.connected:
            return {"ok": False, "reason": "not_connected",
                    "detail": "The extension is not connected. Load it in Chrome, then try again."}
        result = await self.browser_bridge.request(
            {"command": "ping", "scope": {"domains": ["*"], "effects": ["read"]}})
        if result.get("ok"):
            self.extension_connected = True
            await self.broadcast_integrations()
        return result

    async def open_site_permission(self, url: str, wanted: str = "") -> dict[str, Any]:
        """Open a site in the chosen profile so the user can click the toolbar icon to grant it.

        `chrome.permissions.request` only works from a user gesture in the extension itself, so the
        core cannot grant a site silently - it can only put the user on the page with the right
        instruction.
        """
        target = normalise_web_url(url)
        if target is None:
            return {"ok": False, "reason": "url", "detail": "Only http(s) URLs can be opened."}
        roots = await asyncio.to_thread(chrome_profiles.find_roots)
        if not roots:
            return {"ok": False, "reason": "no_chrome", "detail": "Chrome profiles could not be found."}
        try:
            chosen, _ambiguous = _choose_profile(roots[0], wanted)
        except ToolError as exc:
            return {"ok": False, "reason": "profile", "detail": str(exc)}
        try:
            await asyncio.to_thread(
                lambda: chrome_launch.launch(chrome_launch.build_plan(chosen.directory, target)))
        except (FileNotFoundError, ValueError) as exc:
            return {"ok": False, "reason": "launch", "detail": str(exc)}
        return {"ok": True, "profile": chosen.directory, "url": target}

    async def broadcast_integrations(self) -> None:
        await self.broadcast(msg("integrations", **await self.integrations()))

    async def ready_payload(self) -> dict[str, Any]:
        shell_managed = os.environ.get("DRACULA_SHELL_MANAGED") == "1"
        return msg(
            "ready", v=PROTOCOL_VERSION, version=__version__, state=self.orchestrator.state,
            settings=await asyncio.to_thread(self.store.get_settings),
            providers=[s.to_json() for s in self.router.statuses()],
            history=await self.orchestrator.history_payload(),
            approvals=self.orchestrator.pending_approvals(),
            hotkeys=HOTKEYS, busy=self.orchestrator.busy,
            has_window=self.window_control is not None or shell_managed,
            can_background=self.can_background or (shell_managed and tray.AVAILABLE),
            integrations=await self.integrations(),
        )

    # -- message dispatch -----------------------------------------------------------------------

    async def _run_center(self, ws: WebSocket, request: protocol.RunCenter) -> None:
        detail = None
        result = None
        error = None
        try:
            if request.action == "cancel":
                if not await self.bg_runner.cancel(request.id):
                    raise ValueError("This run can no longer be cancelled.")
            else:
                detail, result = await asyncio.to_thread(
                    workflows.handle_request, request, self.bg_engine, self.store, self.scheduler
                )
        except (ValueError, OSError) as exc:
            error = str(exc)
        tasks = await asyncio.to_thread(self.bg_engine.list_tasks)
        saved = await asyncio.to_thread(self.store.kv, workflows.SAVED_KEY)
        schedules = await asyncio.to_thread(self.scheduler.list_routines, workflows.ROUTINE_TYPE)
        await ws.send_json(msg("runs.page", tasks=tasks, saved=list(saved.values()), schedules=schedules,
                               detail=detail, result=result, error=error, poll=request.poll))

    async def handle(self, ws: WebSocket, m: Any) -> None:
        orch = self.orchestrator
        match m:
            case protocol.UserMessage():
                self._user_messages += 1
                await orch.submit(m.text.strip())
            case protocol.RunCancel():
                await self.trigger_kill("Stopped by kill switch.")
            case protocol.ApprovalRespond():
                if not orch.resolve_approval(m.approval_id, m.decision, m.remember):
                    await ws.send_text(json.dumps(msg("error", message="That approval has already been resolved.",
                                                      code="stale_approval")))
            case protocol.RunCenter():
                await self._run_center(ws, m)
            case protocol.ConversationNew():
                await orch.new_conversation()
            case protocol.SettingsSet():
                try:
                    patch = validate_settings_patch(m.patch)
                except ValueError as exc:
                    await ws.send_text(json.dumps(msg("error", message=f"Setting rejected: {exc}", code="settings")))
                    return
                if "start_at_login" in (patch.get("background") or {}):
                    try:
                        await asyncio.to_thread(tray.set_start_at_login, patch["background"]["start_at_login"])
                    except OSError as exc:
                        await ws.send_text(json.dumps(msg(
                            "error", message=f"Could not change the sign-in entry: {exc}", code="settings")))
                        return
                settings = await asyncio.to_thread(self.store.update_settings, patch)
                await self.broadcast(msg("settings", settings=settings))
                if {"privacy_mode", "routing", "models"} & patch.keys():
                    await self.refresh_providers()
                if "mcp_servers" in patch:
                    # A null value removes a server; drop those keys so they do not linger in storage.
                    servers = {k: v for k, v in (settings.get("mcp_servers") or {}).items() if v}
                    if servers != settings.get("mcp_servers"):
                        await asyncio.to_thread(self.store.replace_setting, "mcp_servers", servers)
                        await self.broadcast(msg("settings", settings=await asyncio.to_thread(self.store.get_settings)))
                    await self.mcp.sync(servers)
                if "custom_providers" in patch:
                    kept = {k: v for k, v in (settings.get("custom_providers") or {}).items() if v}
                    if kept != settings.get("custom_providers"):
                        await asyncio.to_thread(self.store.replace_setting, "custom_providers", kept)
                        await self.broadcast(msg("settings", settings=await asyncio.to_thread(self.store.get_settings)))
                    await self.refresh_providers()
                if "voice" in patch:
                    self._apply_wake(settings)
                if {"mcp_servers", "email", "voice"} & patch.keys():
                    await self.broadcast_integrations()
            case protocol.SecretSet():
                try:
                    await asyncio.to_thread(secrets.set_key, m.provider, m.value)
                except ValueError as exc:
                    await ws.send_text(json.dumps(msg("error", message=f"Key not saved: {exc}", code="secret")))
                    return
                except Exception as exc:
                    log.warning("keyring write failed: %s", type(exc).__name__)
                    await ws.send_text(json.dumps(msg("error", message=f"{host.KEYSTORE_NAME[0].upper()}{host.KEYSTORE_NAME[1:]} refused the key.",
                                                      code="secret")))
                    return
                await self.broadcast(msg("notice", level="info",
                                         message=("Key saved." if m.value.strip() else "Key removed.")))
                settings = await asyncio.to_thread(self.store.get_settings)
                is_provider = m.provider in PROVIDER_BY_ID or m.provider in (settings.get("custom_providers") or {})
                if m.provider != "email" and not is_provider:
                    # A free-form key for MCP servers and other integrations: track its name (never its value).
                    await asyncio.to_thread(self.store.kv_set_item, "vault", m.provider, bool(m.value.strip()))
                if is_provider:
                    await self.refresh_providers()
                else:
                    await self.broadcast_integrations()
            case protocol.ProvidersRefresh():
                await self.refresh_providers(retest=m.retest)
            case protocol.AuditQuery():
                items, more = await asyncio.to_thread(
                    self.store.query_audit, limit=m.limit, before_id=m.before_id, tool=m.tool, min_tier=m.min_tier)
                await ws.send_text(json.dumps(msg("audit.page", items=items, has_more=more,
                                                  append=m.before_id is not None), default=str))
            case protocol.VoicePreview():
                settings = await asyncio.to_thread(self.store.get_settings)
                chosen = m.voice or str(settings["voice"].get("tts_voice") or "")
                speech.say("Good day. I am Dracula, at your service.", settings if not m.voice else {},
                           lambda: ack.speak("Good day. I am Dracula, at your service.", chosen))
            case protocol.VoiceTrain():
                await self._voice_train(ws, m.action)
            case protocol.WakeCalibrate():
                if self.voice_clients:
                    await self._send_voice_cmd({"type": "wake.calibrate"})
                else:
                    def done(heard: list[str]) -> None:
                        aliases = tuple(self.wake.aliases or ())
                        items = [{"text": t[:120], "recognised": wake_mod.find_wake(t, aliases)[0],
                                  "alias": " ".join(wake_mod.normalise_phrase(t).split()[:3])} for t in heard]
                        self.call_soon(lambda: self.broadcast(msg("wake.calibration", state="done", items=items)))

                    if self.wake.calibrate(done):
                        await self.broadcast(msg("wake.calibration", state="listening", items=[]))
                    else:
                        await ws.send_text(json.dumps(msg("wake.calibration", state="unavailable", items=[])))
            case protocol.ClientError():
                self.faults.record("DisplayError", m.message, m.stack, source="display")
            case protocol.SelfHeal():
                if m.action in ("propose", "apply"):
                    cfg = await asyncio.to_thread(self.store.get_settings)
                    if not bool((cfg.get("advanced") or {}).get("self_repair", False)):
                        self.faults.update(
                            m.fault_id,
                            note="LLM self-repair is disabled by default (DEC-017). "
                                 "Use automatic service recovery or enable advanced.self_repair.",
                        )
                        await ws.send_text(json.dumps(msg("selfheal", **self.faults.snapshot())))
                        return
                if m.action == "propose":
                    # Diagnosis takes a while (a model call, then the test-suite on a copy): run it in the background.
                    self._propose_task = spawn_tracked(self.healer.propose(m.fault_id), name=f"selfheal:{m.fault_id}")
                elif m.action == "apply":
                    await asyncio.to_thread(self.healer.apply, m.fault_id)  # reached only from the user's button
                elif m.action == "rollback":
                    await asyncio.to_thread(self.healer.rollback, m.fault_id)
                elif m.action == "dismiss":
                    self.healer.dismiss(m.fault_id)
                await ws.send_text(json.dumps(msg("selfheal", **self.faults.snapshot())))
            case protocol.BrowserOnboarding():
                if m.action == "pair":
                    result = await self.start_pairing(m.profile)
                elif m.action == "verify":
                    result = await self.verify_extension()
                else:
                    result = await self.open_site_permission(m.url, m.profile)
                await ws.send_text(json.dumps(msg(
                    "browser.onboarding", action=m.action, **result)))
            case protocol.WindowControl():
                if self.window_control:
                    await asyncio.to_thread(self.window_control, m.action)
                else:
                    await self.broadcast(msg("ui.focus", reason=f"window.{m.action}"))


def create_app(hub: Hub, port: int = PORT) -> FastAPI:
    hub.port = int(port)
    hub.pairing._port = int(port)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        await hub.start()
        yield
        await hub.stop()

    app = FastAPI(title="Dracula core", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

    if DEV:
        app.add_middleware(CORSMiddleware, allow_origins=sorted(DEV_ORIGINS),
                           allow_methods=["GET"], allow_headers=["Authorization"])

    @app.get("/api/health")
    async def health() -> JSONResponse:
        sup_root = Path(hub.store._path).parent if getattr(hub.store, "_path", None) else DATA_DIR
        sup_file = sup_root / "supervisor.json"
        sup_state: dict[str, Any] | None = None
        if sup_file.is_file():
            try:
                sup_state = json.loads(sup_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                sup_state = None
        return JSONResponse({
            "ok": True,
            "version": __version__,
            "tasks": hub.tasks.snapshot(),
            "degraded_modes": hub.degraded_modes,
            "safe_mode": bool(
                hub.healer.safe_mode_requested or (sup_state and sup_state.get("safe_mode"))
            ),
            "supervisor": sup_state,
            "circuits": hub.router.circuit_states(),
            "token_budget": hub.router.budget_snapshot(),
        })

    @app.post("/api/control/{action}")
    async def control_trigger(action: str, request: Request) -> JSONResponse:
        """Loopback-only authenticated CLI trigger (used on Wayland where global hotkeys are absent)."""
        host_hdr = request.headers.get("host", "")
        auth = request.headers.get("authorization", "")
        if host_hdr not in allowed_hosts(port) or not hmac.compare_digest(
            auth.encode(), f"Bearer {hub.token}".encode(),
        ):
            return JSONResponse({"error": "forbidden"}, status_code=403)
        if action == "ptt-start":
            if hub.voice_clients:
                started = await hub._send_voice_cmd({"type": "ptt.start"})
            else:
                started = hub.wake.begin_ptt()
            if started and hub.summon:
                hub.summon()
            if started:
                await hub.broadcast(msg("ui.focus", reason="ptt"))
            return JSONResponse({"ok": True, "action": action, "active": started})
        if action == "ptt-stop":
            if hub.voice_clients:
                await hub._send_voice_cmd({"type": "ptt.stop"})
            else:
                hub.wake.end_ptt()
            return JSONResponse({"ok": True, "action": action})
        if action == "kill":
            cancelled = await hub.trigger_kill("Stopped by kill switch.")
            return JSONResponse({"ok": True, "action": action, "cancelled": cancelled})
        if action == "summon":
            sup_root = Path(hub.store._path).parent if getattr(hub.store, "_path", None) else DATA_DIR
            try:
                sup_root.mkdir(parents=True, exist_ok=True)
                (sup_root / "summon_shell.flag").write_text("1", encoding="utf-8")
            except OSError:
                pass
            if hub.summon:
                hub.summon()
            await hub.broadcast(msg("ui.focus", reason="summon"))
            return JSONResponse({"ok": True, "action": action})
        if action == "shutdown":
            sup_root = Path(hub.store._path).parent if getattr(hub.store, "_path", None) else DATA_DIR

            def _do_shutdown() -> None:
                try:
                    sup_root.mkdir(parents=True, exist_ok=True)
                    (sup_root / "shutdown.flag").write_text("1", encoding="utf-8")
                except OSError:
                    pass
                if hub.on_shutdown:
                    hub.on_shutdown()

            try:
                sup_root.mkdir(parents=True, exist_ok=True)
                asyncio.get_running_loop().call_later(0.05, _do_shutdown)
            except OSError as exc:
                return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)
            return JSONResponse({"ok": True, "action": action})
        if action == "exit-safe-mode":
            sup_root = Path(hub.store._path).parent if getattr(hub.store, "_path", None) else DATA_DIR
            try:
                sup_root.mkdir(parents=True, exist_ok=True)
                (sup_root / "exit_safe_mode.flag").write_text("1", encoding="utf-8")
            except OSError as exc:
                return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)
            return JSONResponse({"ok": True, "action": action})
        return JSONResponse({"error": f"unknown control action {action!r}"}, status_code=404)

    @app.get("/api/runs/{task_id}/workbook")
    async def run_workbook(task_id: str, request: Request) -> Response:
        host = request.headers.get("host", "")
        auth = request.headers.get("authorization", "")
        if host not in allowed_hosts(port) or not hmac.compare_digest(
            auth.encode(), f"Bearer {hub.token}".encode(),
        ):
            return Response(status_code=403)
        if not re.fullmatch(r"[a-f0-9]{16}|[a-f0-9]{32}", task_id):
            return Response(status_code=404)
        workbook = await asyncio.to_thread(hub.bg_engine.get_workbook, task_id)
        if workbook is None:
            return Response(status_code=404)
        return Response(workbook, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                                 "Content-Disposition": f'attachment; filename="reconciliation-{task_id}.xlsx"'})

    @app.get("/pair/{nonce}")
    async def pairing_page(nonce: str, request: Request) -> HTMLResponse:
        """Serve the one-time pairing page to the Chrome profile the core opened it in.

        The nonce is the capability: it is in the URL path only because the core put it there,
        and it is good for one redemption. A page carrying a nonce the core did not mint gets a
        404 rather than a page. The host check keeps a rebound hostname from reading anything.
        """
        if request.headers.get("host", "") not in allowed_hosts(port):
            return HTMLResponse("Not allowed.", status_code=403)
        page = hub.pairing.page(nonce)
        if page is None:
            return HTMLResponse("This pairing link is not active.", status_code=404)
        return HTMLResponse(
            page,
            headers={"Cache-Control": "no-store",
                     "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'"},
        )

    @app.get("/api/pair")
    async def pair(request: Request) -> JSONResponse:
        """Return the WebSocket token for mobile pairing. Loopback only."""
        host = request.headers.get("host", "")
        if host not in allowed_hosts(port):
            return JSONResponse({"error": "forbidden"}, status_code=403)
        return JSONResponse({"token": hub.token, "version": __version__, "ws": f"ws://127.0.0.1:{port}/ws"})

    @app.get(mcp_oauth.CALLBACK_PATH)
    async def mcp_sign_in_done(request: Request) -> HTMLResponse:
        """Where the browser lands after the user approves a connector. Loopback only; one-time state required."""
        if request.headers.get("host", "") not in allowed_hosts(port):
            return HTMLResponse("Not allowed.", status_code=403)
        q = request.query_params
        state, code, error = q.get("state", "")[:512], q.get("code", "")[:4096], q.get("error", "")[:120]
        if error:
            ok = False
            hub.mcp.sign_ins.fail(state, error)
        else:
            ok = hub.mcp.sign_ins.complete(state, code, q.get("iss"))
        title = "Signed in" if ok else "Sign-in did not complete"
        body = ("You can close this tab and return to Dracula." if ok
                else "Dracula was not waiting for this sign-in, or it was refused. Remove the connector in Dracula and add it again.")
        page = (f"<!doctype html><meta charset=utf-8><title>Dracula</title><body style='font:16px system-ui;background:#050505;"
                f"color:#ededed;display:grid;place-items:center;height:100vh;margin:0'><div><h1>{title}</h1><p>{body}</p></div>")
        return HTMLResponse(page, status_code=200 if ok else 400,
                            headers={"Cache-Control": "no-store", "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'"})

    @app.websocket("/ws/voice")
    async def ws_voice_worker(ws: WebSocket) -> None:
        """Authenticated loopback worker channel for the isolated voice process (R1.3 / R2.2)."""
        origin = ws.headers.get("origin")
        host = ws.headers.get("host", "")
        if host not in allowed_hosts(port) or (origin is not None and origin not in allowed_origins(port)):
            await ws.close(code=4403)
            return
        await ws.accept()
        try:
            first = protocol.client_adapter.validate_json(await asyncio.wait_for(ws.receive_text(), timeout=5))
            if not isinstance(first, protocol.Hello) or not hmac.compare_digest(first.token, hub.token):
                raise ValueError("bad hello")
        except (TimeoutError, ValidationError, ValueError, WebSocketDisconnect):
            with suppress(RuntimeError):
                await ws.close(code=4401)
            return
        hub.voice_clients.add(ws)
        try:
            await ws.send_text(json.dumps(msg("settings", settings=hub.store.get_settings()), default=str))
            while True:
                raw = await ws.receive_text()
                if len(raw) > 50_000:
                    continue
                payload = json.loads(raw)
                if not isinstance(payload, dict):
                    continue
                kind = payload.get("type")
                if kind == "voice.level":
                    lvl = max(0.0, min(1.0, float(payload.get("level") or 0.0)))
                    await hub.broadcast(msg("voice.level", level=round(lvl, 3)))
                elif kind == "voice.session":
                    state_val = str(payload.get("state") or "")
                    if state_val in {"listening", "final", "ended"}:
                        text_val = str(payload.get("text") or "")[:2000]
                        extra = {"window_s": float(payload["window_s"])} if "window_s" in payload else {}
                        if payload.get("focus"):
                            if hub.summon:
                                hub.summon()
                            await hub.broadcast(msg("ui.focus", reason="wake", text=""))
                        if state_val == "final" and text_val:
                            hub._speak_reply = True
                        await hub.broadcast(msg("voice.session", state=state_val, text=text_val, **extra))
                elif kind == "wake.status":
                    st = payload.get("status")
                    if isinstance(st, dict):
                        hub._external_wake_status = dict(st)
                        hub.tasks.spawn_once("voice_integrations", hub.broadcast_integrations())
                elif kind == "wake.calibration":
                    cal_state = str(payload.get("state") or "")
                    if cal_state in {"listening", "done", "unavailable"}:
                        await hub.broadcast(
                            msg("wake.calibration", state=cal_state, items=list(payload.get("items") or []))
                        )
                elif kind == "user.message":
                    text_val = str(payload.get("text") or "").strip()
                    if text_val:
                        hub._speak_reply = True
                        hub.tasks.spawn_once("voice_command", hub.orchestrator.submit(text_val[:2000]))
        except WebSocketDisconnect:
            pass
        finally:
            hub.voice_clients.discard(ws)
            if not hub.voice_clients:
                hub._external_wake_status = None

    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket) -> None:
        # Browsers always send Origin on WebSocket handshakes, so a hostile page is rejected here even
        # before the token check; the Host check defeats DNS rebinding.
        origin = ws.headers.get("origin")
        host = ws.headers.get("host", "")
        if host not in allowed_hosts(port) or (origin is not None and origin not in allowed_origins(port)):
            await ws.close(code=4403)
            return
        await ws.accept()
        try:
            first = protocol.client_adapter.validate_json(await asyncio.wait_for(ws.receive_text(), timeout=5))
            if not isinstance(first, protocol.Hello) or not hmac.compare_digest(first.token, hub.token):
                raise ValueError("bad hello")
        except (TimeoutError, ValidationError, ValueError, WebSocketDisconnect):
            with suppress(RuntimeError):
                await ws.close(code=4401)
            return

        try:
            await ws.send_text(json.dumps(await hub.ready_payload(), default=str))
            hub.clients.add(ws)
            _msg_times: list[float] = []
            _MAX_MSG_PER_MIN = 60
            import time as _time
            while True:
                raw = await ws.receive_text()
                now_t = _time.monotonic()
                _msg_times = [t for t in _msg_times if now_t - t < 60]
                if len(_msg_times) >= _MAX_MSG_PER_MIN:
                    await ws.send_text(json.dumps(msg("error", message="Rate limit exceeded.", code="rate_limit")))
                    continue
                _msg_times.append(now_t)
                if len(raw) > 100_000:
                    await ws.send_text(json.dumps(msg("error", message="Message too large.", code="protocol")))
                    continue
                try:
                    parsed = protocol.client_adapter.validate_json(raw)
                except ValidationError:
                    await ws.send_text(json.dumps(msg("error", message="Malformed message.", code="protocol")))
                    continue
                try:
                    await hub.handle(ws, parsed)
                except Exception:
                    log.exception("handler failed for %s", getattr(parsed, "type", "?"))
                    await ws.send_text(json.dumps(msg("error", message="Dracula could not process that.",
                                                      code="internal")))
        except WebSocketDisconnect:
            pass
        finally:
            hub.clients.discard(ws)

    if UI_DIST.is_dir():
        app.mount("/", _HudFiles(directory=UI_DIST, html=True), name="ui")
    else:
        @app.get("/")
        async def no_ui() -> PlainTextResponse:
            return PlainTextResponse("HUD not built. Run: npm --prefix ui install && npm --prefix ui run build",
                                     status_code=503)

    return app


__all__ = ["HOST", "Hub", "create_app"]
