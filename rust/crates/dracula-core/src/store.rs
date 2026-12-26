//! Thread-safe SQLite store matching legacy `src/dracula/store.py` schema (`user_version = 2`).

use std::path::Path;
use std::sync::Mutex;

use chrono::{SecondsFormat, Utc};
use rusqlite::{params, Connection, OptionalExtension};
use serde_json::{json, Value};
use thiserror::Error;
use uuid::Uuid;

use crate::audit::{compute_mac, verify_chain, AuditRow, ChainReport, GENESIS};

pub const CURRENT_SCHEMA_VERSION: i32 = 2;

const SCHEMA_SQL: &str = r#"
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
"#;

#[derive(Debug, Error)]
pub enum StoreError {
    #[error("sqlite error: {0}")]
    Sqlite(#[from] rusqlite::Error),
    #[error("json error: {0}")]
    Json(#[from] serde_json::Error),
    #[error("lock poisoned")]
    Lock,
}

pub fn now_iso() -> String {
    Utc::now().to_rfc3339_opts(SecondsFormat::Millis, true)
}

pub fn default_settings() -> Value {
    json!({
        "onboarding_complete": false,
        "assistant_name": "Dracula",
        "privacy_mode": "hybrid",
        "routing": { "mode": "auto", "order": ["gemini", "nvidia"], "manual_provider": null },
        "models": {},
        "voice": {
            "speak": true,
            "auto_send": false,
            "quiet_ms": 1200,
            "wake_word": true,
            "wake_sensitivity": 0.5,
            "wake_keys": "ctrl+alt+j",
            "ptt_keys": "ctrl+space",
            "wake_ack": true,
            "wake_reply": "Yes?",
            "wake_aliases": ["dracula"],
            "language": "auto",
            "stt_model": "base",
            "corrections": {},
            "trained_at": null,
            "tts_voice": "",
            "wake_listen": true,
            "listen_window_s": 8,
            "listen_pause_s": 1.2,
            "stt_engine": "gemini",
            "stt_cloud_model": "gemini-flash-lite-latest",
            "tts_engine": "system",
            "tts_cloud_model": "",
            "tts_cloud_voice": ""
        },
        "background": { "keep_running": true, "start_at_login": false },
        "max_steps": 25,
        "autonomy": "trusted",
        "theme": "dracula",
        "email": { "address": "", "imap_host": "", "imap_port": 993, "smtp_host": "", "smtp_port": 465 },
        "mcp_servers": {},
        "custom_providers": {}
    })
}

fn deep_merge(base: &mut Value, over: &Value) {
    match (base, over) {
        (Value::Object(b), Value::Object(o)) => {
            for (k, v) in o {
                match b.get_mut(k) {
                    Some(existing) if existing.is_object() && v.is_object() => deep_merge(existing, v),
                    _ => {
                        b.insert(k.clone(), v.clone());
                    }
                }
            }
        }
        (b, o) => *b = o.clone(),
    }
}

pub struct Store {
    conn: Mutex<Connection>,
    audit_key: Option<Vec<u8>>,
}

impl Store {
    pub fn open(path: impl AsRef<Path>, audit_key: Option<Vec<u8>>) -> Result<Self, StoreError> {
        let p = path.as_ref();
        if let Some(parent) = p.parent() {
            if !parent.as_os_str().is_empty() {
                let _ = std::fs::create_dir_all(parent);
            }
        }
        let conn = Connection::open(p)?;
        Self::init(conn, audit_key)
    }

    pub fn in_memory(audit_key: Option<Vec<u8>>) -> Result<Self, StoreError> {
        let conn = Connection::open_in_memory()?;
        Self::init(conn, audit_key)
    }

    fn init(conn: Connection, audit_key: Option<Vec<u8>>) -> Result<Self, StoreError> {
        conn.pragma_update(None, "journal_mode", "WAL")?;
        conn.pragma_update(None, "foreign_keys", "ON")?;
        conn.execute_batch(SCHEMA_SQL)?;
        let ver: i32 = conn.query_row("PRAGMA user_version", [], |r| r.get(0))?;
        if ver < CURRENT_SCHEMA_VERSION {
            conn.pragma_update(None, "user_version", CURRENT_SCHEMA_VERSION)?;
        }
        Ok(Self {
            conn: Mutex::new(conn),
            audit_key,
        })
    }

    pub fn get_settings(&self) -> Result<Value, StoreError> {
        let conn = self.conn.lock().map_err(|_| StoreError::Lock)?;
        let mut settings = default_settings();
        let mut stmt = conn.prepare("SELECT key, value_json FROM settings")?;
        let rows = stmt.query_map([], |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)))?;
        for row in rows {
            let (k, raw) = row?;
            if let Ok(parsed) = serde_json::from_str::<Value>(&raw) {
                let patch = json!({ k: parsed });
                deep_merge(&mut settings, &patch);
            }
        }
        Ok(settings)
    }

