# path: src/dracula/dracula/browser/bridge.py
"""The core's half of the bridge to the Chrome extension (T5.2).

**What problem this solves.** Chrome can only reach a process it started itself through native
messaging: stdin and stdout, length-prefixed JSON. The core is a long-lived FastAPI app that Chrome
did not start and cannot start. So the bridge is two things:

  1. `encode_frame` / `read_frame` - Chrome's wire format, so the host process can speak it.
  2. `Bridge` - a loopback listener the host connects *to*, authenticated with a token from a
     per-run file only the current user can read, over which the core and the extension exchange
     messages in both directions.

**The traffic is bidirectional and correlated, not request/response.** This is the fact that shapes
the file. The extension opens one long-lived port to the host and then *waits*; the core is what
sends commands, each carrying an `id`, and the extension answers with that same `id`. So a bridge
that only replied to incoming frames would be a bridge the agent could never use to click anything.
`request()` sends a command and awaits the matching answer; `send()` pushes a message with no
correlation; `on_message` sees everything the extension volunteers - `hello` at connect, and
`error` when the worker itself fails.

**Why a loopback socket and not a named pipe.** On Windows a named pipe is the more idiomatic
choice, but it has no portable equivalent that behaves the same on Linux, and this has to work on
both. A loopback TCP socket bound to 127.0.0.1 exists identically on both, and the token makes the
difference between "any local process" and "the process that read a 0600 file" a real boundary
rather than a nominal one.

**Why the port is ephemeral.** A fixed port collides with whatever else the user runs and is a
discoverable target. Binding to port 0 lets the OS pick, and the chosen port goes in the same token
file - so a process that cannot read the file does not know where to connect either.

**What this deliberately does not do.** It does not decide whether a command is allowed. The
extension already checks the browser's permission grant, then the content script checks the scope
again. A third policy check here would be a third place to be wrong.

The wire format is Chrome's: a 4-byte length, then that many bytes of UTF-8 JSON. Chrome uses the
platform's native byte order; every platform Dracula runs on is little-endian, and the reference
implementations all agree, so `<I` is correct rather than merely convenient.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import logging
import os
import secrets
import stat
import struct
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

# Chrome kills a native-messaging port when one message exceeds this in either direction. The
# bridge applies the same cap so an oversized reply is refused with a reason, rather than
# discovered as a dropped port. The extension's worker caps at 900 000, leaving envelope room.
MAX_FRAME_BYTES = 1_048_576

# A host that connects and then says nothing is not the host; it is a port scan or a hung process.
AUTH_TIMEOUT_S = 10.0

# How long a command may wait for the extension. A snapshot of a heavy page is the slow case, not
# the common one; past this the tab is hung or the worker died mid-request.
COMMAND_TIMEOUT_S = 30.0

TOKEN_FILE_NAME = "bridge.json"

# The token is a bearer credential for every browser action, so it is long enough that guessing is
# not a strategy: 32 random bytes, URL-safe encoded.
TOKEN_BYTES = 32


class FrameError(Exception):
    """A frame that cannot be read: wrong length, a non-JSON body, or over the limit."""


def encode_frame(message: dict[str, Any]) -> bytes:
    """One Chrome native-messaging frame: a 4-byte length, then UTF-8 JSON.

    `ensure_ascii=False` keeps a Hindi or Marathi string at its real size rather than tripling it
    into `\\uXXXX` escapes - which matters because the cap counts bytes, and an escaped page of
    Devanagari would hit it while the same text unescaped would not.
    """
    body = json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(body) > MAX_FRAME_BYTES:
        raise FrameError(f"message is {len(body)} bytes, over the {MAX_FRAME_BYTES} limit")
    return struct.pack("<I", len(body)) + body


def read_frame(reader: Any) -> bytes:
    """Read one frame's JSON body from a blocking binary stream (a pipe). Raises FrameError at EOF."""
    header = reader.read(4)
    if len(header) < 4:
        raise FrameError("stream ended before a length could be read")
    (length,) = struct.unpack("<I", header)
    if length > MAX_FRAME_BYTES:
        raise FrameError(f"declared length {length} exceeds the {MAX_FRAME_BYTES} limit")
    body = b""
    while len(body) < length:
        chunk = reader.read(length - len(body))
        if not chunk:
            raise FrameError(f"stream ended {len(body)} bytes into a {length}-byte frame")
        body += chunk
    return body


