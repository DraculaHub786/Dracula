"""Timers, stopwatch, and alarms (ideas #9-10)."""

from __future__ import annotations

import logging
import re
import time
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import Field

from ..config import DATA_DIR
from ..policy import Tier
from ..timers import TimerManager
from .registry import Args, ToolError, tool

log = logging.getLogger(__name__)

_fallback_manager: TimerManager | None = None


def _manager() -> TimerManager:
    """Resolve the active Hub TimerManager, falling back to persistent SQLite when headless."""
    from . import context

    hub = getattr(context, "_hub", None)
    hub_timers = getattr(hub, "timers", None) if hub is not None else None
    if hub_timers is not None and not getattr(hub_timers, "closed", False):
        return hub_timers
    global _fallback_manager
    if _fallback_manager is None or _fallback_manager.closed:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        _fallback_manager = TimerManager(DATA_DIR / "reminders.db")
        _fallback_manager.start()
    return _fallback_manager


def _parse_duration(text: str) -> int:
    """Parse '5m', '1h30m', '90s', '2 minutes', etc. into seconds."""
    text = text.strip().lower()
    total = 0
    for val, unit in re.findall(r"(\d+)\s*(h(?:ours?)?|m(?:in(?:utes?)?)?|s(?:ec(?:onds?)?)?)?", text):
        v = int(val)
        u = unit[:1] if unit else "s"
        if u == "h":
            total += v * 3600
        elif u == "m":
            total += v * 60
        else:
            total += v
    if total == 0:
        try:
            total = int(text)
        except ValueError as exc:
            raise ToolError(f"Could not parse duration: {text}") from exc
    return total


class TimerSetArgs(Args):
    duration: str = Field(..., min_length=1, max_length=50, description="Duration like '5m', '1h30m', '90s'")
    label: str = Field("Timer", max_length=100, description="Optional label for the timer")


@tool("timer_set", "Set a countdown timer. Persisted across restarts; plays a chime when done.",
      TimerSetArgs, Tier.T0, summary=lambda a: f"Timer: {a.duration} ({a.label})")
async def timer_set(a: TimerSetArgs) -> dict:
    secs = _parse_duration(a.duration)
    entry = _manager().set_timer(secs, a.label)
    return {
        **entry,
        "message": f"Timer set for {a.duration}. I'll notify you when it's done.",
    }


class TimerListArgs(Args):
    pass


@tool("timer_list", "List all active persisted timers and their remaining time.",
      TimerListArgs, Tier.T0, summary=lambda a: "List timers")
async def timer_list(a: TimerListArgs) -> dict:
    active = _manager().list_timers()
    return {"timers": active, "count": len(active)}


class TimerCancelArgs(Args):
    timer_id: str = Field(..., min_length=1, max_length=20, description="Timer ID to cancel")


@tool("timer_cancel", "Cancel an active timer.",
      TimerCancelArgs, Tier.T0, summary=lambda a: f"Cancel timer {a.timer_id}")
async def timer_cancel(a: TimerCancelArgs) -> dict:
    if _manager().cancel_timer(a.timer_id):
        return {"cancelled": a.timer_id}
    raise ToolError(f"No timer with id {a.timer_id}")


class StopwatchArgs(Args):
    action: str = Field(..., pattern="^(start|stop|lap|reset)$", description="start, stop, lap, or reset")


_stopwatch: dict[str, Any] = {"running": False, "start_time": 0.0, "elapsed": 0.0, "laps": []}


@tool("stopwatch", "Start, stop, lap, or reset a stopwatch.",
      StopwatchArgs, Tier.T0, summary=lambda a: f"Stopwatch: {a.action}")
async def stopwatch(a: StopwatchArgs) -> dict:
    now = time.time()
    if a.action == "start":
        if _stopwatch["running"]:
            raise ToolError("Stopwatch already running.")
        _stopwatch["running"] = True
        _stopwatch["start_time"] = now
        return {"status": "running", "elapsed_s": _stopwatch["elapsed"]}
    elif a.action == "stop":
        if _stopwatch["running"]:
            _stopwatch["elapsed"] += now - _stopwatch["start_time"]
            _stopwatch["running"] = False
        return {"status": "stopped", "elapsed_s": round(_stopwatch["elapsed"], 2)}
    elif a.action == "lap":
        if not _stopwatch["running"]:
            raise ToolError("Stopwatch is not running.")
        elapsed = _stopwatch["elapsed"] + (now - _stopwatch["start_time"])
        _stopwatch["laps"].append(round(elapsed, 2))
        return {"lap": len(_stopwatch["laps"]), "elapsed_s": round(elapsed, 2), "laps": _stopwatch["laps"]}
    else:
        _stopwatch.update({"running": False, "start_time": 0.0, "elapsed": 0.0, "laps": []})
        return {"status": "reset"}


# --- Reminders (idea #9 extension) ---


class ReminderSetArgs(Args):
    message: str = Field(..., min_length=1, max_length=200, description="What to remind about")
    minutes: float = Field(0, ge=0, le=10080, description="Minutes from now (alternative to time)")
    time: str = Field("", max_length=40, description="HH:MM or ISO timestamp when minutes is 0")


@tool("reminder_set", "Set a reminder. Specify minutes from now or an absolute time.",
      ReminderSetArgs, Tier.T1, summary=lambda a: f"Remind: {a.message[:40]}")
async def reminder_set(a: ReminderSetArgs) -> dict:
    mgr = _manager()
    if a.minutes > 0:
        remind_at = (datetime.now(UTC) + timedelta(minutes=a.minutes)).isoformat(
            timespec="seconds").replace("+00:00", "Z")
    elif a.time:
        if len(a.time) <= 5 and ":" in a.time:
            today = datetime.now(UTC).date()
            remind_at = f"{today}T{a.time}:00Z"
        else:
            remind_at = a.time if a.time.endswith("Z") else a.time + "Z"
    else:
        raise ToolError("Specify either 'minutes' or 'time'")
    return mgr.set_reminder(a.message, remind_at)


class ReminderListArgs(Args):
    pass


@tool("reminder_list", "List upcoming reminders.", ReminderListArgs, Tier.T0,
      summary=lambda a: "List reminders")
async def reminder_list(a: ReminderListArgs) -> dict:
    reminders = _manager().list_reminders()
    return {"reminders": reminders, "count": len(reminders)}


class ReminderCancelArgs(Args):
    id: str = Field(..., description="Reminder ID to cancel")


@tool("reminder_cancel", "Cancel a pending reminder.", ReminderCancelArgs, Tier.T1,
      summary=lambda a: f"Cancel reminder {a.id}")
async def reminder_cancel(a: ReminderCancelArgs) -> dict:
    if _manager().cancel_reminder(a.id):
        return {"cancelled": True}
    raise ToolError(f"Reminder {a.id} not found or already fired")