    pub fn update_settings(&self, patch: &Value) -> Result<Value, StoreError> {
        let obj = match patch.as_object() {
            Some(o) => o,
            None => return self.get_settings(),
        };
        let mut current = self.get_settings()?;
        deep_merge(&mut current, patch);
        let conn = self.conn.lock().map_err(|_| StoreError::Lock)?;
        let ts = now_iso();
        for key in obj.keys() {
            if let Some(val) = current.get(key) {
                let serialized = serde_json::to_string(val)?;
                conn.execute(
                    "INSERT INTO settings(key, value_json, updated_at) VALUES(?1, ?2, ?3)
                     ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
                    params![key, serialized, ts],
                )?;
            }
        }
        Ok(current)
    }

    pub fn new_conversation(&self, title: &str) -> Result<String, StoreError> {
        let conn = self.conn.lock().map_err(|_| StoreError::Lock)?;
        let id = Uuid::new_v4().simple().to_string();
        let ts = now_iso();
        conn.execute(
            "INSERT INTO conversations(id, title, created_at, updated_at) VALUES(?1, ?2, ?3, ?4)",
            params![id, title, ts, ts],
        )?;
        Ok(id)
    }

    pub fn append_message(
        &self,
        conv_id: &str,
        role: &str,
        content: &str,
        provider: Option<&str>,
        model: Option<&str>,
    ) -> Result<i64, StoreError> {
        let conn = self.conn.lock().map_err(|_| StoreError::Lock)?;
        let ts = now_iso();
        let content_json = serde_json::to_string(&json!({ "content": content }))?;
        conn.execute(
            "INSERT INTO messages(conversation_id, role, content_json, provider, model, created_at)
             VALUES(?1, ?2, ?3, ?4, ?5, ?6)",
            params![conv_id, role, content_json, provider, model, ts],
        )?;
        let id = conn.last_insert_rowid();
        conn.execute(
            "UPDATE conversations SET updated_at = ?1 WHERE id = ?2",
            params![ts, conv_id],
        )?;
        Ok(id)
    }

    pub fn latest_history(&self, limit: usize) -> Result<(Option<String>, Vec<Value>), StoreError> {
        let conn = self.conn.lock().map_err(|_| StoreError::Lock)?;
        let conv_id: Option<String> = conn
            .query_row(
                "SELECT id FROM conversations ORDER BY updated_at DESC LIMIT 1",
                [],
                |r| r.get(0),
            )
            .optional()?;
        let Some(cid) = conv_id else {
            return Ok((None, Vec::new()));
        };
        let lim = limit.clamp(1, 200) as i64;
        let mut stmt = conn.prepare(
            "SELECT role, content_json, provider, model, created_at
             FROM messages
             WHERE conversation_id = ?1 AND role IN ('user','assistant')
             ORDER BY id DESC
             LIMIT ?2",
        )?;
        let mut items: Vec<Value> = stmt
            .query_map(params![cid, lim], |r| {
                Ok((
                    r.get::<_, String>(0)?,
                    r.get::<_, String>(1)?,
                    r.get::<_, Option<String>>(2)?,
                    r.get::<_, Option<String>>(3)?,
                    r.get::<_, String>(4)?,
                ))
            })?
            .collect::<Result<Vec<_>, _>>()?
            .into_iter()
            .map(|(role, content_json, provider, model, ts)| {
                let text = serde_json::from_str::<Value>(&content_json)
                    .ok()
                    .and_then(|v| v.get("content").and_then(|c| c.as_str()).map(str::to_string))
                    .unwrap_or_default();
                json!({
                    "role": role,
                    "text": text,
                    "provider": provider,
                    "model": model,
                    "ts": ts,
                })
            })
            .collect();
        items.reverse();
        Ok((Some(cid), items))
    }

    /// Append-only audit log entry sealed with HMAC-SHA256 chaining if an audit key is present.
    #[allow(clippy::too_many_arguments)]
    pub fn append_audit(
        &self,
        run_id: &str,
        tool: &str,
        args_json: &str,
        tier: i64,
        decision: &str,
        decided_by: &str,
        status: &str,
        duration_ms: i64,
        error: Option<&str>,
        engine: &str,
        contract_id: &str,
    ) -> Result<i64, StoreError> {
        let conn = self.conn.lock().map_err(|_| StoreError::Lock)?;
        let ts = now_iso();
        let prev_mac: String = conn
            .query_row(
                "SELECT mac FROM audit WHERE mac IS NOT NULL AND mac != '' ORDER BY id DESC LIMIT 1",
                [],
                |r| r.get(0),
            )
            .optional()?
            .unwrap_or_else(|| GENESIS.to_string());

        conn.execute(
            "INSERT INTO audit(ts, run_id, tool, args_json, tier, decision, decided_by, status, duration_ms, error, mac, engine, contract_id)
             VALUES(?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, NULL, ?11, ?12)",
            params![
                ts,
                run_id,
                tool,
                args_json,
                tier,
                decision,
                decided_by,
                status,
                duration_ms,
                error,
                engine,
                contract_id
            ],
        )?;
        let id = conn.last_insert_rowid();
        if let Some(key) = self.audit_key.as_deref() {
            let row = AuditRow {
                id,
                ts,
                run_id: run_id.into(),
                tool: tool.into(),
                args_json: args_json.into(),
                tier,
                decision: decision.into(),
                decided_by: decided_by.into(),
                status: status.into(),
                duration_ms,
                error: error.map(str::to_string),
                mac: None,
                engine: engine.into(),
                contract_id: contract_id.into(),
            };
            let mac = compute_mac(&prev_mac, &row, key);
            conn.execute("UPDATE audit SET mac = ?1 WHERE id = ?2", params![mac, id])?;
        }
        Ok(id)
    }

