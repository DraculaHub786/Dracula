"""Run a fixed set of read-only commands in a visible console."""

from __future__ import annotations

import asyncio
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Literal

from ..policy import Tier
from .registry import Args, ToolError, tool

IS_WINDOWS = sys.platform == "win32"
_DONE = "__DRACULA_DONE__"

COMMANDS = {
    "ip": "ipconfig /all",
    "devices": "arp -a",
    "wifi": "netsh wlan show networks",
    "ports": "netstat -ano",
}


class TerminalArgs(Args):
    command_id: Literal["ip", "devices", "wifi", "ports"]


def _read_output(path: Path, timeout: float = 20.0) -> str:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.is_file():
            # Windows PowerShell's Tee-Object writes UTF-16.
            text = path.read_bytes().decode("utf-16", errors="ignore")
            if _DONE in text:
                return text.split(_DONE)[0].strip()[:8000]
        time.sleep(0.25)
    raise ToolError("The command window opened, but its output did not finish in time.")


def _run(command_id: str) -> dict:
    if not IS_WINDOWS:
        raise ToolError("The visible terminal is only supported on Windows.")
    command = COMMANDS[command_id]
    log = Path(tempfile.mkdtemp(prefix="dracula-")) / "out.txt"
    quoted = str(log).replace("'", "''")
    script = f"& {{ {command}; '{_DONE}' }} | Tee-Object -FilePath '{quoted}'"
    subprocess.Popen(["powershell", "-NoExit", "-Command", script],
                     creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
    try:
        return {"command": command, "output": _read_output(log)}
    finally:
        shutil.rmtree(log.parent, ignore_errors=True)


@tool("terminal_run",
      "Open a visible terminal and run one read-only network command: ip, devices (LAN), wifi or ports. "
      "Use this when the user asks to see it in cmd or a terminal.",
      TerminalArgs, Tier.T1, taints=True, summary=lambda a: f"Run “{COMMANDS[a.command_id]}” in a terminal")
async def terminal_run(a: TerminalArgs) -> dict:
    return await asyncio.to_thread(_run, a.command_id)
