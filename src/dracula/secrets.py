"""API keys live in Windows Credential Manager via keyring (SEC-5, FR-P10)."""

from __future__ import annotations

import base64
import getpass
import hashlib
import json
import logging
import os
import platform
import re
from pathlib import Path
from typing import Literal

import keyring
from cryptography.fernet import Fernet, InvalidToken
from keyring.errors import KeyringError, PasswordDeleteError

from .config import DATA_DIR, KEYRING_SERVICE, LEGACY_KEYRING_SERVICE, NAME_RE, env_var
from .core.atomic import atomic_write_bytes

log = logging.getLogger(__name__)


def _vault_paths(data_dir: Path | None = None) -> tuple[Path, Path]:
    root = data_dir or DATA_DIR
    return root / "vault.enc", root / ".vault_salt"


def _machine_material() -> bytes:
    """Stable machine/user binding material plus optional `DRACULA_VAULT_PASSPHRASE` (C3.10)."""
    parts: list[str] = [
        platform.node(),
        platform.machine(),
        getpass.getuser(),
        os.environ.get("DRACULA_VAULT_PASSPHRASE") or "",
    ]
    mid = Path("/etc/machine-id")
    if mid.is_file():
        try:
            parts.append(mid.read_text(encoding="utf-8", errors="ignore").strip())
        except OSError:
            pass
    return "|".join(parts).encode("utf-8")


def _vault_fernet(data_dir: Path | None = None, *, create_salt: bool = False) -> Fernet | None:
    _enc_path, salt_path = _vault_paths(data_dir)
    if not salt_path.is_file():
        if not create_salt:
            return None
        salt = os.urandom(16)
        salt_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_bytes(salt_path, salt)
        try:
            os.chmod(salt_path, 0o600)
        except OSError:
            pass
    else:
        salt = salt_path.read_bytes()
    derived = hashlib.pbkdf2_hmac("sha256", _machine_material(), salt, 200_000, dklen=32)
    return Fernet(base64.urlsafe_b64encode(derived))


def _vault_read_all(data_dir: Path | None = None) -> dict[str, str]:
    enc_path, _ = _vault_paths(data_dir)
    if not enc_path.is_file():
        return {}
    fernet = _vault_fernet(data_dir, create_salt=False)
    if fernet is None:
        return {}
    try:
        raw = fernet.decrypt(enc_path.read_bytes())
        data = json.loads(raw.decode("utf-8"))
        return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}
    except (InvalidToken, OSError, ValueError) as exc:
        log.warning("encrypted secret vault read failed: %s", type(exc).__name__)
        return {}


def _vault_write_all(values: dict[str, str], data_dir: Path | None = None) -> None:
    enc_path, _ = _vault_paths(data_dir)
    fernet = _vault_fernet(data_dir, create_salt=True)
    if fernet is None:
        raise RuntimeError("Could not initialise encrypted secret vault.")
    payload = fernet.encrypt(json.dumps(values, sort_keys=True).encode("utf-8"))
    atomic_write_bytes(enc_path, payload)
    try:
        os.chmod(enc_path, 0o600)
    except OSError:
        pass


def vault_mode() -> Literal["keyring", "encrypted_file"]:
    """Report active secret storage backend without leaking secret values (C3.10)."""
    try:
        keyring.get_password("dracula-doctor", "mode-probe")
        return "keyring"
    except KeyringError:
        return "encrypted_file"


def get_vault_value(name: str, *, data_dir: Path | None = None) -> str | None:
    """Read an entry from the Fernet-encrypted fallback vault (`vault.enc`)."""
    val = _vault_read_all(data_dir).get(name)
    return val if val else None


def set_vault_value(name: str, value: str, *, data_dir: Path | None = None) -> None:
    """Persist an entry in the Fernet-encrypted fallback vault (`vault.enc`)."""
    current = _vault_read_all(data_dir)
    current[name] = value
    _vault_write_all(current, data_dir)


def get_key(provider_id: str) -> str | None:
    env = env_var(f"KEY_{provider_id.upper()}")
    if env:
        return _remember(env)
    if provider_id == "gemini":
        for alias in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
            alt = os.environ.get(alias)
            if alt:
                return _remember(alt)
    try:
        stored = keyring.get_password(KEYRING_SERVICE, provider_id) or None
        if stored:
            return _remember(stored)
        legacy = keyring.get_password(LEGACY_KEYRING_SERVICE, provider_id) or None
        if legacy:
            try:
                keyring.set_password(KEYRING_SERVICE, provider_id, legacy)
            except KeyringError:
                pass
            return _remember(legacy)
    except KeyringError as exc:
        log.warning("keyring read failed for %s: %s (using encrypted file fallback)", provider_id, type(exc).__name__)
    fallback = _vault_read_all().get(provider_id)
    return _remember(fallback) if fallback else None


_known: set[str] = set()


def _remember(value: str | None) -> str | None:
    """Keep every secret Dracula has handled so `redact` can mask it wherever it turns up."""
    if value and len(value) >= 8:
        _known.add(value)
    return value


def has_key(provider_id: str) -> bool:
    return get_key(provider_id) is not None


def set_key(provider_id: str, value: str | None) -> None:
    """Store or (when value is empty) delete a provider key (OS keyring first, Fernet fallback second)."""
    if not NAME_RE.match(provider_id):
        raise ValueError("names use lowercase letters, digits and underscore, starting with a letter")
    value = (value or "").strip()
    if not value:
        try:
            keyring.delete_password(KEYRING_SERVICE, provider_id)
        except (PasswordDeleteError, KeyringError):
            pass
        current = _vault_read_all()
        if provider_id in current:
            del current[provider_id]
            _vault_write_all(current)
        return
    if provider_id == "email":
        value = value.replace(" ", "")  # app passwords are often shown in spaced groups
    if len(value) > 512 or any(ch.isspace() for ch in value):
        raise ValueError("that does not look like a key or app password")
    try:
        keyring.set_password(KEYRING_SERVICE, provider_id, value)
    except KeyringError as exc:
        log.warning("keyring write unavailable for %s (%s); storing in encrypted file fallback",
                    provider_id, type(exc).__name__)
        current = _vault_read_all()
        current[provider_id] = value
        _vault_write_all(current)
    _remember(value)


_SECRET_PATTERNS = [
    re.compile(r"\b(sk-[A-Za-z0-9_\-]{16,})"),
    re.compile(r"\b(nvapi-[A-Za-z0-9_\-]{16,})"),
    re.compile(r"\b(gsk_[A-Za-z0-9]{16,})"),
    re.compile(r"\b(AIza[0-9A-Za-z_\-]{30,})"),
    re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{30,})"),
    re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9._\-]{16,}"),
    re.compile(r"(?i)((?:api[_-]?key|token|secret|password|passwd|pwd)\s*[=:]\s*)[^\s'\";,]{6,}"),
]


def redact(text: str) -> str:
    """Mask anything that looks like a credential before it reaches logs or the audit table."""
    for value in _known:
        if value in text:
            text = text.replace(value, "[REDACTED]")
    for pat in _SECRET_PATTERNS:
        if pat.groups >= 1 and pat.pattern.startswith("(?i)"):
            text = pat.sub(lambda m: m.group(1) + "[REDACTED]", text)
        else:
            text = pat.sub("[REDACTED]", text)
    return text
