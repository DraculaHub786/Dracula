//! Persistent async stdio JSON-lines client bridging Rust to unmigrated Python tools.
//!
//! Launches `python -m dracula.rust_bridge` lazily and keeps it warm across tool calls so
//! Win32/UIA/browser/media tools avoid cold-start overhead while staying behind Rust's
//! `ContractGate`, `policy::decide`, `OutcomeVerifier`, and HMAC-sealed SQLite audit log.

use std::collections::BTreeSet;
use std::path::{Path, PathBuf};
use std::process::Stdio;
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::Duration;

use dracula_core::effects::Effect;
use dracula_core::policy::Tier;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use tokio::io::{AsyncBufReadExt, AsyncWriteExt, BufReader};
use tokio::process::{Child, ChildStdin, ChildStdout, Command};
use tokio::sync::Mutex;

const CALL_TIMEOUT: Duration = Duration::from_secs(45);

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PyToolMeta {
    pub name: String,
    pub description: String,
    pub tier: u8,
    #[serde(default)]
    pub effects: Vec<String>,
    #[serde(default)]
    pub sensitive: bool,
    #[serde(default)]
    pub taints: bool,
    #[serde(default)]
    pub module: String,
    #[serde(default)]
    pub timeout_s: f64,
    #[serde(default)]
    pub parameters: Value,
}

impl PyToolMeta {
    pub fn tier_enum(&self) -> Tier {
        match self.tier {
            0 => Tier::T0,
            1 => Tier::T1,
            2 => Tier::T2,
            _ => Tier::T3,
        }
    }

    pub fn effects_set(&self) -> BTreeSet<Effect> {
        self.effects
            .iter()
            .filter_map(|s| serde_json::from_value::<Effect>(Value::String(s.clone())).ok())
            .collect()
    }

    pub fn info_json(&self) -> Value {
        json!({
            "name": self.name,
            "description": self.description,
            "tier": self.tier,
            "module": if self.module.is_empty() { "python_bridge" } else { &self.module },
        })
    }
}

#[derive(Debug, Clone)]
pub struct PyCallResult {
    pub value: Value,
    pub taints: bool,
    pub tier: u8,
}

struct BridgeProc {
    child: Child,
    stdin: ChildStdin,
    stdout: BufReader<ChildStdout>,
}

pub struct PyBridge {
    root: PathBuf,
    python_cmd: Option<PathBuf>,
    proc: Mutex<Option<BridgeProc>>,
    catalog: Mutex<Vec<PyToolMeta>>,
    next_id: AtomicU64,
}

fn find_python(root: &Path) -> Option<PathBuf> {
    if let Ok(explicit) = std::env::var("DRACULA_PYTHON") {
        let p = PathBuf::from(explicit);
        if p.is_file() {
            return Some(p);
        }
    }
    let candidates = [
        root.join(".venv").join("Scripts").join("python.exe"),
        root.join(".venv").join("bin").join("python"),
        root.join(".venv").join("bin").join("python3"),
    ];
    for c in candidates {
        if c.is_file() {
            return Some(c);
        }
    }
    None
}

impl PyBridge {
    pub fn new(root: impl Into<PathBuf>) -> Self {
        let root = root.into();
        let python_cmd = find_python(&root);
        Self {
            root,
            python_cmd,
            proc: Mutex::new(None),
            catalog: Mutex::new(Vec::new()),
            next_id: AtomicU64::new(1),
        }
    }

    pub fn is_available(&self) -> bool {
        self.python_cmd.is_some()
    }

    pub async fn cached_catalog(&self) -> Vec<PyToolMeta> {
        self.catalog.lock().await.clone()
    }

    pub async fn lookup(&self, name: &str) -> Option<PyToolMeta> {
        self.catalog
            .lock()
            .await
            .iter()
            .find(|t| t.name == name)
            .cloned()
    }

