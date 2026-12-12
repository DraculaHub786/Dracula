"""T8.1: learned items (aliases, corrections, preferences, macros) with approval states & src guard."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from .. import secrets
from ..config import ROOT

LearningKind = Literal["alias", "correction", "preference", "macro"]
ApprovalState = Literal["proposed", "approved", "rejected"]

SRC_ROOT = (ROOT / "src").resolve()
PROTECTED_FILES: tuple[Path, ...] = (
    SRC_ROOT / "jarvis" / "policy.py",
    SRC_ROOT / "jarvis" / "dracula" / "contract.py",
    SRC_ROOT / "jarvis" / "dracula" / "effects.py",
    SRC_ROOT / "jarvis" / "dracula" / "gate.py",
    SRC_ROOT / "jarvis" / "dracula" / "execute.py",
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS learned_items (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('alias','correction','preference','macro')),
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'proposed' CHECK (status IN ('proposed','approved','rejected')),
    source TEXT NOT NULL DEFAULT 'user',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_learned_kind_status ON learned_items(kind, status);
"""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def protected_hashes(files: tuple[Path, ...] = PROTECTED_FILES) -> dict[str, str]:
    """SHA-256 digests of policy/contract files so tests can prove learning never mutates them."""
    out: dict[str, str] = {}
    for path in files:
        if path.is_file():
            out[str(path)] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


def assert_learning_path_safe(target: Path) -> None:
    """Block any learned-item write from touching `src/` or policy/contract files."""
    resolved = target.resolve(strict=False)
    if resolved == SRC_ROOT or SRC_ROOT in resolved.parents:
        raise PermissionError(f"Learning is forbidden from writing inside src/: {resolved}")


@dataclass(frozen=True)
class LearnedItem:
    id: str
    kind: LearningKind
    key: str
    value: str
    status: ApprovalState
    source: str
    created_at: str
    updated_at: str


class LearnedStore:
    """SQLite-backed learned items with proposed/approved/rejected workflow."""

    def __init__(self, db_path: Path | str) -> None:
        if str(db_path) != ":memory:":
            assert_learning_path_safe(Path(db_path))
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(db_path), check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.executescript(_SCHEMA)

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def propose(self, kind: LearningKind, key: str, value: str, *, source: str = "user") -> LearnedItem:
        clean_key = secrets.redact(key.strip())[:200]
        clean_val = secrets.redact(value.strip())[:2000]
        if not clean_key:
            raise ValueError("learned key cannot be empty")
        item_id = uuid.uuid4().hex[:16]
        now = _now()
        with self._lock:
            self._db.execute(
                "INSERT INTO learned_items (id, kind, key, value, status, source, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, 'proposed', ?, ?, ?)",
                (item_id, kind, clean_key, clean_val, source[:80], now, now),
            )
        return LearnedItem(item_id, kind, clean_key, clean_val, "proposed", source[:80], now, now)

    def set_status(self, item_id: str, status: ApprovalState) -> bool:
        now = _now()
        with self._lock:
            cur = self._db.execute(
                "UPDATE learned_items SET status = ?, updated_at = ? WHERE id = ?",
                (status, now, item_id),
            )
            return cur.rowcount > 0

    def approve(self, item_id: str) -> bool:
        return self.set_status(item_id, "approved")

    def reject(self, item_id: str) -> bool:
        return self.set_status(item_id, "rejected")

    def list_items(
        self,
        *,
        kind: LearningKind | None = None,
        status: ApprovalState | None = None,
    ) -> list[LearnedItem]:
        clauses: list[str] = []
        params: list[str] = []
        if kind is not None:
            clauses.append("kind = ?")
            params.append(kind)
        if status is not None:
            clauses.append("status = ?")
            params.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock:
            rows = self._db.execute(
                f"SELECT * FROM learned_items {where} ORDER BY updated_at DESC",
                params,
            ).fetchall()
        return [LearnedItem(**dict(r)) for r in rows]

    def forget(self, key_or_id: str) -> int:
        needle = key_or_id.strip()
        with self._lock:
            cur = self._db.execute(
                "DELETE FROM learned_items WHERE id = ? OR lower(key) = lower(?)",
                (needle, needle),
            )
            return cur.rowcount

    def forget_all(self) -> int:
        with self._lock:
            cur = self._db.execute("DELETE FROM learned_items")
            return cur.rowcount

    def export_json(self) -> str:
        items = [vars(item) for item in self.list_items()]
        return json.dumps({"items": items}, indent=2, ensure_ascii=False)
