"""Static configuration: paths, network, provider catalogue, default settings."""

from __future__ import annotations

import os
import re
import shutil
import sqlite3
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

_WARNED_LEGACY_ENV: set[str] = set()


def env_var(suffix: str, default: str | None = None) -> str | None:
    """Read `DRACULA_<suffix>` first, falling back to legacy env with a one-time deprecation warning."""
    new_name = f"DRACULA_{suffix}"
    val = os.environ.get(new_name)
    if val is not None and val != "":
        return val
    old_name = f"JARVIS_{suffix}"  # legacy-migration-shim
    old_val = os.environ.get(old_name)
    if old_val is not None and old_val != "":
        if old_name not in _WARNED_LEGACY_ENV:
            _WARNED_LEGACY_ENV.add(old_name)
            warnings.warn(
                f"{old_name} is deprecated; use {new_name} instead.",
                DeprecationWarning,
                stacklevel=2,
            )
        return old_val
    return default


# DRACULA_ROOT lets self-repair run the test-suite against a copy of the package that lives elsewhere.
ROOT = Path(env_var("ROOT") or Path(__file__).resolve().parents[2])


def load_dotenv(path: Path | None = None) -> int:
    """Populate `os.environ` from a local `.env` file without overwriting existing env vars."""
    target = path or (ROOT / ".env")
    if not target.is_file():
        return 0
    loaded = 0
    for raw in target.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            value = value[1:-1]
        if key and value and key not in os.environ:
            os.environ[key] = value
            loaded += 1
    return loaded


load_dotenv()

DATA_DIR = Path(env_var("DATA_DIR") or (ROOT / "data"))
UI_DIST = ROOT / "ui" / "dist"
DB_PATH = DATA_DIR / "dracula.db"
LOG_PATH = DATA_DIR / "dracula.log"
LEGACY_DB_NAME = "jarvis.db"  # legacy-migration-shim
LEGACY_LOG_NAME = "jarvis.log"  # legacy-migration-shim

HOST = "127.0.0.1"  # loopback only (SEC-2)
PORT = int(env_var("PORT", "47821") or "47821")
DEV = env_var("DEV") == "1"
DEV_ORIGINS = ("http://127.0.0.1:5173", "http://localhost:5173")

KEYRING_SERVICE = "dracula"
LEGACY_KEYRING_SERVICE = "jarvis"  # legacy-migration-shim
PROTOCOL_VERSION = 1

APPROVAL_TIMEOUT_S = 120
TOOL_TIMEOUT_S = 120
HISTORY_WINDOW = 40  # messages replayed to the model per run


@dataclass(frozen=True)
class ProviderSpec:
    id: str
    label: str
    kind: Literal["openai", "anthropic", "gemini_native"]
    base_url: str | None
    local: bool
    needs_key: bool
    default_model: str | None = None
    key_help: str = ""


PROVIDERS: tuple[ProviderSpec, ...] = (
    ProviderSpec("lmstudio", "LM Studio", "openai", "http://127.0.0.1:1234/v1", True, False),
    ProviderSpec("ollama", "Ollama", "openai", "http://127.0.0.1:11434/v1", True, False),
    ProviderSpec(
        "dracula-local", "Dracula Local Model", "openai", "http://127.0.0.1:8080/v1", True, False,
        key_help="Local OpenAI-compatible endpoint (llama.cpp / Ollama / LM Studio)",
    ),
    ProviderSpec(
        "nvidia", "NVIDIA NIM", "openai", "https://integrate.api.nvidia.com/v1", False, True,
        key_help="build.nvidia.com → API key (nvapi-…)",
    ),
    ProviderSpec(
        "anthropic", "Anthropic", "anthropic", None, False, True,
        key_help="console.anthropic.com → API keys",
    ),
    ProviderSpec(
        "openai", "OpenAI", "openai", "https://api.openai.com/v1", False, True,
        key_help="platform.openai.com → API keys",
    ),
    ProviderSpec(
        "gemini", "Google Gemini", "gemini_native",
        "https://generativelanguage.googleapis.com/v1beta", False, True,
        key_help="aistudio.google.com → Get API key",
    ),
    ProviderSpec(
        "openrouter", "OpenRouter", "openai", "https://openrouter.ai/api/v1", False, True,
        key_help="openrouter.ai → Keys",
    ),
    ProviderSpec(
        "groq", "Groq", "openai", "https://api.groq.com/openai/v1", False, True,
        key_help="console.groq.com → API keys",
    ),
)
PROVIDER_BY_ID = {p.id: p for p in PROVIDERS}

PrivacyMode = Literal["local", "hybrid", "cloud"]

