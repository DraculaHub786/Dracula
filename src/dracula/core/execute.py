"""Bounded tool execution, so one uncooperative tool cannot outlive the kill switch (T1.6).

`asyncio.wait_for` is not enough on its own. If the awaited coroutine catches
`CancelledError` and returns a value, `wait_for` returns that value **normally** - the
timeout never fires. A tool written to retry on cancellation, or a third-party handler with
a bare `except:`, therefore defeats the whole 200 ms budget in the work order.

`run_bounded` keeps a reference to the inner task and, on timeout, does not wait for it to
cooperate: it cancels it, gives it one event-loop turn to unwind, and reports a timeout
regardless. The abandoned task is cancelled again in a `finally` so nothing is left running
when the caller has already moved on.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable

from .task_supervisor import schedule_future

# One turn is enough for a well-behaved coroutine to unwind. A coroutine that refuses even
# this is abandoned rather than waited for, which is the point.
_UNWIND_TURNS = 1


class ToolTimeout(TimeoutError):
    """Raised when a tool exceeded its budget. Distinct from the builtin for clarity in logs."""


async def run_bounded[T](awaitable: Awaitable[T], timeout_s: float) -> T:
    """Await `awaitable` for at most `timeout_s` seconds, then abandon it.

    Raises `ToolTimeout` on expiry even if the inner coroutine swallowed its cancellation -
    that is the whole reason this exists instead of `async with asyncio.timeout(...)`.
    """
    task = schedule_future(awaitable)
    try:
        done, _pending = await asyncio.wait({task}, timeout=timeout_s)
        if task in done:
            return task.result()

        # Timed out. Cancel and give the task a bounded chance to unwind, but do not depend
        # on it: a coroutine that catches CancelledError would keep us here forever.
        task.cancel()
        for _ in range(_UNWIND_TURNS):
            await asyncio.sleep(0)
            if task.done():
                break
        raise ToolTimeout(f"The tool ran longer than {timeout_s:g}s and was stopped.")
    finally:
        if not task.done():
            # Still alive after the grace turn: leave it cancelled rather than orphaned.
            task.cancel()
