//! WebSocket wire protocol v1 mirroring `ui/src/protocol.ts`.

use serde::{Deserialize, Serialize};
use serde_json::Value;

pub const PROTOCOL_VERSION: u32 = 1;
pub const APP_VERSION: &str = env!("CARGO_PKG_VERSION");

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum AgentState {
    Idle,
    Thinking,
    Acting,
    AwaitingApproval,
    Error,
    Listening,
    Speaking,
    Handoff,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AuditItem {
    pub id: i64,
    pub ts: String,
    pub run_id: String,
    pub tool: String,
    pub args: Value,
    pub tier: i64,
    pub decision: String,
    pub decided_by: String,
    pub status: String,
    pub duration_ms: i64,
    pub error: Option<String>,
    pub engine: String,
    pub contract_id: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DiskInfo {
    pub mount: String,
    pub free_gb: f64,
    pub total_gb: f64,
    pub percent: f64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TopProcess {
    pub name: String,
    pub mem_mb: f64,
    pub cpu_percent: f64,
    pub count: usize,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Telemetry {
    pub cpu_percent: f64,
    pub ram_percent: f64,
    pub ram_used_gb: f64,
    pub ram_total_gb: f64,
    pub gpu: Option<Value>,
    pub disks: Vec<DiskInfo>,
    pub net_down_kbps: f64,
    pub net_up_kbps: f64,
    pub battery: Option<Value>,
    pub top: Vec<TopProcess>,
}

fn default_protocol_version() -> u32 {
    PROTOCOL_VERSION
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(tag = "type")]
pub enum ClientMessage {
    #[serde(rename = "hello")]
    Hello {
        token: String,
        #[serde(default = "default_protocol_version")]
        v: u32,
    },
    #[serde(rename = "user.message")]
    UserMessage { text: String },
    #[serde(rename = "run.cancel")]
    RunCancel,
    #[serde(rename = "approval.respond")]
    ApprovalRespond {
        approval_id: String,
        decision: String,
        remember: bool,
    },
    #[serde(rename = "conversation.new")]
    ConversationNew,
    #[serde(rename = "settings.set")]
    SettingsSet { patch: Value },
    #[serde(rename = "secret.set")]
    SecretSet { provider: String, value: String },
    #[serde(rename = "providers.refresh")]
    ProvidersRefresh {
        #[serde(default)]
        retest: bool,
    },
    #[serde(rename = "audit.query")]
    AuditQuery {
        before_id: Option<i64>,
        tool: Option<String>,
        min_tier: Option<i64>,
        limit: Option<usize>,
    },
    #[serde(rename = "window.control")]
    WindowControl { action: String },
    #[serde(rename = "voice.preview")]
    VoicePreview {
        #[serde(default)]
        voice: String,
    },
    #[serde(rename = "client.error")]
    ClientError {
        message: String,
        #[serde(default)]
        stack: Option<String>,
    },
    #[serde(other)]
    Unknown,
}
