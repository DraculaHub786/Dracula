//! Unified SQLite-backed TimerManager matching legacy `src/dracula/timers.py` schema (D-06).

use std::path::Path;
use std::sync::Mutex;
use std::time::{SystemTime, UNIX_EPOCH};

use chrono::{SecondsFormat, Utc};
use rusqlite::{params, Connection};
use serde::{Deserialize, Serialize};
use thiserror::Error;
use uuid::Uuid;

const SCHEMA_SQL: &str = r#"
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
"#;

#[derive(Debug, Error)]
pub enum TimerError {
    #[error("sqlite error: {0}")]
    Sqlite(#[from] rusqlite::Error),
    #[error("lock poisoned")]
    Lock,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TimerRecord {
    pub id: String,
    pub label: String,
    pub fire_at: f64,
    pub duration_s: f64,
    pub remaining_s: f64,
    pub created_at: String,
}

fn now_unix() -> f64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0)
}

fn now_iso() -> String {
    Utc::now().to_rfc3339_opts(SecondsFormat::Secs, true)
}

pub struct TimerManager {
    conn: Mutex<Connection>,
}

impl TimerManager {
    pub fn open(path: impl AsRef<Path>) -> Result<Self, TimerError> {
        let conn = Connection::open(path)?;
        conn.pragma_update(None, "journal_mode", "WAL")?;
        Self::init(conn)
    }

    pub fn in_memory() -> Result<Self, TimerError> {
        let conn = Connection::open_in_memory()?;
        Self::init(conn)
    }

    fn init(conn: Connection) -> Result<Self, TimerError> {
        conn.execute_batch(SCHEMA_SQL)?;
        Ok(Self { conn: Mutex::new(conn) })
    }

    pub fn set_timer(&self, label: &str, duration_s: f64) -> Result<TimerRecord, TimerError> {
        let dur = duration_s.max(1.0);
        let id = Uuid::new_v4().simple().to_string()[..12].to_string();
        let created_at = now_iso();
        let fire_at = now_unix() + dur;
        let conn = self.conn.lock().map_err(|_| TimerError::Lock)?;
        conn.execute(
            "INSERT INTO timers(id, label, fire_at, duration_s, created_at, fired) VALUES(?1, ?2, ?3, ?4, ?5, 0)",
            params![id, label, fire_at, dur, created_at],
        )?;
        Ok(TimerRecord {
            id,
            label: label.to_string(),
            fire_at,
            duration_s: dur,
            remaining_s: dur,
            created_at,
        })
    }

    pub fn list_active(&self) -> Result<Vec<TimerRecord>, TimerError> {
        let conn = self.conn.lock().map_err(|_| TimerError::Lock)?;
        let now = now_unix();
        let mut stmt = conn.prepare(
            "SELECT id, label, fire_at, duration_s, created_at FROM timers WHERE fired = 0 ORDER BY fire_at ASC",
        )?;
        let rows = stmt.query_map([], |r| {
            let fire_at: f64 = r.get(2)?;
            Ok(TimerRecord {
                id: r.get(0)?,
                label: r.get(1)?,
                fire_at,
                duration_s: r.get(3)?,
                remaining_s: (fire_at - now).max(0.0),
                created_at: r.get(4)?,
            })
        })?;
        Ok(rows.collect::<Result<Vec<_>, _>>()?)
    }

    pub fn cancel(&self, id: &str) -> Result<bool, TimerError> {
        let conn = self.conn.lock().map_err(|_| TimerError::Lock)?;
        let changed = conn.execute("UPDATE timers SET fired = 1 WHERE id = ?1 AND fired = 0", params![id])?;
        Ok(changed > 0)
    }

    pub fn pop_due(&self) -> Result<Vec<TimerRecord>, TimerError> {
        let conn = self.conn.lock().map_err(|_| TimerError::Lock)?;
        let now = now_unix();
        let mut stmt = conn.prepare(
            "SELECT id, label, fire_at, duration_s, created_at FROM timers WHERE fired = 0 AND fire_at <= ?1 ORDER BY fire_at ASC",
        )?;
        let due = stmt
            .query_map(params![now], |r| {
                let fire_at: f64 = r.get(2)?;
                Ok(TimerRecord {
                    id: r.get(0)?,
                    label: r.get(1)?,
                    fire_at,
                    duration_s: r.get(3)?,
                    remaining_s: 0.0,
                    created_at: r.get(4)?,
                })
            })?
            .collect::<Result<Vec<_>, _>>()?;
        for t in &due {
            conn.execute("UPDATE timers SET fired = 1 WHERE id = ?1", params![t.id])?;
        }
        Ok(due)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn timer_persists_lists_and_cancels() {
        let tm = TimerManager::in_memory().unwrap();
        let t = tm.set_timer("Tea", 120.0).unwrap();
        assert_eq!(tm.list_active().unwrap().len(), 1);
        assert!(tm.cancel(&t.id).unwrap());
        assert!(tm.list_active().unwrap().is_empty());
    }
}