    pub fn query_audit(
        &self,
        before_id: Option<i64>,
        tool: Option<&str>,
        min_tier: Option<i64>,
        limit: usize,
    ) -> Result<(Vec<AuditRow>, bool), StoreError> {
        let conn = self.conn.lock().map_err(|_| StoreError::Lock)?;
        let lim = limit.clamp(1, 200) as i64;
        let mut stmt = conn.prepare(
            "SELECT id, ts, run_id, tool, args_json, tier, decision, decided_by, status, duration_ms, error, mac, engine, contract_id
             FROM audit
             WHERE (?1 IS NULL OR id < ?1)
               AND (?2 IS NULL OR tool = ?2)
               AND (?3 IS NULL OR tier >= ?3)
             ORDER BY id DESC
             LIMIT ?4",
        )?;
        let rows = stmt.query_map(params![before_id, tool, min_tier, lim + 1], |r| {
            Ok(AuditRow {
                id: r.get(0)?,
                ts: r.get(1)?,
                run_id: r.get(2)?,
                tool: r.get(3)?,
                args_json: r.get(4)?,
                tier: r.get(5)?,
                decision: r.get(6)?,
                decided_by: r.get(7)?,
                status: r.get(8)?,
                duration_ms: r.get(9)?,
                error: r.get(10)?,
                mac: r.get(11)?,
                engine: r.get::<_, Option<String>>(12)?.unwrap_or_else(|| "dracula_tools".into()),
                contract_id: r.get::<_, Option<String>>(13)?.unwrap_or_default(),
            })
        })?;
        let mut items = Vec::new();
        for row in rows {
            items.push(row?);
        }
        let has_more = items.len() > lim as usize;
        items.truncate(lim as usize);
        Ok((items, has_more))
    }

    pub fn verify_audit_chain(&self, expected_head: Option<&str>) -> Result<ChainReport, StoreError> {
        let conn = self.conn.lock().map_err(|_| StoreError::Lock)?;
        let mut stmt = conn.prepare(
            "SELECT id, ts, run_id, tool, args_json, tier, decision, decided_by, status, duration_ms, error, mac, engine, contract_id
             FROM audit ORDER BY id ASC",
        )?;
        let rows = stmt
            .query_map([], |r| {
                Ok(AuditRow {
                    id: r.get(0)?,
                    ts: r.get(1)?,
                    run_id: r.get(2)?,
                    tool: r.get(3)?,
                    args_json: r.get(4)?,
                    tier: r.get(5)?,
                    decision: r.get(6)?,
                    decided_by: r.get(7)?,
                    status: r.get(8)?,
                    duration_ms: r.get(9)?,
                    error: r.get(10)?,
                    mac: r.get(11)?,
                    engine: r.get::<_, Option<String>>(12)?.unwrap_or_else(|| "dracula_tools".into()),
                    contract_id: r.get::<_, Option<String>>(13)?.unwrap_or_default(),
                })
            })?
            .collect::<Result<Vec<_>, _>>()?;
        Ok(verify_chain(&rows, self.audit_key.as_deref(), expected_head))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn store_persists_settings_conversations_and_verifies_audit_chain() {
        let key = b"super-secret-test-key-32-bytes!!".to_vec();
        let store = Store::in_memory(Some(key)).unwrap();
        let merged = store.update_settings(&json!({ "autonomy": "trusted", "voice": { "quiet_ms": 900 } })).unwrap();
        assert_eq!(merged["autonomy"], "trusted");
        assert_eq!(merged["voice"]["quiet_ms"], 900);
        assert_eq!(merged["voice"]["speak"], true);

        let cid = store.new_conversation("Test").unwrap();
        assert!(!cid.is_empty());

        let id1 = store.append_audit("run1", "system_status", "{}", 0, "allow", "policy", "ok", 5, None, "dracula_tools", "c1").unwrap();
        let id2 = store.append_audit("run1", "apps_open", r#"{"app":"chrome"}"#, 1, "allow", "policy", "ok", 14, None, "dracula_tools", "c1").unwrap();
        assert!(id2 > id1);

        let (items, has_more) = store.query_audit(None, None, None, 10).unwrap();
        assert_eq!(items.len(), 2);
        assert!(!has_more);
        assert!(store.verify_audit_chain(None).unwrap().ok());
    }
}
