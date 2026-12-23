//! Pure-Rust allowlisted tools registry, policy/contract execution helpers, and Phase 3 subsystems.

pub mod native_host;
pub mod net_guard;
pub mod py_bridge;
pub mod timers;
pub mod verifier;

use std::collections::BTreeSet;
use std::path::Path;
use std::sync::Arc;

use chrono::Local;
use dracula_core::effects::Effect;
use dracula_core::policy::{is_sensitive_path, is_system_path, Tier};
use serde_json::{json, Value};
use sysinfo::System;

use crate::timers::TimerManager;

#[derive(Debug, Clone)]
pub struct ToolMeta {
    pub name: &'static str,
    pub description: &'static str,
    pub tier: Tier,
    pub module: &'static str,
    pub effects: &'static [Effect],
    pub sensitive: bool,
    pub taints_run: bool,
}

/// Core pure-Rust allowlisted tools implemented in Phase 3 (zero fake stubs).
pub const CORE_TOOLS: &[ToolMeta] = &[
    ToolMeta {
        name: "system_status",
        description: "Read CPU, memory, and OS status.",
        tier: Tier::T0,
        module: "system",
        effects: &[Effect::Read],
        sensitive: false,
        taints_run: false,
    },
    ToolMeta {
        name: "time_now",
        description: "Read current local date and time.",
        tier: Tier::T0,
        module: "system",
        effects: &[Effect::Read],
        sensitive: false,
        taints_run: false,
    },
    ToolMeta {
        name: "files_list",
        description: "List entries in a non-sensitive directory.",
        tier: Tier::T0,
        module: "files",
        effects: &[Effect::Read],
        sensitive: false,
        taints_run: false,
    },
    ToolMeta {
        name: "files_read",
        description: "Read text from a non-sensitive file (marks run tainted).",
        tier: Tier::T0,
        module: "files",
        effects: &[Effect::Read],
        sensitive: false,
        taints_run: true,
    },
    ToolMeta {
        name: "files_write",
        description: "Write text to a non-sensitive, non-system file (restricted; always confirms).",
        tier: Tier::T2,
        module: "files",
        effects: &[Effect::SystemChange],
        sensitive: true,
        taints_run: false,
    },
    ToolMeta {
        name: "web_fetch",
        description: "Fetch text from a public HTTP(S) URL with SSRF pinning (marks run tainted).",
        tier: Tier::T0,
        module: "web",
        effects: &[Effect::Read, Effect::Navigate],
        sensitive: false,
        taints_run: true,
    },
    ToolMeta {
        name: "timer_set",
        description: "Create a SQLite-persisted countdown timer.",
        tier: Tier::T1,
        module: "timers",
        effects: &[Effect::SystemChange],
        sensitive: false,
        taints_run: false,
    },
    ToolMeta {
        name: "timer_list",
        description: "List active countdown timers.",
        tier: Tier::T0,
        module: "timers",
        effects: &[Effect::Read],
        sensitive: false,
        taints_run: false,
    },
    ToolMeta {
        name: "timer_cancel",
        description: "Cancel an active countdown timer by id.",
        tier: Tier::T1,
        module: "timers",
        effects: &[Effect::SystemChange],
        sensitive: false,
        taints_run: false,
    },
];

pub fn lookup(name: &str) -> Option<&'static ToolMeta> {
    CORE_TOOLS.iter().find(|t| t.name == name)
}

pub fn effects_set(meta: &ToolMeta) -> BTreeSet<Effect> {
    meta.effects.iter().copied().collect()
}

pub fn tool_parameters(name: &str) -> Value {
    match name {
        "system_status" | "time_now" | "timer_list" => json!({ "type": "object", "properties": {} }),
        "files_list" => json!({
            "type": "object",
            "properties": { "path": { "type": "string", "description": "Directory path to list." } },
        }),
        "files_read" => json!({
            "type": "object",
            "properties": {
                "path": { "type": "string", "description": "File path to read." },
                "max_bytes": { "type": "integer", "description": "Maximum bytes to read (default 65536)." }
            },
            "required": ["path"],
        }),
        "files_write" => json!({
            "type": "object",
            "properties": {
                "path": { "type": "string", "description": "Destination file path." },
                "content": { "type": "string", "description": "UTF-8 text content to write." }
            },
            "required": ["path", "content"],
        }),
        "web_fetch" => json!({
            "type": "object",
            "properties": { "url": { "type": "string", "description": "Public HTTP(S) URL." } },
            "required": ["url"],
        }),
        "timer_set" => json!({
            "type": "object",
            "properties": {
                "label": { "type": "string", "description": "Label for the countdown timer." },
                "duration_s": { "type": "number", "description": "Countdown length in seconds." }
            },
            "required": ["duration_s"],
        }),
        "timer_cancel" => json!({
            "type": "object",
            "properties": { "id": { "type": "string", "description": "Timer id to cancel." } },
            "required": ["id"],
        }),
        _ => json!({ "type": "object", "properties": {} }),
    }
}

pub fn tool_info_json() -> Vec<Value> {
    CORE_TOOLS
        .iter()
        .map(|t| {
            json!({
                "name": t.name,
                "description": t.description,
                "tier": t.tier as u8,
                "module": t.module,
            })
        })
        .collect()
}

