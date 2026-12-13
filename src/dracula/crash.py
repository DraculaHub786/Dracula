"""Process-wide crash hooks, faulthandler, and graceful signal handlers (Phase C2.3)."""

from __future__ import annotations

import asyncio
import contextlib
import faulthandler
import logging
import os
import signal
import sys
import threading
import traceback
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any

from . import secrets
from .config import DATA_DIR

log = logging.getLogger("dracula.crash")


@dataclass
class CrashState:
    component: str
    fault_log_path: Path | None = None
    stream: IO[str] | None = None
    hooks_installed: bool = False


def _record_fault(fault_log: Any | None, kind: str, message: str, tb_text: str, *, source: str) -> None:
    redacted_msg = secrets.redact(message or kind)
    redacted_tb = secrets.redact(tb_text)
    if fault_log is not None:
        with contextlib.suppress(Exception):
            fault_log.record(kind, redacted_msg, redacted_tb, source=source)


def install_loop_exception_handler(
    loop: asyncio.AbstractEventLoop,
    fault_log: Any | None = None,
    *,
    source: str = "core",
) -> None:
    """Attach an unhandled asyncio exception handler that logs and feeds FaultLog with redaction."""

    def _handle(_loop: asyncio.AbstractEventLoop, context: dict[str, Any]) -> None:
        exc = context.get("exception")
        msg = str(context.get("message") or "Unhandled event loop exception")
        if exc is not None:
            kind = type(exc).__name__
            tb_text = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
            log.error("Unhandled asyncio exception (%s): %s", kind, secrets.redact(msg), exc_info=exc)
        else:
            kind = "AsyncioError"
            tb_text = ""
            log.error("Unhandled asyncio error: %s", secrets.redact(msg))
        _record_fault(fault_log, kind, msg, tb_text, source=source)

    loop.set_exception_handler(_handle)


def install_hooks(
    component: str,
    fault_log: Any | None = None,
    *,
    crash_dir: Path | None = None,
    on_shutdown: Callable[[], None] | None = None,
) -> CrashState:
    """Install sys/threading exception hooks, faulthandler dump file, and shutdown signals."""
    target_dir = crash_dir or (DATA_DIR / "crash")
    stream: IO[str] | None = None
    fault_path: Path | None = None
    with contextlib.suppress(OSError):
        target_dir.mkdir(parents=True, exist_ok=True)
        fault_path = target_dir / f"fault-{component}-{os.getpid()}.log"
        stream = open(fault_path, "a", encoding="utf-8", buffering=1)  # noqa: SIM115
        faulthandler.enable(file=stream, all_threads=True)

    prev_excepthook = sys.excepthook
    prev_threadhook = threading.excepthook

    def _sys_hook(exc_type: type[BaseException], exc: BaseException, tb: Any) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            prev_excepthook(exc_type, exc, tb)
            return
        tb_text = "".join(traceback.format_exception(exc_type, exc, tb))
        log.critical("Uncaught exception in %s: %s", component, secrets.redact(str(exc)), exc_info=(exc_type, exc, tb))
        _record_fault(fault_log, exc_type.__name__, str(exc), tb_text, source=component)
        if prev_excepthook not in (sys.excepthook, _sys_hook):
            with contextlib.suppress(Exception):
                prev_excepthook(exc_type, exc, tb)

    def _thread_hook(args: threading.ExceptHookArgs) -> None:
        if args.exc_type is SystemExit or args.exc_value is None:
            return
        thread_name = args.thread.name if args.thread else "unknown"
        tb_text = "".join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback))
        log.error(
            "Uncaught thread exception in %s [%s]: %s",
            component,
            thread_name,
            secrets.redact(str(args.exc_value)),
        )
        _record_fault(
            fault_log,
            args.exc_type.__name__,
            f"[{thread_name}] {args.exc_value}",
            tb_text,
            source=component,
        )
        if prev_threadhook not in (threading.excepthook, _thread_hook):
            with contextlib.suppress(Exception):
                prev_threadhook(args)

    sys.excepthook = _sys_hook
    threading.excepthook = _thread_hook

    if on_shutdown is not None and threading.current_thread() is threading.main_thread():
        def _signal_handler(_signum: int, _frame: Any) -> None:
            with contextlib.suppress(Exception):
                on_shutdown()

        sigs = [signal.SIGINT]
        if hasattr(signal, "SIGTERM"):
            sigs.append(signal.SIGTERM)
        if hasattr(signal, "SIGBREAK"):
            sigs.append(signal.SIGBREAK)
        for sig in sigs:
            with contextlib.suppress(ValueError, OSError):
                signal.signal(sig, _signal_handler)

    return CrashState(
        component=component,
        fault_log_path=fault_path,
        stream=stream,
        hooks_installed=True,
    )
