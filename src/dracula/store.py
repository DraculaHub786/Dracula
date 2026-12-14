"""SQLite persistence: conversations, messages, audit (append-only), settings."""

from __future__ import annotations

import copy
import json
import logging
import shutil
import sqlite3
import threading
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)
CURRENT_SCHEMA_VERSION = 2
MAX_ROTATED_BACKUPS = 7

from . import audit_chain
from .config import DEFAULT_SETTINGS, KEYRING_SERVICE, LEGACY_KEYRING_SERVICE

try:
    import keyring
except Exception:  # a store-less environment: rows are written unsealed rather than not at all
    keyring = None  # type: ignore[assignment]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('user','assistant','tool')),
    content_json TEXT NOT NULL,
    provider TEXT,
    model TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_conv ON messages(conversation_id, id);
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    run_id TEXT NOT NULL,
    tool TEXT NOT NULL,
    args_json TEXT NOT NULL,
    tier INTEGER NOT NULL,
    decision TEXT NOT NULL,
    decided_by TEXT NOT NULL,
    status TEXT NOT NULL,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    mac TEXT,
    engine TEXT DEFAULT 'dracula_tools',
    contract_id TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit(id DESC);
CREATE TABLE IF NOT EXISTS case_files (
    id TEXT PRIMARY KEY,
    revision INTEGER NOT NULL,
    data_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
    content_text, role,
    content='messages', content_rowid='rowid'
);

CREATE TABLE IF NOT EXISTS run_journal (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    step INTEGER NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('running','completed','failed','cancelled','interrupted')),
    tool TEXT NOT NULL,
    args_hash TEXT NOT NULL,
    idempotent INTEGER NOT NULL DEFAULT 0,
    summary TEXT NOT NULL DEFAULT '',
    ts TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_run_journal_state ON run_journal(state, id);

CREATE TRIGGER IF NOT EXISTS msg_fts_ai AFTER INSERT ON messages BEGIN
    INSERT INTO messages_fts(rowid, content_text, role)
    VALUES (new.rowid, json_extract(new.content_json, '$.content'), new.role);
END;
CREATE TRIGGER IF NOT EXISTS msg_fts_ad AFTER DELETE ON messages BEGIN
    INSERT INTO messages_fts(messages_fts, rowid, content_text, role)
    VALUES ('delete', old.rowid, json_extract(old.content_json, '$.content'), old.role);
