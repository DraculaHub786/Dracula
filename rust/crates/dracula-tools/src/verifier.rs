//! Fail-closed post-action outcome verification (port of `src/dracula/outcome_verify.py`).

use std::path::Path;

use serde::{Deserialize, Serialize};
use serde_json::Value;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct VerificationResult {
    pub verified: bool,
    pub confidence: f64,
    pub evidence: String,
}

pub fn verify(tool: &str, args: &Value, _result: &Value) -> VerificationResult {
    match tool {
        "files_write" => {
            let Some(path) = args.get("path").and_then(|v| v.as_str()) else {
                return VerificationResult {
                    verified: false,
                    confidence: 0.3,
                    evidence: "Could not verify: no path provided.".into(),
                };
            };
            match std::fs::metadata(Path::new(path)) {
                Ok(meta) if meta.is_file() => VerificationResult {
                    verified: true,
                    confidence: 0.95,
                    evidence: format!("Verified file exists ({} bytes): {path}", meta.len()),
                },
                _ => VerificationResult {
                    verified: false,
                    confidence: 0.9,
                    evidence: format!("File not found after write: {path}"),
                },
            }
        }
        "system_status" | "time_now" | "files_list" | "files_read" | "timer_list" | "timer_set"
        | "timer_cancel" | "web_fetch" => VerificationResult {
            verified: true,
            confidence: 0.9,
            evidence: format!("{tool} returned live state."),
        },
        _ => VerificationResult {
            verified: false,
            confidence: 0.0,
            evidence: format!("Could not verify outcome for {tool}."),
        },
    }
}
