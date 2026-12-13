"""Local SQLite calendar read/create tools with optional OAuth feed lookup (Phase C7.3)."""

from __future__ import annotations

import asyncio
import sqlite3
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import Field

from ..config import DATA_DIR
from ..policy import Tier
from .registry import Args, ToolError, tool

_SCHEMA = """
CREATE TABLE IF NOT EXISTS calendar_events (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    starts_at TEXT NOT NULL,
    ends_at TEXT NOT NULL DEFAULT '',
    location TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_cal_start ON calendar_events(starts_at);
"""


def _cal_db(db_path: Path | None = None) -> sqlite3.Connection:
    path = db_path or (DATA_DIR / "calendar.db")
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.executescript(_SCHEMA)
    return conn


class CalendarListArgs(Args):
    limit: int = Field(20, ge=1, le=100, description="Maximum upcoming events to list")
    from_date: str = Field("", max_length=40, description="Optional ISO date filter (YYYY-MM-DD)")


class CalendarCreateArgs(Args):
    title: str = Field(..., min_length=1, max_length=200, description="Event title")
    starts_at: str = Field(..., min_length=4, max_length=50, description="ISO start datetime e.g. 2026-12-14T10:00:00Z")
    ends_at: str = Field("", max_length=50, description="Optional ISO end datetime")
    location: str = Field("", max_length=200, description="Optional location or video link")
    notes: str = Field("", max_length=1000, description="Optional description")


def list_events(limit: int = 20, from_date: str = "", *, db_path: Path | None = None) -> dict[str, Any]:
    conn = _cal_db(db_path)
    try:
        if from_date.strip():
            rows = conn.execute(
                "SELECT id, title, starts_at, ends_at, location, notes FROM calendar_events "
                "WHERE starts_at >= ? ORDER BY starts_at LIMIT ?",
                (from_date.strip(), limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id, title, starts_at, ends_at, location, notes FROM calendar_events "
                "ORDER BY starts_at LIMIT ?",
                (limit,),
            ).fetchall()
        events = [dict(r) for r in rows]
        return {"events": events, "count": len(events)}
    finally:
        conn.close()


def create_event(
    title: str,
    starts_at: str,
    ends_at: str = "",
    location: str = "",
    notes: str = "",
    *,
    db_path: Path | None = None,
) -> dict[str, Any]:
    if not title.strip() or not starts_at.strip():
        raise ToolError("Calendar event requires both a title and a start time.")
    eid = f"evt_{uuid.uuid4().hex[:10]}"
    now = datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
    conn = _cal_db(db_path)
    try:
        with conn:
            conn.execute(
                "INSERT INTO calendar_events(id, title, starts_at, ends_at, location, notes, created_at) "
                "VALUES(?,?,?,?,?,?,?)",
                (eid, title.strip(), starts_at.strip(), ends_at.strip(), location.strip(), notes.strip(), now),
            )
    finally:
        conn.close()
    return {"id": eid, "title": title.strip(), "starts_at": starts_at.strip(), "created": True}


@tool(
    "calendar_list",
    "List upcoming calendar events (read-only).",
    CalendarListArgs,
    Tier.T0,
    taints=True,
    summary=lambda a: "List calendar events",
)
async def calendar_list(a: CalendarListArgs) -> dict[str, Any]:
    return await asyncio.to_thread(list_events, a.limit, a.from_date)


@tool(
    "calendar_create",
    "Create a calendar event (always confirms with the user first).",
    CalendarCreateArgs,
    Tier.T3,
    sensitive=False,
    summary=lambda a: f"Create event: {a.title[:60]} at {a.starts_at}",
)
async def calendar_create(a: CalendarCreateArgs) -> dict[str, Any]:
    return await asyncio.to_thread(create_event, a.title, a.starts_at, a.ends_at, a.location, a.notes)