def decode_frame(body: bytes) -> dict[str, Any]:
    """Parse a frame body. A frame that is not a JSON object is an error, not an empty message."""
    try:
        message = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise FrameError(f"frame is not UTF-8 JSON: {exc}") from exc
    if not isinstance(message, dict):
        raise FrameError(f"frame is a {type(message).__name__}, not an object")
    return message


def write_frame(stream: Any, message: dict[str, Any]) -> None:
    """Write one frame to a blocking binary stream and flush it. Chrome reads only what is flushed."""
    stream.write(encode_frame(message))
    stream.flush()


def new_token() -> str:
    return secrets.token_urlsafe(TOKEN_BYTES)


def write_token_file(path: Path, port: int, token: str) -> None:
    """Write the address and token, readable only by the current user.

    **The permission is the security boundary**, not a nicety. The file says where the bridge is and
    what to say to be let in; a local process that can read it is indistinguishable from the host.
    So: 0600 on POSIX, and on Windows an explicit DACL granting only the current user, because
    `chmod` on Windows is a suggestion that `os.stat` will not honour.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"port": port, "token": token, "pid": os.getpid()}), encoding="utf-8")

    if sys.platform != "win32":
        path.chmod(stat.S_IRUSR | stat.S_IWUSR)
        return

    _restrict_to_current_user(path)


def _restrict_to_current_user(path: Path) -> None:
    """Apply a DACL naming only the current user. Raises OSError so a failure is not silent.

    Using `icacls` rather than pywin32 because this runs during startup on every platform that has
    it, and a failure here must be loud: a token file with inherited permissions is a token every
    process on the machine can read.
    """
    import subprocess

    user = os.environ.get("USERNAME", "")
    if not user:
        raise OSError("cannot determine the current user to restrict the bridge token file")
    result = subprocess.run(
        ["icacls", str(path), "/inheritance:r", "/grant:r", f"{user}:F"],
        capture_output=True, text=True, check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode != 0:
        raise OSError(f"could not restrict {path}: {result.stderr.strip() or result.stdout.strip()}")


def read_token_file(path: Path) -> tuple[int, str] | None:
    """The (port, token) a running bridge left behind, or None. Used by the host process."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return int(data["port"]), str(data["token"])
    except (OSError, KeyError, ValueError, TypeError):
        return None


OnMessage = Callable[[dict[str, Any]], Awaitable[None]]


