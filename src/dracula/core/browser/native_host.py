# path: src/dracula/dracula/browser/native_host.py
"""The process Chrome launches for native messaging (T5.2).

**What this process is, and what it is not.** Chrome starts it, talks to it over stdin/stdout with
length-prefixed frames, and kills it when the extension disconnects. It is a *relay*: two pumps, one
reading Chrome and writing the core, one reading the core and writing Chrome. It holds no policy and
no state beyond the connection, so a bug here can lose a message but cannot grant a permission - the
extension and the content script decide, and the bridge authenticated this process before it accepted
anything.

**Why it has to be a pump and not a request/reply loop.** The extension opens one port and then
waits; the *core* originates commands. A host that only answered frames Chrome sent would never carry
a `snapshot` request, because Chrome never sends one - `background.js` sits waiting for the core. So
the host reads both directions at once, and an id on the wire is what pairs a reply with its request.
`bridge.py` does the pairing; this file only moves bytes.

**It must never print to stdout.** stdout is the wire. A stray `print`, a warning from an imported
module, a traceback written to stdout - any of those corrupts the frame stream and Chrome reports
"native host has exited" with no clue why. So stdout is claimed for frames only, and everything else
goes to stderr, which Chrome forwards to its own log.

**The first frame is the extension's `hello`, not a protocol handshake.** `background.js` posts
`{type: 'hello', version}` as soon as it connects. It is forwarded to the core like anything else, so
the core can report which extension version is live. Nothing is invented in reply: Chrome treats an
unsolicited frame as an answer to whatever it asked last, so the only frames written to stdout are
ones the core produced.

**Launching.** The registration entry names an executable and arguments; the entry point is
`python -m dracula.dracula.browser.native_host`. On Windows the registered command is the *console*
interpreter, because `pythonw.exe` has no stdout and Chrome needs the pipe. That inversion - a GUI app
that must use the console binary - is the opposite of T4.4's start-at-login, which must *not* flash a
console; both are recorded here because the next person will meet the same trap.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
import threading
from pathlib import Path
from typing import Any, BinaryIO

from ...config import DATA_DIR
from .bridge import FrameError, decode_frame, encode_frame, read_frame, read_token_file, token_path_for

log = logging.getLogger(__name__)

# How long to keep retrying the bridge at startup. Chrome launches the host the moment the extension
# connects, which can be before the core has finished binding its port - so the first attempt may
# legitimately fail and the second must not give up.
CONNECT_ATTEMPTS = 3
CONNECT_DELAY_S = 0.4


def host_name() -> str:
    """The registered name. Chrome looks this up per-OS; see `register.py`."""
    return "com.dracula.host"


def _write_stdout(stdout: BinaryIO, message: dict[str, Any]) -> bool:
    """One frame to Chrome, or a diagnostic frame if it was too large. False means "stop"."""
    try:
        stdout.write(encode_frame(message))
        stdout.flush()
    except FrameError as exc:
        try:
            stdout.write(encode_frame({"ok": False, "reason": "reply_too_large", "detail": str(exc)}))
            stdout.flush()
        except (FrameError, OSError):
            return False
    except (OSError, ValueError):
        return False
    return True


def _pump_chrome_to_core(stdin: BinaryIO, writer: asyncio.StreamWriter,
                         loop: asyncio.AbstractEventLoop, stop: threading.Event,
                         stdout: BinaryIO) -> None:
    """Read Chrome's frames and forward each to the core. Runs on a worker thread, blocking.

    Frames are forwarded verbatim, including `hello` and `error`: the core decides what any of them
    mean. A frame that cannot be decoded is answered with a diagnostic frame so the extension sees a
    reason rather than a closed port - the extension's own `onDisconnect` cannot say what went wrong.
    """
    while not stop.is_set():
        try:
            body = read_frame(stdin)
        except FrameError as exc:
            # EOF is the normal end: the extension went away. Anything else is worth a log line.
            if "stream ended before a length" not in str(exc):
                print(f"dracula host: {exc}", file=sys.stderr)
            stop.set()
            loop.call_soon_threadsafe(writer.close)
            return

        try:
            message = decode_frame(body)
        except FrameError as exc:
            print(f"dracula host: {exc}", file=sys.stderr)
            if not _write_stdout(stdout, {"ok": False, "reason": "bad_frame", "detail": str(exc)}):
                stop.set()
                loop.call_soon_threadsafe(writer.close)
                return
            continue

        try:
            asyncio.run_coroutine_threadsafe(_forward(writer, message), loop).result(timeout=10.0)
        except Exception:
            log.debug("forwarding to the core failed", exc_info=True)
            stop.set()
            loop.call_soon_threadsafe(writer.close)
            return


async def _forward(writer: asyncio.StreamWriter, message: dict[str, Any]) -> None:
    writer.write(json.dumps(message, ensure_ascii=False).encode("utf-8") + b"\n")
    await writer.drain()


async def _connect(port: int, token: str) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    """Connect and authenticate, retrying briefly: the core may still be binding its port."""
    last: Exception | None = None
    for attempt in range(CONNECT_ATTEMPTS):
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
        except OSError as exc:
            last = exc
            await asyncio.sleep(CONNECT_DELAY_S)
            continue
        writer.write(token.encode("utf-8") + b"\n")
        await writer.drain()
        greeting = await reader.readline()
        if greeting.strip() == b"ok":
            return reader, writer
        writer.close()
        last = ConnectionError("the core refused this host's token")
        await asyncio.sleep(CONNECT_DELAY_S)
    raise last or ConnectionError("the core could not be reached")


async def relay(stdin: BinaryIO, stdout: BinaryIO, address: tuple[int, str] | None) -> int:
    """Both pumps, until either side closes. The whole process, in one coroutine."""
    if address is None:
        # No token file means the core is not running. Answer the extension's first frame with a
        # reason, then exit: Chrome shows nothing useful for a silent host.
        print("dracula host: the core is not running (no bridge address)", file=sys.stderr)
        await asyncio.to_thread(_explain_and_exit, stdin, stdout)
        return 0

    port, token = address
    try:
        reader, writer = await _connect(port, token)
    except (ConnectionError, OSError) as exc:
        print(f"dracula host: could not reach the core: {exc}", file=sys.stderr)
        await asyncio.to_thread(_explain_and_exit, stdin, stdout)
        return 0

    loop = asyncio.get_running_loop()
    stop = threading.Event()
    worker = threading.Thread(target=_pump_chrome_to_core,
                              args=(stdin, writer, loop, stop, stdout), daemon=True)
    worker.start()

    try:
        while True:
            line = await reader.readline()
            if not line:
                return 0
            try:
                message = json.loads(line.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue
            if not isinstance(message, dict):
                continue
            if not _write_stdout(stdout, message):
                return 0
    except (ConnectionError, asyncio.IncompleteReadError):
        return 0
    finally:
        stop.set()
        writer.close()


def _explain_and_exit(stdin: BinaryIO, stdout: BinaryIO) -> None:
    """Answer *every* frame with a reason until Chrome closes the pipe.

    `every`, not `the first`: an earlier version read one frame and returned, so a malformed frame
    meant nothing was written at all and the extension blocked forever on a reply that could never
    come - the exact silent hang this function exists to prevent. A frame that cannot be decoded now
    gets its own reason, and the loop keeps going so the `hello` after it is still answered.
    """
    while True:
        try:
            body = read_frame(stdin)
        except FrameError:
            return  # EOF or a dead pipe: the extension is gone, and there is nobody to tell
        try:
            message = decode_frame(body)
        except FrameError as exc:
            if not _write_stdout(stdout, {"ok": False, "reason": "bad_frame", "detail": str(exc)}):
                return
            continue
        if message.get("type") == "hello":
            if not _write_stdout(stdout, {"type": "error", "reason": "core_not_running",
                                          "detail": "Start Dracula's core, then reload the extension."}):
                return
            continue
        # A command cannot be answered without the core, but saying so beats silence.
        if not _write_stdout(stdout, {"id": message.get("id"), "ok": False, "reason": "core_not_running",
                                      "detail": "Start Dracula's core, then retry."}):
            return


def serve(stdin: BinaryIO, stdout: BinaryIO, address: tuple[int, str] | None) -> int:
    """Blocking wrapper for `relay`, so a caller with pipes can run the whole host in one call."""
    return asyncio.run(relay(stdin, stdout, address))


def main() -> int:
    """Entry point. stdout belongs to the protocol, so logging goes to stderr only."""
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING)
    address = read_token_file(token_path_for(Path(DATA_DIR)))
    if address is None:
        print(f"dracula host: no bridge address at {token_path_for(Path(DATA_DIR))}", file=sys.stderr)
    stdin = getattr(sys.stdin, "buffer", sys.stdin)
    stdout = getattr(sys.stdout, "buffer", sys.stdout)
    return serve(stdin, stdout, address)


if __name__ == "__main__":
    raise SystemExit(main())