    fn spawn_proc(&self) -> Result<BridgeProc, String> {
        let py = self
            .python_cmd
            .as_ref()
            .ok_or_else(|| "Python runtime not found (set DRACULA_PYTHON or install .venv).".to_string())?;
        let mut cmd = Command::new(py);
        cmd.arg("-m")
            .arg("dracula.rust_bridge")
            .current_dir(&self.root)
            .env("PYTHONIOENCODING", "utf-8")
            .env("PYTHONUTF8", "1")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::inherit())
            .kill_on_drop(true);
        let mut child = cmd
            .spawn()
            .map_err(|e| format!("Failed to spawn Python tool bridge: {e}"))?;
        let stdin = child
            .stdin
            .take()
            .ok_or_else(|| "Python bridge stdin unavailable.".to_string())?;
        let stdout = BufReader::new(
            child
                .stdout
                .take()
                .ok_or_else(|| "Python bridge stdout unavailable.".to_string())?,
        );
        Ok(BridgeProc { child, stdin, stdout })
    }

    async fn roundtrip_once(&self, payload: &Value) -> Result<Value, String> {
        let mut guard = self.proc.lock().await;
        if guard.is_none() {
            *guard = Some(self.spawn_proc()?);
        }
        let proc = guard.as_mut().expect("spawned above");
        let line = format!(
            "{}\n",
            serde_json::to_string(payload).map_err(|e| e.to_string())?
        );
        if let Err(e) = proc.stdin.write_all(line.as_bytes()).await {
            *guard = None;
            return Err(format!("Bridge write failed: {e}"));
        }
        if let Err(e) = proc.stdin.flush().await {
            *guard = None;
            return Err(format!("Bridge flush failed: {e}"));
        }
        let mut resp_line = String::new();
        let read_res = tokio::time::timeout(CALL_TIMEOUT, proc.stdout.read_line(&mut resp_line)).await;
        match read_res {
            Ok(Ok(0)) => {
                *guard = None;
                Err("Python bridge closed unexpectedly.".into())
            }
            Ok(Ok(_)) => serde_json::from_str::<Value>(resp_line.trim())
                .map_err(|e| format!("Invalid JSON from Python bridge: {e}")),
            Ok(Err(e)) => {
                *guard = None;
                Err(format!("Bridge read failed: {e}"))
            }
            Err(_) => {
                let _ = proc.child.kill().await;
                *guard = None;
                Err(format!("Python bridge timed out after {}s.", CALL_TIMEOUT.as_secs()))
            }
        }
    }

    async fn request(&self, mut payload: Value) -> Result<Value, String> {
        let id = self.next_id.fetch_add(1, Ordering::Relaxed).to_string();
        if let Some(obj) = payload.as_object_mut() {
            obj.insert("id".into(), Value::String(id));
        }
        match self.roundtrip_once(&payload).await {
            Ok(resp) => Ok(resp),
            Err(_) => self.roundtrip_once(&payload).await, // single clean respawn after worker crash
        }
    }

    pub async fn refresh_catalog(&self) -> Result<Vec<PyToolMeta>, String> {
        if !self.is_available() {
            return Ok(Vec::new());
        }
        let resp = self.request(json!({ "op": "list_tools" })).await?;
        if resp.get("ok").and_then(|v| v.as_bool()) != Some(true) {
            return Err(resp
                .get("error")
                .and_then(|v| v.as_str())
                .unwrap_or("list_tools failed")
                .to_string());
        }
        let tools: Vec<PyToolMeta> = resp
            .get("tools")
            .cloned()
            .ok_or_else(|| "Missing tools field from bridge.".to_string())
            .and_then(|v| serde_json::from_value(v).map_err(|e| e.to_string()))?;
        *self.catalog.lock().await = tools.clone();
        Ok(tools)
    }

    pub async fn call(
        &self,
        tool: &str,
        args: &Value,
        granted: &[String],
    ) -> Result<PyCallResult, String> {
        let resp = self
            .request(json!({
                "op": "call",
                "tool": tool,
                "args": args,
                "granted": granted,
            }))
            .await?;
        if resp.get("ok").and_then(|v| v.as_bool()) != Some(true) {
            return Err(resp
                .get("error")
                .and_then(|v| v.as_str())
                .unwrap_or("Python tool execution failed")
                .to_string());
        }
        Ok(PyCallResult {
            value: resp.get("result").cloned().unwrap_or(Value::Null),
            taints: resp.get("taints").and_then(|v| v.as_bool()).unwrap_or(false),
            tier: resp.get("tier").and_then(|v| v.as_u64()).unwrap_or(2) as u8,
        })
    }

    pub async fn speak(
        &self,
        text: &str,
        settings: &Value,
        reply_language: &str,
    ) -> Result<(), String> {
        if !self.is_available() || text.trim().is_empty() {
            return Ok(());
        }
        let resp = self
            .request(json!({
                "op": "speak",
                "text": text,
                "settings": settings,
                "reply_language": reply_language,
            }))
            .await?;
        if resp.get("ok").and_then(|v| v.as_bool()) == Some(true) {
            Ok(())
        } else {
            Err(resp
                .get("error")
                .and_then(|v| v.as_str())
                .unwrap_or("speak failed")
                .to_string())
        }
    }

    pub async fn stop_speech(&self) {
        if !self.is_available() {
            return;
        }
        let _ = self.request(json!({ "op": "stop_speech" })).await;
    }

    pub async fn list_voices(&self) -> (Vec<Value>, String) {
        if !self.is_available() {
            return (Vec::new(), String::new());
        }
        let Ok(resp) = self.request(json!({ "op": "list_voices" })).await else {
            return (Vec::new(), String::new());
        };
        if resp.get("ok").and_then(|v| v.as_bool()) != Some(true) {
            return (Vec::new(), String::new());
        }
        let voices = resp
            .get("voices")
            .and_then(|v| v.as_array())
            .cloned()
            .unwrap_or_default();
        let default_voice = resp
            .get("default_voice")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_string();
        (voices, default_voice)
    }

    pub async fn speech_status(&self) -> (bool, f64) {
        if !self.is_available() {
            return (false, 0.0);
        }
        let Ok(resp) = self.request(json!({ "op": "speech_status" })).await else {
            return (false, 0.0);
        };
        if resp.get("ok").and_then(|v| v.as_bool()) != Some(true) {
            return (false, 0.0);
        }
        let active = resp.get("active").and_then(|v| v.as_bool()).unwrap_or(false);
        let level = resp.get("level").and_then(|v| v.as_f64()).unwrap_or(0.0);
        (active, level)
    }

    pub async fn playbook_hints(&self, query: &str, limit: usize) -> String {
        if !self.is_available() || query.trim().is_empty() {
            return String::new();
        }
        let resp = match self
            .request(json!({
                "op": "playbook_hints",
                "query": query,
                "limit": limit,
            }))
            .await
        {
            Ok(v) => v,
            Err(_) => return String::new(),
        };
        if resp.get("ok").and_then(|v| v.as_bool()) != Some(true) {
            return String::new();
        }
        resp.get("hints")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_string()
    }

    pub async fn playbook_record(&self, utterance: &str, tools: &[String]) {
        if !self.is_available() || tools.len() < 2 {
            return;
        }
        let _ = self
            .request(json!({
                "op": "playbook_record",
                "utterance": utterance,
                "tools": tools,
            }))
            .await;
    }

    pub async fn shutdown(&self) {
        let mut guard = self.proc.lock().await;
        if let Some(mut proc) = guard.take() {
            let _ = proc.stdin.write_all(b"{\"id\":\"0\",\"op\":\"shutdown\"}\n").await;
            let _ = proc.stdin.flush().await;
            let _ = tokio::time::timeout(Duration::from_secs(2), proc.child.wait()).await;
            let _ = proc.child.kill().await;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn repo_root() -> PathBuf {
        PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .parent()
            .unwrap()
            .parent()
            .unwrap()
            .parent()
            .unwrap()
            .to_path_buf()
    }

    #[tokio::test]
    async fn rust_bridge_loads_offered_tools_and_executes_safe_read() {
        let bridge = PyBridge::new(repo_root());
        if !bridge.is_available() {
            return;
        }
        let tools = bridge.refresh_catalog().await.expect("bridge catalog");
        assert!(tools.len() >= 50, "expected >= 50 offered tools, got {}", tools.len());
        assert!(tools.iter().any(|t| t.name == "apps_open"));
        assert!(tools.iter().any(|t| t.name == "volume_set"));
        assert!(!tools.iter().any(|t| t.name == "chrome_run_js"));

        // Safe read call executes end-to-end across Rust -> Python -> Rust.
        let res = bridge
            .call("system_status", &json!({}), &[])
            .await
            .expect("system_status via bridge");
        assert!(res.value.is_object());

        // Excluded tool refused by Python allowlist even if called directly.
        assert!(bridge.call("chrome_run_js", &json!({"js": "1"}), &[]).await.is_err());

        bridge.shutdown().await;
    }
}