pub async fn execute(tool_name: &str, args: &Value, timers: &Arc<TimerManager>) -> Result<Value, String> {
    match tool_name {
        "system_status" => {
            let mut sys = System::new_all();
            sys.refresh_cpu_usage();
            sys.refresh_memory();
            Ok(json!({
                "os": std::env::consts::OS,
                "arch": std::env::consts::ARCH,
                "cpu_percent": (sys.global_cpu_usage() as f64 * 10.0).round() / 10.0,
                "ram_used_gb": (sys.used_memory() as f64 / 1_073_741_824.0 * 100.0).round() / 100.0,
                "ram_total_gb": (sys.total_memory() as f64 / 1_073_741_824.0 * 100.0).round() / 100.0,
            }))
        }
        "time_now" => Ok(json!({
            "local": Local::now().to_rfc3339(),
        })),
        "files_list" => {
            let raw = args.get("path").and_then(|v| v.as_str()).unwrap_or(".");
            if is_sensitive_path(raw) {
                return Err("Refused: sensitive path.".into());
            }
            let mut entries = Vec::new();
            let rd = std::fs::read_dir(raw).map_err(|e| format!("Cannot list directory: {e}"))?;
            for entry in rd.take(200).flatten() {
                entries.push(entry.file_name().to_string_lossy().into_owned());
            }
            entries.sort();
            Ok(json!({ "path": raw, "entries": entries }))
        }
        "files_read" => {
            let raw = args.get("path").and_then(|v| v.as_str()).ok_or("Missing path argument.")?;
            if is_sensitive_path(raw) {
                return Err("Refused: sensitive path.".into());
            }
            let bytes = std::fs::read(raw).map_err(|e| format!("Cannot read file: {e}"))?;
            let max = args.get("max_bytes").and_then(|v| v.as_u64()).unwrap_or(65_536) as usize;
            let text = String::from_utf8_lossy(&bytes[..bytes.len().min(max)]).into_owned();
            Ok(json!({ "path": raw, "untrusted_content": text, "truncated": bytes.len() > max }))
        }
        "files_write" => {
            let raw = args.get("path").and_then(|v| v.as_str()).ok_or("Missing path argument.")?;
            let content = args.get("content").and_then(|v| v.as_str()).ok_or("Missing content argument.")?;
            if is_sensitive_path(raw) || is_system_path(Path::new(raw)) {
                return Err("Refused: sensitive or system path.".into());
            }
            if let Some(parent) = Path::new(raw).parent() {
                if !parent.as_os_str().is_empty() {
                    std::fs::create_dir_all(parent).map_err(|e| format!("Cannot create parent dir: {e}"))?;
                }
            }
            std::fs::write(raw, content).map_err(|e| format!("Cannot write file: {e}"))?;
            Ok(json!({ "path": raw, "bytes": content.len() }))
        }
        "web_fetch" => {
            let url = args.get("url").and_then(|v| v.as_str()).ok_or("Missing url argument.")?;
            let (final_url, status, body) = net_guard::safe_fetch_text(url, 65_536)
                .await
                .map_err(|e| e.to_string())?;
            Ok(json!({ "url": final_url, "status": status, "untrusted_content": body }))
        }
        "timer_set" => {
            let label = args.get("label").and_then(|v| v.as_str()).unwrap_or("Timer");
            let dur = args.get("duration_s").or_else(|| args.get("seconds")).and_then(|v| v.as_f64()).unwrap_or(60.0);
            let rec = timers.set_timer(label, dur).map_err(|e| e.to_string())?;
            Ok(serde_json::to_value(rec).unwrap_or_else(|_| json!({})))
        }
        "timer_list" => {
            let list = timers.list_active().map_err(|e| e.to_string())?;
            Ok(json!({ "timers": list }))
        }
        "timer_cancel" => {
            let id = args.get("id").and_then(|v| v.as_str()).ok_or("Missing timer id.")?;
            let ok = timers.cancel(id).map_err(|e| e.to_string())?;
            Ok(json!({ "id": id, "cancelled": ok }))
        }
        other => Err(format!("Tool '{other}' is not migrated yet (see docs/RUST_MIGRATION.md).")),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn core_tools_guard_sensitive_paths_and_run_timers() {
        let timers = Arc::new(TimerManager::in_memory().unwrap());
        assert!(execute("files_read", &json!({ "path": r"C:\Users\me\.ssh\id_rsa" }), &timers).await.is_err());
        assert!(execute("files_write", &json!({ "path": r"C:\Windows\System32\evil.dll", "content": "x" }), &timers).await.is_err());

        let created = execute("timer_set", &json!({ "label": "Focus", "duration_s": 300 }), &timers).await.unwrap();
        let id = created["id"].as_str().unwrap();
        let list = execute("timer_list", &json!({}), &timers).await.unwrap();
        assert_eq!(list["timers"].as_array().unwrap().len(), 1);
        let cancelled = execute("timer_cancel", &json!({ "id": id }), &timers).await.unwrap();
        assert_eq!(cancelled["cancelled"], true);

        let status = execute("system_status", &json!({}), &timers).await.unwrap();
        assert!(status["ram_total_gb"].as_f64().unwrap() > 0.0);
    }
}