class Bridge:
    """The loopback listener the native host connects to.

    One client at a time, on purpose: the extension is one extension in one browser, so a second
    connection at once is either a second browser the user did not intend or something that is not
    the host. A new connection replaces the old one rather than being refused, so a restarted
    browser is not locked out by a connection that died without a FIN.
    """

    def __init__(self, on_message: OnMessage, token_path: Path) -> None:
        self._on_message = on_message
        self._token_path = token_path
        self._server: asyncio.AbstractServer | None = None
        self._token = ""
        self._writer: asyncio.StreamWriter | None = None
        self._pending: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._ids = itertools.count(1)
        self.port: int = 0
        self.connections = 0
        self.refusals = 0
        self.received = 0

    @property
    def connected(self) -> bool:
        """Whether the extension currently has a live port. What `doctor` and the tools report."""
        return self._writer is not None and not self._writer.is_closing()

    async def start(self) -> None:
        """Bind a loopback port, write the token file, and begin accepting."""
        self._token = new_token()
        self._server = await asyncio.start_server(self._serve, host="127.0.0.1", port=0)
        addresses = self._server.sockets or []
        self.port = int(addresses[0].getsockname()[1]) if addresses else 0
        write_token_file(self._token_path, self.port, self._token)
        log.info("browser bridge listening on 127.0.0.1:%s", self.port)

    async def stop(self) -> None:
        """Stop accepting, fail anything in flight, and remove the token file."""
        for future in self._pending.values():
            if not future.done():
                future.set_result({"ok": False, "reason": "bridge_stopping"})
        self._pending.clear()
        if self._writer is not None:
            self._writer.close()
            self._writer = None
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
        try:
            self._token_path.unlink()
        except OSError:
            log.debug("could not remove the bridge token file", exc_info=True)

    async def send(self, message: dict[str, Any]) -> bool:
        """Push one message to the extension with no expectation of a reply."""
        return await self._write(message)

    async def request(self, command: dict[str, Any], *, tab_id: int | None = None,
                      timeout: float = COMMAND_TIMEOUT_S) -> dict[str, Any]:
        """Send one command and await the extension's answer to *that* command.

        Every failure is a value, never an exception. The tools above this layer report the reason
        to the model, and a raised exception would reach it as a stack trace instead of "the site
        has not been granted access".
        """
        request_id = f"r{next(self._ids)}"
        future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._pending[request_id] = future
        envelope: dict[str, Any] = {"type": "command", "id": request_id, "command": command}
        if tab_id is not None:
            envelope["tabId"] = tab_id
        try:
            if not await self._write(envelope):
                return {"ok": False, "reason": "extension_not_connected",
                        "detail": "No browser is connected. Load the Dracula extension and open a tab."}
            return await asyncio.wait_for(future, timeout=timeout)
        except TimeoutError:
            return {"ok": False, "reason": "timeout",
                    "detail": f"The page did not answer within {timeout:.0f} s."}
        finally:
            self._pending.pop(request_id, None)

    async def _write(self, message: dict[str, Any]) -> bool:
        """One newline-terminated JSON message. The bridge's framing is its own; only the host
        speaks Chrome's length-prefixed form."""
        writer = self._writer
        if writer is None or writer.is_closing():
            return False
        try:
            writer.write(json.dumps(message, ensure_ascii=False).encode("utf-8") + b"\n")
            await writer.drain()
        except (ConnectionError, RuntimeError):
            self._writer = None
            return False
        return True

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """Authenticate one connection, then pump messages until it closes."""
        try:
            self.connections += 1
            hello = await asyncio.wait_for(reader.readline(), timeout=AUTH_TIMEOUT_S)
            if not self._authentic(hello):
                self.refusals += 1
                log.warning("a bridge connection failed authentication")
                return
            writer.write(b"ok\n")
            await writer.drain()
            self._writer = writer
            await self._pump(reader)
        except TimeoutError:
            self.refusals += 1
            log.warning("a bridge connection did not authenticate in time")
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            if self._writer is writer:
                self._writer = None
            # Anything still waiting for this connection will never be answered; say so now rather
            # than leaving the tool call to sit until its own timeout expires.
            for future in list(self._pending.values()):
                if not future.done():
                    future.set_result({"ok": False, "reason": "extension_disconnected",
                                       "detail": "The browser closed the native port."})
            writer.close()

    def _authentic(self, hello: bytes) -> bool:
        """Compare the presented token in constant time, and never treat a short read as a match."""
        presented = hello.decode("utf-8", errors="replace").strip()
        return bool(presented) and secrets.compare_digest(presented, self._token)

    async def _pump(self, reader: asyncio.StreamReader) -> None:
        """Read one JSON object per line. Replies resolve their request; the rest go to `on_message`."""
        while True:
            try:
                line = await reader.readline()
            except (ConnectionError, asyncio.IncompleteReadError):
                return
            if not line:
                return
            message = self._parse(line)
            if message is None:
                continue
            self.received += 1
            answer_id = message.get("id")
            future = self._pending.get(str(answer_id)) if answer_id is not None else None
            if future is not None and not future.done():
                future.set_result(message)
                continue
            try:
                await self._on_message(message)
            except Exception:
                log.exception("the bridge's message observer failed")

    @staticmethod
    def _parse(line: bytes) -> dict[str, Any] | None:
        if len(line) > MAX_FRAME_BYTES:
            return None
        try:
            message = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None
        return message if isinstance(message, dict) else None


def token_path_for(data_dir: Path) -> Path:
    return Path(data_dir) / TOKEN_FILE_NAME
