"""Timer and reminder manager (idea 9)."""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import host

log = logging.getLogger(__name__)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS reminders (
    id TEXT PRIMARY KEY,
    message TEXT NOT NULL,
    remind_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    fired INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_remind_at ON reminders(remind_at);

CREATE TABLE IF NOT EXISTS timers (
    id TEXT PRIMARY KEY,
    label TEXT NOT NULL,
    fire_at REAL NOT NULL,
    duration_s REAL NOT NULL,
    created_at TEXT NOT NULL,
    fired INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_timer_fire_at ON timers(fire_at);
"""


def _now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


class _ActiveTimer:
    __slots__ = ("duration_s", "end_ts", "id", "label", "timer")

    def __init__(self, tid: str, label: str, end_ts: float, duration_s: float, timer: threading.Timer):
        self.id = tid
        self.label = label
        self.end_ts = end_ts
        self.duration_s = duration_s
        self.timer = timer


class TimerManager:
    """Unified SQLite-backed countdown timer & reminder manager (C7.2 / D-06)."""

    def __init__(
        self,
        db_path: Path | str,
        on_fire: Callable[[str, str], Any] | None = None,
        *,
        missed_policy: str = "fire",  # "fire" | "skip"
    ) -> None:
        self._db = sqlite3.connect(str(db_path), check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        if str(db_path) != ":memory:":
            self._db.execute("PRAGMA journal_mode = WAL")
        self._db.executescript(_SCHEMA)
        self._on_fire = on_fire
        self._missed_policy = missed_policy if missed_policy in ("fire", "skip") else "fire"
        self._timers: dict[str, _ActiveTimer] = {}
        self._missed_events: list[dict[str, str]] = []
        self._lock = threading.Lock()
        self._running = False
        self._closed = False
        self._checker: threading.Thread | None = None

    @property
    def closed(self) -> bool:
        return self._closed

    def start(self, missed_policy: str | None = None) -> list[dict[str, str]]:
        """Start background reminder checker and recover persisted timers across restarts."""
        policy = missed_policy if missed_policy in ("fire", "skip") else self._missed_policy
        if self._running:
            return []
        self._running = True
        missed = self._recover_on_boot(policy)
        self._checker = threading.Thread(target=self._check_reminders, name="dracula-reminders", daemon=True)
        self._checker.start()
        return missed

    def _recover_on_boot(self, policy: str) -> list[dict[str, str]]:
        """Re-arm future timers from SQLite and handle missed timers/reminders on boot."""
        now = time.time()
        missed: list[dict[str, str]] = []
        with self._lock:
            rows = self._db.execute(
                "SELECT id, label, fire_at, duration_s FROM timers WHERE fired = 0 ORDER BY fire_at"
            ).fetchall()
        for row in rows:
            tid = str(row["id"])
            label = str(row["label"])
            fire_at = float(row["fire_at"])
            dur = float(row["duration_s"])
            remaining = fire_at - now
            if remaining > 0:
                self._schedule_timer_handle(tid, label, fire_at, dur, remaining)
            else:
                with self._lock:
                    self._db.execute("UPDATE timers SET fired = 1 WHERE id = ?", (tid,))
                item = {"kind": "timer", "id": tid, "message": f"Missed timer while offline: {label}"}
                missed.append(item)
                if policy == "fire" and self._on_fire:
                    self._on_fire("timer", item["message"])

        now_iso = _now_iso()
        with self._lock:
            r_rows = self._db.execute(
                "SELECT id, message, remind_at FROM reminders WHERE fired = 0 AND remind_at <= ? ORDER BY remind_at",
                (now_iso,),
            ).fetchall()
            for r in r_rows:
                self._db.execute("UPDATE reminders SET fired = 1 WHERE id = ?", (r["id"],))
                item = {"kind": "reminder", "id": str(r["id"]), "message": f"Missed reminder: {r['message']}"}
                missed.append(item)
                if policy == "fire" and self._on_fire:
                    self._on_fire("reminder", item["message"])

        self._missed_events.extend(missed)
        return missed

    def pop_missed(self) -> list[dict[str, str]]:
        with self._lock:
            out = list(self._missed_events)
            self._missed_events.clear()
            return out

    def stop(self) -> None:
        self._running = False
        with self._lock:
            for t in self._timers.values():
                t.timer.cancel()
            self._timers.clear()

    def _schedule_timer_handle(self, tid: str, label: str, fire_at: float, duration_s: float, delay_s: float) -> None:
        def _fire() -> None:
            with self._lock:
                self._timers.pop(tid, None)
                self._db.execute("UPDATE timers SET fired = 1 WHERE id = ?", (tid,))
            try:
                host.beep(1000, 500)
            except Exception:
                pass
            if self._on_fire:
                self._on_fire("timer", f"Timer done: {label or tid}")

        t = threading.Timer(max(0.01, delay_s), _fire)
        t.daemon = True
        t.start()
        with self._lock:
            self._timers[tid] = _ActiveTimer(tid, label or f"Timer {tid}", fire_at, duration_s, t)

    def set_timer(self, seconds: float, label: str = "") -> dict[str, Any]:
        secs = max(0.05, float(seconds))
        tid = uuid.uuid4().hex[:8]
        clean_label = label or f"Timer {tid}"
        end_ts = time.time() + secs
        with self._lock:
            self._db.execute(
                "INSERT INTO timers(id, label, fire_at, duration_s, created_at, fired) VALUES(?,?,?,?,?,0)",
                (tid, clean_label, end_ts, secs, _now_iso()),
            )
        self._schedule_timer_handle(tid, clean_label, end_ts, secs, secs)
        return {"id": tid, "timer_id": tid, "label": clean_label, "seconds": secs, "duration_s": secs}

    def cancel_timer(self, tid: str) -> bool:
        with self._lock:
            at = self._timers.pop(tid, None)
            cur = self._db.execute("DELETE FROM timers WHERE id = ? AND fired = 0", (tid,))
        if at:
            at.timer.cancel()
        return cur.rowcount > 0 or at is not None

    def list_timers(self) -> list[dict[str, Any]]:
        now = time.time()
        with self._lock:
            rows = self._db.execute(
                "SELECT id, label, fire_at, duration_s FROM timers WHERE fired = 0 ORDER BY fire_at"
            ).fetchall()
        out = []
        for row in rows:
            rem = max(0, round(float(row["fire_at"]) - now))
            out.append({
                "id": str(row["id"]),
                "label": str(row["label"]),
                "duration_s": float(row["duration_s"]),
                "remaining_seconds": rem,
                "remaining_s": rem,
            })
        return out

    def set_reminder(self, message: str, remind_at: str) -> dict[str, str]:
        rid = uuid.uuid4().hex[:8]
        with self._lock:
            self._db.execute(
                "INSERT INTO reminders(id, message, remind_at, created_at) VALUES(?,?,?,?)",
                (rid, message, remind_at, _now_iso()),
            )
        return {"id": rid, "message": message, "remind_at": remind_at}

    def cancel_reminder(self, rid: str) -> bool:
        with self._lock:
            cur = self._db.execute("DELETE FROM reminders WHERE id = ? AND fired = 0", (rid,))
        return cur.rowcount > 0

    def list_reminders(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._db.execute(
                "SELECT id, message, remind_at, created_at FROM reminders WHERE fired = 0 ORDER BY remind_at"
            ).fetchall()
        return [dict(r) for r in rows]

    def _check_reminders(self) -> None:
        while self._running:
            try:
                now = _now_iso()
                with self._lock:
                    rows = self._db.execute(
                        "SELECT id, message FROM reminders WHERE fired = 0 AND remind_at <= ?", (now,)
                    ).fetchall()
                    for row in rows:
                        self._db.execute("UPDATE reminders SET fired = 1 WHERE id = ?", (row["id"],))
                for row in rows:
                    try:
                        host.beep(800, 300)
                    except Exception:
                        pass
                    if self._on_fire:
                        self._on_fire("reminder", row["message"])
            except Exception:
                log.debug("reminder check failed", exc_info=True)
            time.sleep(30)

    def close(self) -> None:
        self.stop()
        with self._lock:
            if not self._closed:
                self._closed = True
                self._db.close()
