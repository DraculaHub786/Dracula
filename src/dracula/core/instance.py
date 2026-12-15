"""Single-instance lock, free-port selection, and atomic control file handling (Phase C2.2)."""

from __future__ import annotations

import contextlib
import json
import os
import socket
import sys
import time
from pathlib import Path
from typing import Any

from .atomic import atomic_write_json


def _pid_alive(pid: int) -> bool:
    """Return True if a process with `pid` is currently running on this machine."""
    if pid <= 0:
        return False
    if pid == os.getpid():
        return True
    if sys.platform == "win32":
        import ctypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            err = ctypes.windll.kernel32.GetLastError()
            return err == 5  # ERROR_ACCESS_DENIED means process exists
        try:
            code = ctypes.c_ulong(0)
            if not ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == STILL_ACTIVE
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def is_port_free(port: int, host: str = "127.0.0.1") -> bool:
    # Check if any process (e.g. VS Code port forwarder on 0.0.0.0 or ::) is already accepting on loopback.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.1)
        if probe.connect_ex((host, port)) == 0:
            return False
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        if sys.platform == "win32" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            with contextlib.suppress(OSError):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            sock.bind((host, port))
            return True
        except OSError:
            return False


def pick_free_port(preferred: int = 47821, host: str = "127.0.0.1", *, span: int = 25) -> int:
    """Return `preferred` when available, otherwise scan nearby ports or pick an ephemeral port."""
    for candidate in range(preferred, preferred + span):
        if is_port_free(candidate, host):
            return candidate
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        return int(sock.getsockname()[1])


def control_file_path(data_dir: Path) -> Path:
    return data_dir / "control.json"


def write_control_file(
    data_dir: Path,
    *,
    host: str,
    port: int,
    token: str,
    pid: int | None = None,
) -> Path:
    path = control_file_path(data_dir)
    atomic_write_json(
        path,
        {
            "url": f"http://{host}:{port}",
            "host": host,
            "port": port,
            "token": token,
            "pid": pid if pid is not None else os.getpid(),
            "started_at": time.time(),
        },
        indent=None,
        mode=0o600,
    )
    return path


def read_control_file(data_dir: Path) -> dict[str, Any] | None:
    path = control_file_path(data_dir)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and "url" in data and "token" in data:
            return data
    except (OSError, ValueError):
        return None
    return None


def remove_control_file(data_dir: Path) -> None:
    with contextlib.suppress(OSError):
        control_file_path(data_dir).unlink(missing_ok=True)


class InstanceLock:
    """PID/start-time lock file preventing overlapping core instances with stale-lock recovery."""

    def __init__(self, data_dir: Path, name: str = "dracula.lock") -> None:
        self.path = data_dir / name
        self.acquired = False
        self.owner: dict[str, Any] | None = None

    def acquire(self, *, port: int) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        existing = self._read()
        if existing is not None:
            pid = int(existing.get("pid") or 0)
            if pid and pid != os.getpid() and _pid_alive(pid):
                self.owner = existing
                return False
        atomic_write_json(
            self.path,
            {"pid": os.getpid(), "started_at": time.time(), "port": port},
            indent=None,
            mode=0o600,
        )
        self.acquired = True
        self.owner = None
        return True

    def _read(self) -> dict[str, Any] | None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except (OSError, ValueError):
            return None

    def release(self) -> None:
        if not self.acquired:
            return
        self.acquired = False
        existing = self._read()
        if existing is None or int(existing.get("pid") or 0) == os.getpid():
            with contextlib.suppress(OSError):
                self.path.unlink(missing_ok=True)