END;
"""


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _deep_merge(base: dict[str, Any], over: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


class Store:
    """Thread-safe wrapper around one SQLite connection. Call from worker threads."""

    def __init__(
        self,
        path: Path | str,
        *,
        head_store: tuple[Any, Any] | None = None,
    ) -> None:
        self._lock = threading.Lock()
        self._path = Path(path) if str(path) != ":memory:" else None
        self.recovered_from_backup = False
        self.recovery_detail = ""
        if self._path is not None and self._path.exists() and self._path.stat().st_size > 0:
            self._check_or_restore(self._path)
        self._db = self._connect(path)
        self._migrate()
        self._key = self._load_audit_key()
        self._head_store = head_store if head_store is not None else self._default_head_store(path)
        if self._path is not None:
            self._maybe_daily_backup()

    @staticmethod
    def _connect(path: Path | str) -> sqlite3.Connection:
        db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        if str(path) != ":memory:":
            db.execute("PRAGMA journal_mode = WAL")
        return db

    @staticmethod
    def _backups_dir(db_path: Path) -> Path:
        return db_path.parent / "backups"

    @classmethod
    def _latest_valid_backup(cls, db_path: Path) -> Path | None:
        bdir = cls._backups_dir(db_path)
        if not bdir.is_dir():
            return None
        for cand in sorted(bdir.glob(f"{db_path.stem}-*.db"), key=lambda p: p.stat().st_mtime, reverse=True):
            try:
                conn = sqlite3.connect(f"file:{cand.as_posix()}?mode=ro", uri=True)
                try:
                    ok = conn.execute("PRAGMA quick_check").fetchall() == [("ok",)]
                finally:
                    conn.close()
                if ok:
                    return cand
            except sqlite3.DatabaseError:
                continue
        return None

    def _check_or_restore(self, db_path: Path) -> None:
        ok = False
        try:
            probe = sqlite3.connect(str(db_path))
            try:
                ok = probe.execute("PRAGMA quick_check").fetchall() == [("ok",)]
                if not ok:
                    ok = probe.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
            finally:
                probe.close()
        except sqlite3.DatabaseError:
            ok = False
        if ok:
            return
        stamp = datetime.now(UTC).strftime("%Y%m%d%H%M%S")
        quarantine = db_path.with_name(f"{db_path.stem}.corrupt.{stamp}.db")
        for suffix in ("", "-wal", "-shm"):
            src = Path(f"{db_path}{suffix}")
            if src.exists():
                dst = Path(f"{quarantine}{suffix}")
                try:
                    src.replace(dst)
                except OSError:
                    pass
        backup = self._latest_valid_backup(db_path)
        if backup is not None:
            shutil.copy2(backup, db_path)
            self.recovered_from_backup = True
            self.recovery_detail = (
                f"Database integrity check failed; quarantined to {quarantine.name} and restored {backup.name}."
            )
            log.error(self.recovery_detail)
        else:
            self.recovered_from_backup = True
            self.recovery_detail = (
                f"Database integrity check failed; quarantined corrupt database to {quarantine.name} "
                "and initialized a clean database."
            )
            log.error(self.recovery_detail)

    def create_backup(self, tag: str | None = None) -> Path | None:
        """Create a consistent SQLite backup using VACUUM INTO and keep at most MAX_ROTATED_BACKUPS."""
        if self._path is None:
            return None
        bdir = self._backups_dir(self._path)
        bdir.mkdir(parents=True, exist_ok=True)
        stamp = tag or datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
        dest = bdir / f"{self._path.stem}-{stamp}.db"
        if dest.exists():
            dest = bdir / f"{self._path.stem}-{stamp}-{int(time.time() * 1000)}.db"
        with self._lock:
            self._db.execute("VACUUM INTO ?", (str(dest),))
        self._prune_backups(bdir, self._path.stem)
        return dest

    @staticmethod
    def _prune_backups(bdir: Path, stem: str) -> None:
        files = sorted(bdir.glob(f"{stem}-*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
        for old in files[MAX_ROTATED_BACKUPS:]:
            old.unlink(missing_ok=True)

    def _maybe_daily_backup(self) -> None:
        assert self._path is not None
        today = datetime.now(UTC).strftime("%Y%m%d")
        bdir = self._backups_dir(self._path)
        if bdir.is_dir() and any(bdir.glob(f"{self._path.stem}-{today}*.db")):
            return
        try:
            self.create_backup(tag=today)
        except sqlite3.DatabaseError:
            log.debug("daily SQLite backup skipped", exc_info=True)

    def _migrate(self) -> None:
        """Versioned schema migrations using PRAGMA user_version (C2.7)."""
        self._db.executescript(_SCHEMA)
        version = int(self._db.execute("PRAGMA user_version").fetchone()[0])
        if version < CURRENT_SCHEMA_VERSION and self._path is not None and self._path.exists():
            try:
                has_tables = bool(self._db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='audit'"
                ).fetchone())
                if has_tables and version > 0:
                    self.create_backup(tag=f"pre-v{CURRENT_SCHEMA_VERSION}")
            except sqlite3.DatabaseError:
                log.debug("pre-migration backup skipped", exc_info=True)
        if version < 1:
            columns = {r["name"] for r in self._db.execute("PRAGMA table_info(audit)").fetchall()}
            if "mac" not in columns:
                self._db.execute("ALTER TABLE audit ADD COLUMN mac TEXT")
            if "engine" not in columns:
                self._db.execute("ALTER TABLE audit ADD COLUMN engine TEXT DEFAULT 'dracula_tools'")
            if "contract_id" not in columns:
                self._db.execute("ALTER TABLE audit ADD COLUMN contract_id TEXT DEFAULT ''")
            self._db.execute("PRAGMA user_version = 1")
            version = 1
        if version < 2:
            self._db.execute(
                "CREATE TABLE IF NOT EXISTS run_journal ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, step INTEGER NOT NULL, "
                "state TEXT NOT NULL CHECK (state IN ('running','completed','failed','cancelled','interrupted')), "
                "tool TEXT NOT NULL, args_hash TEXT NOT NULL, idempotent INTEGER NOT NULL DEFAULT 0, "
                "summary TEXT NOT NULL DEFAULT '', ts TEXT NOT NULL)"
            )
            self._db.execute("CREATE INDEX IF NOT EXISTS idx_run_journal_state ON run_journal(state, id)")
            self._db.execute("PRAGMA user_version = 2")

    def schema_version(self) -> int:
        with self._lock:
            return int(self._db.execute("PRAGMA user_version").fetchone()[0])

    # -- write-ahead run journal (C2.6) ---------------------------------------------------------

    def journal_begin(
        self,
        *,
        run_id: str,
        step: int,
        tool: str,
        args_hash: str,
        idempotent: bool,
        summary: str = "",
    ) -> int:
        ts = now_iso()
        with self._lock:
            cur = self._db.execute(
                "INSERT INTO run_journal(run_id, step, state, tool, args_hash, idempotent, summary, ts) "
                "VALUES(?, ?, 'running', ?, ?, ?, ?, ?)",
                (run_id, step, tool, args_hash, 1 if idempotent else 0, summary[:200], ts),
            )
            return int(cur.lastrowid or 0)

    def journal_finish(self, entry_id: int, state: str) -> None:
        if entry_id <= 0:
            return
        with self._lock:
            self._db.execute("UPDATE run_journal SET state = ? WHERE id = ?", (state, entry_id))

    def reconcile_interrupted_runs(self) -> list[dict[str, Any]]:
        """Mark any 'running' journal entries from an abrupt exit as 'interrupted'."""
        with self._lock:
            rows = [
                dict(r)
                for r in self._db.execute(
                    "SELECT id, run_id, step, tool, args_hash, idempotent, summary, ts "
                    "FROM run_journal WHERE state = 'running' ORDER BY id ASC"
                ).fetchall()
            ]
            if rows:
                self._db.execute("UPDATE run_journal SET state = 'interrupted' WHERE state = 'running'")
        return rows

    @staticmethod
    def _keyring_get_migrated(name: str) -> str | None:
        assert keyring is not None
        val = keyring.get_password(KEYRING_SERVICE, name)
        if val:
            return val
        legacy = keyring.get_password(LEGACY_KEYRING_SERVICE, name)
        if legacy:
            try:
                keyring.set_password(KEYRING_SERVICE, name, legacy)
            except Exception:
                pass
            return legacy
        return None

    @staticmethod
    def _audit_secret_get(name: str, *, vault_dir: Path | None = None) -> str | None:
        if keyring is not None:
            try:
                val = Store._keyring_get_migrated(name)
                if val:
                    return val
            except Exception:
                pass
        from . import secrets

        return secrets.get_vault_value(name, data_dir=vault_dir)

    @staticmethod
    def _audit_secret_set(name: str, value: str, *, vault_dir: Path | None = None) -> None:
        if keyring is not None:
            try:
                keyring.set_password(KEYRING_SERVICE, name, value)
                return
            except Exception:
                pass
        from . import secrets

        secrets.set_vault_value(name, value, data_dir=vault_dir)

    @staticmethod
    def _default_head_store(path: Path | str) -> tuple[Any, Any] | None:
        if str(path) == ":memory:":
            return None
        name = audit_chain.anchor_key_name(path)
        return (
            lambda: Store._audit_secret_get(name),
            lambda val: Store._audit_secret_set(name, val),
        )

    @staticmethod
    def _load_audit_key() -> bytes | None:
        """The audit MAC key from OS keyring or encrypted-file vault fallback (T1.8 / R1.6)."""
        return audit_chain.load_or_create_key(
            lambda: Store._audit_secret_get(audit_chain.KEYRING_USER),
            lambda value: Store._audit_secret_set(audit_chain.KEYRING_USER, value),
        )

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def save_case(self, data: dict[str, Any], case_id: str | None = None,
                  revision: int | None = None) -> dict[str, Any]:
        timestamp = now_iso()
        serialized = json.dumps(data)
        with self._lock:
            if case_id is None:
                case_id = uuid.uuid4().hex[:16]
                self._db.execute("INSERT INTO case_files VALUES (?, 1, ?, ?)", (case_id, serialized, timestamp))
                new_revision = 1
            else:
                result = self._db.execute(
                    "UPDATE case_files SET revision = revision + 1, data_json = ?, updated_at = ? "
                    "WHERE id = ? AND revision = ?", (serialized, timestamp, case_id, revision),
                )
                if result.rowcount == 0:
                    raise ValueError("The case changed or no longer exists. Read the current case before editing.")
                new_revision = revision + 1
        return {"id": case_id, "revision": new_revision, "updated_at": timestamp}

    def get_case(self, case_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._db.execute("SELECT * FROM case_files WHERE id = ?", (case_id,)).fetchone()
        if row is None:
            return None
        return json.loads(row["data_json"]) | {key: row[key] for key in ("id", "revision", "updated_at")}

    def list_cases(self, status: str | None, limit: int) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._db.execute(
                """SELECT id, revision, updated_at,
                   json_extract(data_json, '$.title') AS title,
                   json_extract(data_json, '$.status') AS status,
                   json_extract(data_json, '$.deadline') AS deadline,
                   json_extract(data_json, '$.next_action') AS next_action
                   FROM case_files
                   WHERE ? IS NULL OR json_extract(data_json, '$.status') = ?
                   ORDER BY deadline NULLS LAST, updated_at DESC LIMIT ?""", (status, status, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    # -- settings ---------------------------------------------------------------------------

    def get_settings(self) -> dict[str, Any]:
        with self._lock:
            rows = self._db.execute("SELECT key, value_json FROM settings").fetchall()
        stored = {r["key"]: json.loads(r["value_json"]) for r in rows if r["key"] in DEFAULT_SETTINGS}
        return _deep_merge(DEFAULT_SETTINGS, stored)

    def replace_setting(self, key: str, value: Any) -> None:
        """Overwrite one setting wholesale (update_settings merges, so it cannot remove nested keys)."""
        with self._lock:
            self._db.execute(
                "INSERT INTO settings(key, value_json, updated_at) VALUES(?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
                (key, json.dumps(value), now_iso()),
            )

    def kv_set_item(self, key: str, item: str, present: bool) -> None:
        """Add or remove one name in an internal index."""
        value = self.kv(key)
        if present:
            value[item] = now_iso()
        else:
            value.pop(item, None)
        self.replace_setting(key, value)

    def kv(self, key: str, patch: dict[str, Any] | None = None) -> dict[str, Any]:
        """Internal state that is not a user setting (e.g. model test results). A patch is shallow-merged."""
        with self._lock:
            row = self._db.execute("SELECT value_json FROM settings WHERE key = ?", (key,)).fetchone()
            value: dict[str, Any] = json.loads(row["value_json"]) if row else {}
            if patch is not None:
                value.update(patch)
                self._db.execute(
                    "INSERT INTO settings(key, value_json, updated_at) VALUES(?,?,?) "
                    "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
                    (key, json.dumps(value), now_iso()),
                )
        return value

    def update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        merged = _deep_merge(self.get_settings(), patch)
        ts = now_iso()
        with self._lock:
            self._db.execute("BEGIN")
            try:
                for key in patch:
                    self._db.execute(
                        "INSERT INTO settings(key, value_json, updated_at) VALUES(?,?,?) "
                        "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
                        (key, json.dumps(merged[key]), ts),
                    )
                self._db.execute("COMMIT")
            except Exception:
                self._db.execute("ROLLBACK")
                raise
        return merged

    # -- conversations ------------------------------------------------------------------------

    def current_conversation(self) -> str:
        with self._lock:
            row = self._db.execute("SELECT id FROM conversations ORDER BY updated_at DESC LIMIT 1").fetchone()
        return row["id"] if row else self.new_conversation()

    def new_conversation(self, title: str = "New conversation") -> str:
        cid, ts = uuid.uuid4().hex, now_iso()
        with self._lock:
            self._db.execute(
                "INSERT INTO conversations(id, title, created_at, updated_at) VALUES(?,?,?,?)", (cid, title, ts, ts)
            )
        return cid

    def add_message(
        self, conversation_id: str, message: dict[str, Any], provider: str | None = None, model: str | None = None
    ) -> None:
        ts = now_iso()
        with self._lock:
            self._db.execute("BEGIN")
            try:
                self._db.execute(
                    "INSERT INTO messages(conversation_id, role, content_json, provider, model, created_at) "
                    "VALUES(?,?,?,?,?,?)",
                    (conversation_id, message["role"], json.dumps(message), provider, model, ts),
                )
                if message["role"] == "user":
                    self._db.execute(
                        "UPDATE conversations SET title = CASE WHEN title = 'New conversation' THEN ? ELSE title END, "
                        "updated_at = ? WHERE id = ?",
                        (str(message.get("content", ""))[:80] or "New conversation", ts, conversation_id),
                    )
                else:
                    self._db.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (ts, conversation_id))
                self._db.execute("COMMIT")
            except Exception:
                self._db.execute("ROLLBACK")
                raise

    def get_messages(self, conversation_id: str, limit: int) -> list[dict[str, Any]]:
        """Most recent `limit` messages in chronological order, with provider/model/created_at attached."""
        with self._lock:
            rows = self._db.execute(
                "SELECT content_json, provider, model, created_at FROM messages WHERE conversation_id = ? "
                "ORDER BY id DESC LIMIT ?",
                (conversation_id, limit),
            ).fetchall()
        out = []
        for r in reversed(rows):
            msg = json.loads(r["content_json"])
            msg["_meta"] = {"provider": r["provider"], "model": r["model"], "ts": r["created_at"]}
            out.append(msg)
        return out

    # -- conversation search (FTS5, idea #4) -------------------------------------------------------

    def search_conversations(self, query: str, *, role: str | None = None,
                             limit: int = 20) -> list[dict[str, Any]]:
        limit = max(1, min(limit, 100))
        safe = "".join(c for c in query if c.isalnum() or c in " .-_")[:200].strip()
        if not safe:
            return []
        fts_query = f'"{safe}"'
        params: list[Any] = [fts_query]
        role_clause = ""
        if role:
            role_clause = "AND m.role = ?"
            params.append(role)
        params.append(limit)
        sql = (
            "SELECT m.id, m.conversation_id, m.role, m.content_json, m.created_at, "
            "c.title AS conversation_title "
            "FROM messages m "
            "JOIN messages_fts f ON f.rowid = m.rowid "
            "JOIN conversations c ON c.id = m.conversation_id "
            f"WHERE messages_fts MATCH ? {role_clause} "
            "ORDER BY m.created_at DESC LIMIT ?"
        )
        with self._lock:
            try:
                rows = self._db.execute(sql, params).fetchall()
            except sqlite3.OperationalError:
                return []
        results = []
        for r in rows:
            content = json.loads(r["content_json"]).get("content", "")
            results.append({
                "message_id": r["id"],
                "conversation_id": r["conversation_id"],
                "conversation_title": r["conversation_title"],
                "role": r["role"],
                "content": str(content)[:500],
                "created_at": r["created_at"],
            })
        return results

    def rebuild_messages_fts(self) -> None:
        with self._lock:
            self._db.execute("INSERT INTO messages_fts(messages_fts) VALUES('rebuild')")

    # -- audit (append-only: there is deliberately no update or delete path, SEC-12) ------------

    def add_audit(
        self, *, run_id: str, tool: str, args: dict[str, Any], tier: int, decision: str, decided_by: str,
        status: str, duration_ms: int = 0, error: str | None = None,
        engine: str = "dracula_tools", contract_id: str = "",
    ) -> int:
        """Append one row and seal it (T1.8, T1.9).

        The MAC covers the row's own contents and the previous row's MAC, so it is only correct
        if the row is written under the same lock that read the previous one. Reading the previous
        MAC, inserting, sealing, and updating the anchored head all happen inside `_lock`.
        """
        ts = now_iso()
        args_json = json.dumps(args, default=str)
        with self._lock:
            prev = self._db.execute("SELECT mac FROM audit ORDER BY id DESC LIMIT 1").fetchone()
            prev_mac = (prev["mac"] if prev and prev["mac"] else audit_chain.GENESIS)
            cur = self._db.execute(
                "INSERT INTO audit(ts, run_id, tool, args_json, tier, decision, decided_by, status, "
                "duration_ms, error, engine, contract_id) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (ts, run_id, tool, args_json, tier, decision, decided_by, status,
                 duration_ms, error, engine, contract_id),
            )
            row_id = int(cur.lastrowid or 0)
            if self._key is not None:
                sealed = {"id": row_id, "ts": ts, "run_id": run_id, "tool": tool, "args_json": args_json,
                          "tier": tier, "decision": decision, "decided_by": decided_by, "status": status,
                          "duration_ms": duration_ms, "error": "" if error is None else error}
                mac = audit_chain.compute_mac(prev_mac, sealed, self._key)
                self._db.execute("UPDATE audit SET mac = ? WHERE id = ?", (mac, row_id))
                if self._head_store is not None:
                    audit_chain.save_head(self._head_store[1], mac)
            return row_id

    def verify_audit(self) -> audit_chain.ChainReport:
        """Check the whole chain (plus anchored head if present). This is what `dracula audit verify` reports."""
        with self._lock:
            rows = [dict(r) for r in self._db.execute("SELECT * FROM audit ORDER BY id ASC").fetchall()]
            expected_head = (
                audit_chain.load_head(self._head_store[0])
                if (self._key is not None and self._head_store is not None)
                else None
            )
        return audit_chain.verify_chain(rows, self._key, expected_head=expected_head)

    def query_audit(self, *, limit: int = 50, before_id: int | None = None, tool: str | None = None,
                    min_tier: int | None = None) -> tuple[list[dict[str, Any]], bool]:
        limit = max(1, min(limit, 200))
        where, params = [], []
        if before_id is not None:
            where.append("id < ?"); params.append(before_id)
        if tool:
            where.append("tool LIKE ?"); params.append(f"%{tool}%")
        if min_tier is not None:
            where.append("tier >= ?"); params.append(min_tier)
        sql = "SELECT * FROM audit" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY id DESC LIMIT ?"
        with self._lock:
            rows = self._db.execute(sql, (*params, limit + 1)).fetchall()
        items = [dict(r) | {"args": json.loads(r["args_json"])} for r in rows[:limit]]
        for it in items:
            it.pop("args_json", None)
        return items, len(rows) > limit
