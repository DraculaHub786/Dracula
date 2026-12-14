"""Supervised asyncio task management (Phase C2.4).

Every long-lived background task and spawned coroutine runs through this module so no
task is ever garbage-collected unreferenced and no background loop silently dies.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import random
import time
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger("dracula.tasks")


def schedule_future[T](awaitable: Awaitable[T]) -> asyncio.Future[T]:
    """Centralized `ensure_future` wrapper kept inside `task_supervisor` for lint auditing (R1.4)."""
    return asyncio.ensure_future(awaitable)


@dataclass(frozen=True)
class Backoff:
    base: float = 0.5
    factor: float = 2.0
    cap: float = 30.0
    jitter: float = 0.25

    def delay(self, attempt: int) -> float:
        raw = min(self.cap, self.base * (self.factor ** max(0, attempt - 1)))
        spread = raw * self.jitter
        return max(0.05, raw + random.uniform(-spread, spread))


@dataclass
class TaskStatus:
    name: str
    critical: bool = False
    state: str = "starting"  # starting | running | sleeping | stopped | failed
    restarts: int = 0
    last_error: str = ""
    last_started_at: float = 0.0
    last_heartbeat: float = 0.0
    _task: asyncio.Task[None] | None = field(default=None, repr=False)


def spawn_tracked(
    coro: Coroutine[Any, Any, Any],
    *,
    name: str,
    on_done: Callable[[asyncio.Task[Any]], None] | None = None,
    on_error: Callable[[BaseException], None] | None = None,
) -> asyncio.Task[Any]:
    """Spawn a tracked one-shot task with strong completion/error observation."""
    task = asyncio.create_task(coro, name=name)

    def _finished(done: asyncio.Task[Any]) -> None:
        if not done.cancelled():
            exc = done.exception()
            if exc is not None:
                log.error("Supervised one-shot task %s failed: %s", name, exc, exc_info=exc)
                if on_error is not None:
                    with contextlib.suppress(Exception):
                        on_error(exc)
        if on_done is not None:
            with contextlib.suppress(Exception):
                on_done(done)

    task.add_done_callback(_finished)
    return task


class TaskSupervisor:
    """Owns background asyncio tasks, tracks health, and restarts failed loops with backoff."""

    def __init__(self, *, on_fault: Callable[[str, BaseException], None] | None = None) -> None:
        self._tasks: dict[str, TaskStatus] = {}
        self._on_fault = on_fault
        self._closing = False

    def heartbeat(self, name: str) -> None:
        st = self._tasks.get(name)
        if st is not None:
            st.last_heartbeat = time.monotonic()

    def spawn_once(
        self,
        name: str,
        coro: Coroutine[Any, Any, Any],
        *,
        on_done: Callable[[asyncio.Task[Any]], None] | None = None,
    ) -> asyncio.Task[Any]:
        """Spawn a tracked one-shot task on this supervisor (`on_error` forwarded to `on_fault`)."""
        return spawn_tracked(
            coro,
            name=name,
            on_done=on_done,
            on_error=(lambda exc: self._on_fault(name, exc)) if self._on_fault is not None else None,
        )

    def spawn(
        self,
        name: str,
        coro_factory: Callable[[], Coroutine[Any, Any, Any]],
        *,
        restart: Backoff | None = None,
        critical: bool = False,
        max_restarts: int = 50,
    ) -> asyncio.Task[None]:
        """Run `coro_factory()` under supervision, optionally restarting on failure."""
        existing = self._tasks.get(name)
        if existing and existing._task and not existing._task.done():
            existing._task.cancel()

        status = TaskStatus(name=name, critical=critical)
        self._tasks[name] = status

        async def _runner() -> None:
            attempt = 0
            while not self._closing:
                status.state = "running"
                now = time.monotonic()
                status.last_started_at = now
                status.last_heartbeat = now
                try:
                    await coro_factory()
                    if restart is None or self._closing:
                        status.state = "stopped"
                        return
                    attempt += 1
                    status.last_error = "exited unexpectedly"
                except asyncio.CancelledError:
                    status.state = "stopped"
                    raise
                except Exception as exc:
                    attempt += 1
                    status.last_error = f"{type(exc).__name__}: {exc}"[:300]
                    log.exception("Supervised task %s crashed (attempt %d)", name, attempt)
                    if self._on_fault is not None:
                        with contextlib.suppress(Exception):
                            self._on_fault(name, exc)
                    if restart is None:
                        status.state = "failed"
                        return

                if attempt > max_restarts:
                    status.state = "failed"
                    log.error("Supervised task %s exceeded max_restarts=%d; stopping", name, max_restarts)
                    return

                status.restarts = attempt
                status.state = "sleeping"
                await asyncio.sleep(restart.delay(attempt))

            status.state = "stopped"

        task = asyncio.create_task(_runner(), name=f"sup:{name}")
        status._task = task
        return task

    async def cancel_all(self, timeout: float = 3.0) -> None:
        self._closing = True
        pending = [st._task for st in self._tasks.values() if st._task and not st._task.done()]
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.wait(pending, timeout=timeout)

    def snapshot(self) -> list[dict[str, Any]]:
        now = time.monotonic()
        return [
            {
                "name": st.name,
                "state": st.state,
                "critical": st.critical,
                "restarts": st.restarts,
                "last_error": st.last_error,
                "age_s": round(max(0.0, now - st.last_heartbeat), 1) if st.last_heartbeat else None,
            }
            for st in self._tasks.values()
        ]
