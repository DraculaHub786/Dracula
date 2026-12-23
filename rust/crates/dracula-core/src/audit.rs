//! Tamper-evident HMAC-SHA256 hash-chained audit log.
//!
//! Byte-for-byte compatible with `src/dracula/audit_chain.py` so databases written by
//! Python verify cleanly in Rust and vice versa.

use std::collections::BTreeMap;

use hmac::{Hmac, Mac};
use serde::{Deserialize, Serialize};
use sha2::Sha256;
use subtle::ConstantTimeEq;

type HmacSha256 = Hmac<Sha256>;

pub const GENESIS: &str = "genesis";

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct AuditRow {
    pub id: i64,
    pub ts: String,
    pub run_id: String,
    pub tool: String,
    pub args_json: String,
    pub tier: i64,
    pub decision: String,
    pub decided_by: String,
    pub status: String,
    pub duration_ms: i64,
    pub error: Option<String>,
    pub mac: Option<String>,
    #[serde(default = "default_engine")]
    pub engine: String,
    #[serde(default)]
    pub contract_id: String,
}

fn default_engine() -> String {
    "dracula_tools".to_string()
}

/// Canonical JSON matching Python `json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)`.
pub fn canonical(row: &AuditRow) -> String {
    let mut map: BTreeMap<&'static str, serde_json::Value> = BTreeMap::new();
    map.insert("args_json", serde_json::Value::String(row.args_json.clone()));
    map.insert("decided_by", serde_json::Value::String(row.decided_by.clone()));
    map.insert("decision", serde_json::Value::String(row.decision.clone()));
    map.insert("duration_ms", serde_json::Value::from(row.duration_ms));
    map.insert(
        "error",
        serde_json::Value::String(row.error.clone().unwrap_or_default()),
    );
    map.insert("id", serde_json::Value::from(row.id));
    map.insert("run_id", serde_json::Value::String(row.run_id.clone()));
    map.insert("status", serde_json::Value::String(row.status.clone()));
    map.insert("tier", serde_json::Value::from(row.tier));
    map.insert("tool", serde_json::Value::String(row.tool.clone()));
    map.insert("ts", serde_json::Value::String(row.ts.clone()));
    serde_json::to_string(&map).expect("canonical audit JSON serialization cannot fail")
}

pub fn compute_mac(prev_mac: &str, row: &AuditRow, key: &[u8]) -> String {
    let msg = format!("{prev_mac}\n{}", canonical(row));
    let mut mac = HmacSha256::new_from_slice(key).expect("HMAC accepts any key length");
    mac.update(msg.as_bytes());
    hex::encode(mac.finalize().into_bytes())
}

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct ChainReport {
    pub total: usize,
    pub sealed: usize,
    pub unsealed: usize,
    pub first_bad_id: Option<i64>,
    pub reason: String,
}

impl ChainReport {
    pub fn ok(&self) -> bool {
        self.first_bad_id.is_none() && self.unsealed == 0 && self.total > 0
    }

    pub fn intact(&self) -> bool {
        self.first_bad_id.is_none()
    }
}

pub fn verify_chain(rows: &[AuditRow], key: Option<&[u8]>, expected_head: Option<&str>) -> ChainReport {
    let mut report = ChainReport {
        total: rows.len(),
        ..Default::default()
    };
    let Some(key) = key else {
        report.unsealed = rows.len();
        report.reason = "No audit key is available, so no MAC can be checked.".into();
        return report;
    };

    let mut prev_mac = GENESIS.to_string();
    for row in rows {
        let stored = row.mac.as_deref().unwrap_or("");
        if stored.is_empty() {
            report.unsealed += 1;
            if report.sealed > 0 {
                report.first_bad_id = Some(row.id);
                report.reason =
                    "this row has no MAC although earlier rows do, so it was not written normally"
                        .into();
                return report;
            }
            prev_mac = GENESIS.to_string();
            continue;
        }
        let expected = compute_mac(&prev_mac, row, key);
        if expected.as_bytes().ct_eq(stored.as_bytes()).unwrap_u8() != 1 {
            report.first_bad_id = Some(row.id);
            report.reason =
                "this row's MAC does not match its contents, so it or the row before it was altered"
                    .into();
            return report;
        }
        report.sealed += 1;
        prev_mac = stored.to_string();
    }

    if let Some(head) = expected_head.filter(|h| !h.is_empty()) {
        if prev_mac != head {
            report.first_bad_id = Some(rows.last().map(|r| r.id).unwrap_or(0));
            report.reason =
                "audit log appears truncated: tail MAC does not match the anchored head".into();
        }
    }
    report
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sample_row(id: i64) -> AuditRow {
        AuditRow {
            id,
            ts: "2026-12-23T10:00:00.000Z".into(),
            run_id: "r1".into(),
            tool: "system_status".into(),
            args_json: "{}".into(),
            tier: 0,
            decision: "allow".into(),
            decided_by: "policy".into(),
            status: "ok".into(),
            duration_ms: 12,
            error: None,
            mac: None,
            engine: "dracula_tools".into(),
            contract_id: "c1".into(),
        }
    }

    #[test]
    fn chain_detects_tampering_and_truncation() {
        let key = b"0123456789abcdef0123456789abcdef";
        let mut r1 = sample_row(1);
        let m1 = compute_mac(GENESIS, &r1, key);
        assert_eq!(
            m1,
            "56b3ce0f01daf1e81866ce26a4c7f5b2a9ffb478cade56179e620dd62cf4f92d",
            "must match Python audit_chain.compute_mac byte-for-byte"
        );
        r1.mac = Some(m1.clone());

        let mut r2 = sample_row(2);
        r2.tool = "apps_open".into();
        let m2 = compute_mac(&m1, &r2, key);
        r2.mac = Some(m2.clone());

        assert!(verify_chain(&[r1.clone(), r2.clone()], Some(key), Some(&m2)).ok());
        assert!(!verify_chain(&[r1.clone()], Some(key), Some(&m2)).intact());

        r2.tool = "shell_run".into();
        let rep = verify_chain(&[r1, r2], Some(key), None);
        assert_eq!(rep.first_bad_id, Some(2));
    }
}