DEFAULT_SETTINGS: dict[str, Any] = {
    "onboarding_complete": False,
    "assistant_name": "Dracula",
    "privacy_mode": "hybrid",
    "routing": {
        "mode": "auto",  # auto | manual
        "order": ["anthropic", "openai", "gemini", "nvidia", "openrouter", "groq", "lmstudio", "ollama"],
        "manual_provider": None,
    },
    "models": {},  # provider id -> chosen model id
    "voice": {"speak": False, "auto_send": True, "quiet_ms": 1200,
              "wake_word": True, "wake_sensitivity": 0.5, "wake_keys": "", "ptt_keys": "",
              "wake_ack": True, "wake_reply": "Yes?", "wake_aliases": [],
              # "auto" lets the recogniser detect the language. A specific code ("hi", "mr") is
              # honoured only by a multilingual model; languages.resolve_model swaps an
              # English-only model out rather than loading one that cannot hear the user (T2.1).
              "language": "auto",
              "stt_model": "base.en", "corrections": {}, "trained_at": None,
              "tts_voice": "",  # "" = the first installed male English voice
              "wake_listen": True,  # after the name, keep listening for the whole request
              "listen_window_s": 10, "listen_pause_s": 1.0,
              # Speech engines (see speech.py). "auto" uses a ready cloud key for commands while keeping wake local.
              "stt_engine": "auto", "stt_cloud_model": "", "tts_engine": "system", "tts_cloud_model": "",
              "tts_cloud_voice": ""},  # how long to listen; act sooner after this much quiet
    # Windows: closing the window keeps Dracula running (wake word, hotkeys) behind a notification-area icon.
    "background": {"keep_running": True, "start_at_login": False},
    "max_steps": 25,
    "max_tokens": 120_000,
    "max_wall_s": 180.0,
    "autonomy": "guarded",  # guarded | trusted (see policy.decide)
    "email": {"address": "", "imap_host": "", "imap_port": 993, "smtp_host": "", "smtp_port": 465},
    "response_style": {"name": "default", "instruction": ""},
    "theme": "dracula",
    "persona": "",
    "mcp_servers": {},  # name -> {"command", "args", "env"} or {"url", "headers"}
    "specialists": {},  # engine -> bool override for optional specialist workers
    "custom_providers": {},  # id -> {"label": str, "base_url": str, "needs_key": bool}
    "advanced": {"self_repair": False},  # C2.10: LLM source repair gated off by default
}

NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
RESERVED_SECRETS = frozenset({p.id for p in PROVIDERS} | {"email"})


def custom_specs(settings: dict[str, Any]) -> list[ProviderSpec]:
    """User-defined OpenAI-compatible endpoints (FR-P11)."""
    out = []
    for pid, cfg in (settings.get("custom_providers") or {}).items():
        if not isinstance(cfg, dict) or pid in PROVIDER_BY_ID or not NAME_RE.match(pid):
            continue
        base = str(cfg.get("base_url", ""))
        local = base.startswith(("http://127.0.0.1", "http://localhost", "http://[::1]"))
        out.append(ProviderSpec(pid, str(cfg.get("label") or pid)[:40], "openai", base, local,
                                bool(cfg.get("needs_key", True)), key_help="the key for this endpoint"))
    return out


def all_specs(settings: dict[str, Any]) -> list[ProviderSpec]:
    return [*PROVIDERS, *custom_specs(settings)]


def migrate_legacy_data(data_dir: Path | None = None) -> dict[str, bool]:
    """Copy legacy DB/log (`LEGACY_DB_NAME` / `LEGACY_LOG_NAME`) to `dracula.*` without deleting originals (C1.3)."""
    target = data_dir or DATA_DIR
    migrated = {"db": False, "log": False}
    if not target.is_dir():
        return migrated

    legacy_db = target / LEGACY_DB_NAME
    new_db = target / "dracula.db"
    if legacy_db.is_file() and not new_db.exists():
        tmp_db = target / "dracula.db.tmp"
        src = None
        dst = None
        try:
            src = sqlite3.connect(f"file:{legacy_db.as_posix()}?mode=ro", uri=True)
            rows = src.execute("PRAGMA integrity_check").fetchall()
            if rows == [("ok",)]:
                tmp_db.unlink(missing_ok=True)
                dst = sqlite3.connect(str(tmp_db))
                src.backup(dst)
                dst.close()
                dst = None
                src.close()
                src = None
                os.replace(tmp_db, new_db)
                migrated["db"] = True
        except Exception:
            warnings.warn(f"Skipping migration of {legacy_db}: integrity check or copy failed.", RuntimeWarning, stacklevel=2)
        finally:
            if dst is not None:
                dst.close()
            if src is not None:
                src.close()
            tmp_db.unlink(missing_ok=True)

    legacy_log = target / LEGACY_LOG_NAME
    new_log = target / "dracula.log"
    if legacy_log.is_file() and not new_log.exists():
        try:
            shutil.copy2(legacy_log, new_log)
            migrated["log"] = True
        except OSError:
            pass
    return migrated


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    migrate_legacy_data(DATA_DIR)
