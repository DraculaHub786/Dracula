//! Pure-Rust HTTP/WebSocket server for the Dracula React HUD (`127.0.0.1` loopback only, SEC-2).
//!
//! Phase 2 wires real `dracula-providers` (Gemini native SSE, OpenAI-compatible, Anthropic,
//! OS keyring secrets, `privacy_mode=local` guard, `CircuitBreaker`), `packs/*.yaml` NLU matching,
//! SQLite conversation persistence, and abortable streaming turns (`run.cancel` kill switch).
//! Unmigrated Phase 3 tool executors return explicit honest notices rather than fake success.

use std::collections::HashMap;
use std::net::SocketAddr;
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use std::time::Duration;

use axum::extract::ws::{CloseFrame, Message, WebSocket, WebSocketUpgrade};
use axum::extract::State;
use axum::response::IntoResponse;
use axum::routing::get;
use axum::{Json, Router};
use dracula_core::contract::TaskContract;
use dracula_core::gate::ContractGate;
use dracula_core::packs::{load_all, match_any, prefers_english_only, CompiledPack};
use dracula_core::policy::{decide, is_sensitive_path, is_system_path, Action, Autonomy};
use dracula_core::protocol::{
    AgentState, AuditItem, ClientMessage, DiskInfo, Telemetry, TopProcess, APP_VERSION,
    PROTOCOL_VERSION,
};
use dracula_core::store::{Store, CURRENT_SCHEMA_VERSION};
use dracula_overlay::hotkeys;
use dracula_providers::secrets::load_dotenv;
use dracula_providers::{ChatMessage, ProviderRouter, ToolCall, ToolSchema};
use dracula_tools::py_bridge::{PyBridge, PyToolMeta};
use dracula_tools::timers::TimerManager;
use dracula_tools::{
    effects_set, execute as exec_tool, lookup as lookup_tool, tool_info_json, tool_parameters,
    verifier, CORE_TOOLS,
};
use dracula_voice::BargeInFlag;
use futures_util::{SinkExt, StreamExt};
use serde_json::{json, Value};
use subtle::ConstantTimeEq;
use sysinfo::{Disks, Networks, System};
use tokio::sync::{broadcast, mpsc};
use tokio::task::AbortHandle;
use tower_http::services::{ServeDir, ServeFile};
use tracing::{info, warn};
use uuid::Uuid;

pub const DEFAULT_PORT: u16 = 47821;
pub type SummonFn = Arc<dyn Fn() + Send + Sync + 'static>;
pub type WindowControlFn = Arc<dyn Fn(&str) + Send + Sync + 'static>;
const WS_CLOSE_UNAUTHORIZED: u16 = 4401;
const SYSTEM_PROMPT: &str = "You are Dracula, a concise, capable desktop assistant. You have real desktop, browser, terminal, file, media, timer, clipboard, and system tools available — call them whenever the user asks to open apps or browsers, search the web, copy to clipboard, play media, run terminal commands, control volume/settings, read/write files, or check system state. Never claim you executed an action unless a tool actually ran and verified it. BROWSER RULE: To play a YouTube song/video, call youtube_play_query directly (it opens Google Chrome). To open any website or URL, call web_open (opens Google Chrome directly) rather than browser_open; only use browser_open when you need to read, snapshot, or click inside a page. CRITICAL FOCUS RULE: Execute ONLY the user's latest message; never re-execute or resume an unrelated earlier task from conversation history. SEQUENCING RULE: When a later step depends on data from an earlier step (e.g. search results or system stats going into the clipboard or a file), call the read/search tools first, wait for their real results, and only then copy or write the final output containing those exact values.";

fn build_system_prompt(latest_user_text: &str) -> String {
    if prefers_english_only(latest_user_text) {
        format!(
            "{SYSTEM_PROMPT}\n\nCRITICAL LANGUAGE RULE: The user's latest message is in English. Reply strictly in English only. Do NOT reply in Hindi, Hinglish, or Devanagari even if earlier messages used another language."
        )
    } else if latest_user_text.chars().any(|c| ('\u{0900}'..='\u{097f}').contains(&c)) {
        format!("{SYSTEM_PROMPT}\n\nReply in the same Devanagari language (Hindi or Marathi) the user used.")
    } else {
        format!("{SYSTEM_PROMPT}\n\nReply briefly matching the user's Hinglish/English style.")
    }
}

fn build_system_prompt_with_hints(latest_user_text: &str, playbook_hints: &str) -> String {
    let base = build_system_prompt(latest_user_text);
    if playbook_hints.trim().is_empty() {
        base
    } else {
        format!("{base}\n\n{playbook_hints}")
    }
}

fn should_speak(settings: &Value) -> bool {
    settings
        .get("voice")
        .and_then(|v| v.get("speak"))
        .and_then(|v| v.as_bool())
        .unwrap_or(true)
}

fn detect_reply_language(text: &str) -> &'static str {
    if text.chars().any(|c| ('\u{0900}'..='\u{097f}').contains(&c)) {
        "hi"
    } else {
        "en"
    }
}

fn concise_for_speech(text: &str, max_chars: usize) -> String {
    let cleaned: String = text
        .chars()
        .map(|c| match c {
            '*' | '`' | '#' => ' ',
            _ => c,
        })
        .collect();
    let flat = cleaned.split_whitespace().collect::<Vec<_>>().join(" ");
    if flat.chars().count() <= max_chars {
        return flat;
    }
    let truncated: String = flat.chars().take(max_chars).collect();
    if let Some(pos) = truncated.rfind(". ") {
        if pos >= 40 {
            return truncated[..=pos].to_string();
        }
    }
    if let Some(pos) = truncated.rfind(' ') {
        if pos > 40 {
            return format!("{}...", truncated[..pos].trim_end_matches([',', ';', ':', '-']));
        }
    }
    format!("{truncated}...")
}

fn update_stuck_guard(
    last_sig: &mut Option<String>,
    consecutive_fails: &mut usize,
    sig: &str,
    is_err: bool,
) -> bool {
    if !is_err {
        *last_sig = None;
        *consecutive_fails = 0;
        return false;
    }
    if last_sig.as_deref() == Some(sig) {
        *consecutive_fails += 1;
    } else {
        *last_sig = Some(sig.to_string());
        *consecutive_fails = 1;
    }
    *consecutive_fails >= 2
}

fn default_wake_status(state: &str) -> Value {
    json!({
        "state": state,
        "error": "",
        "device": "",
        "wakes": 0,
        "silent": true,
        "speech": "off",
        "utterances": 0,
        "near_misses": []
    })
}

fn is_safe_new_note_write(
    contract: &TaskContract,
    tool_name: &str,
    args: &Value,
    autonomy: Autonomy,
) -> bool {
    if autonomy != Autonomy::Trusted || tool_name != "files_write" {
        return false;
    }
    if args.get("overwrite").and_then(|v| v.as_bool()) == Some(true) {
        return false;
    }
    let Some(raw_path) = args.get("path").and_then(|v| v.as_str()).map(str::trim) else {
        return false;
    };
    if raw_path.is_empty() || is_sensitive_path(raw_path) {
        return false;
    }
    let path = std::path::Path::new(raw_path);
    if is_system_path(path) || path.exists() {
        return false;
    }
    let ext = path
        .extension()
        .and_then(|e| e.to_str())
        .map(|s| s.to_ascii_lowercase())
        .unwrap_or_default();
    if !matches!(ext.as_str(), "txt" | "md" | "csv" | "json" | "log") {
        return false;
    }
    let lower = contract.utterance.to_lowercase();
    [
        "save", "write", "paste", "note", "notepad", "report", "file", "summary",
        "सेव", "लिख", "पेस्ट", "नोटपैड", "फाइल",
    ]
    .iter()
    .any(|kw| lower.contains(kw))
}

fn spawn_speak(state: &AppState, settings: &Value, utterance: &str, text: &str) -> bool {
    if !should_speak(settings) || state.barge_in.is_tripped() {
        return false;
    }
    let spoken = concise_for_speech(text, 240);
    if spoken.is_empty() {
        return false;
    }
    let bridge = state.py_bridge.clone();
    let settings_clone = settings.clone();
    let lang = detect_reply_language(utterance).to_string();
    let events = state.events.clone();
    let barge_in = state.barge_in.clone();
    let active_run = state.active_run.clone();
    let pending_approvals = state.pending_approvals.clone();
    tokio::spawn(async move {
        if bridge.speak(&spoken, &settings_clone, &lang).await.is_err() {
            return;
        }
        let mut saw_active = false;
        let deadline = tokio::time::Instant::now() + Duration::from_secs(30);
        let mut idle_ticks = 0u8;
        while tokio::time::Instant::now() < deadline {
            if barge_in.is_tripped() {
                break;
            }
            tokio::time::sleep(Duration::from_millis(100)).await;
            let (active, level) = bridge.speech_status().await;
            if active {
                if !saw_active {
                    saw_active = true;
                    let run_busy = active_run.lock().is_ok_and(|g| g.is_some());
                    let approval_busy = pending_approvals.lock().is_ok_and(|g| !g.is_empty());
                    if !run_busy && !approval_busy {
                        broadcast_json(
                            &events,
                            &json!({ "type": "state", "state": AgentState::Speaking, "detail": "" }),
                        );
                    }
                }
                broadcast_json(&events, &json!({ "type": "speech.level", "level": level }));
                idle_ticks = 0;
            } else if saw_active {
                break;
            } else {
                idle_ticks += 1;
                if idle_ticks >= 25 {
                    break; // SAPI synth took > 2.5s or failed silently
                }
            }
        }
        if saw_active {
            broadcast_json(&events, &json!({ "type": "speech.level", "level": 0.0 }));
            let run_busy = active_run.lock().is_ok_and(|g| g.is_some());
            let approval_busy = pending_approvals.lock().is_ok_and(|g| !g.is_empty());
            if !run_busy && !approval_busy {
                broadcast_json(
                    &events,
                    &json!({ "type": "state", "state": AgentState::Idle, "detail": "" }),
                );
            }
        }
    });
    true
}

#[derive(Clone)]
pub struct LoopContinuation {
    pub messages: Vec<ChatMessage>,
    pub settings: Value,
    pub contract: TaskContract,
    pub autonomy: Autonomy,
    pub step: usize,
    pub max_steps: usize,
    pub tainted: bool,
    pub remaining_calls: Vec<ToolCall>,
    pub tool_trace: Vec<String>,
    pub had_error: bool,
    pub last_fail_sig: Option<String>,
    pub consecutive_fails: usize,
    pub search_calls: usize,
    pub playbook_hints: String,
}

#[derive(Clone)]
pub struct PendingApproval {
    pub approval_id: String,
    pub run_id: String,
    pub call_id: String,
    pub conv_id: String,
    pub contract_id: String,
    pub tool: String,
    pub tier: u8,
    pub summary: String,
    pub args: Value,
    pub spoken: Option<String>,
    pub use_bridge: bool,
    pub granted: Vec<String>,
    pub reason: String,
    pub can_remember: bool,
    pub taints_run: bool,
    pub continuation: Option<LoopContinuation>,
}

#[derive(Clone)]
pub struct AppState {
    pub store: Arc<Store>,
    pub router: Arc<ProviderRouter>,
    pub timers: Arc<TimerManager>,
    pub py_bridge: Arc<PyBridge>,
    pub packs: Arc<Vec<CompiledPack>>,
    pub token: String,
    pub events: broadcast::Sender<String>,
    pub voice_tx: broadcast::Sender<String>,
    pub wake_status: Arc<Mutex<Value>>,
    pub active_conv: Arc<Mutex<Option<String>>>,
    pub active_run: Arc<Mutex<Option<AbortHandle>>>,
    pub pending_approvals: Arc<Mutex<HashMap<String, PendingApproval>>>,
    pub barge_in: BargeInFlag,
    pub on_summon: Option<SummonFn>,
    pub on_window_control: Option<WindowControlFn>,
}

fn root_dir() -> PathBuf {
    if let Ok(val) = std::env::var("DRACULA_ROOT") {
        if !val.is_empty() {
            return PathBuf::from(val);
        }
    }
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .and_then(|p| p.parent())
        .and_then(|p| p.parent())
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("."))
}

fn db_path(root: &PathBuf) -> PathBuf {
    let data = std::env::var("DRACULA_DATA_DIR")
        .ok()
        .filter(|s| !s.is_empty())
        .map(PathBuf::from)
        .unwrap_or_else(|| root.join("data"));
    data.join("dracula.db")
}

fn launch_token() -> String {
    if let Ok(t) = std::env::var("DRACULA_TOKEN") {
        if t.len() >= 16 {
            return t;
        }
    }
    format!("{}{}", Uuid::new_v4().simple(), Uuid::new_v4().simple())
}

async fn health() -> impl IntoResponse {
    Json(json!({
        "ok": true,
        "runtime": "rust",
        "version": APP_VERSION,
        "protocol": PROTOCOL_VERSION,
        "phase": 6,
        "safe_mode": false,
        "sqlite_schema": CURRENT_SCHEMA_VERSION,
    }))
}

async fn ws_handler(ws: WebSocketUpgrade, State(state): State<AppState>) -> impl IntoResponse {
    ws.on_upgrade(move |socket| handle_socket(socket, state))
}

async fn ws_voice_handler(ws: WebSocketUpgrade, State(state): State<AppState>) -> impl IntoResponse {
    ws.on_upgrade(move |socket| handle_voice_socket(socket, state))
}

async fn merged_tool_schemas(py_bridge: &PyBridge) -> Vec<ToolSchema> {
    let mut schemas = Vec::new();
    let mut seen = std::collections::BTreeSet::new();
    for t in CORE_TOOLS {
        if seen.insert(t.name.to_string()) {
            schemas.push(ToolSchema {
                name: t.name.to_string(),
                description: t.description.to_string(),
                parameters: tool_parameters(t.name),
            });
        }
    }
    for pt in py_bridge.cached_catalog().await {
        if seen.insert(pt.name.clone()) {
            let params = if pt.parameters.is_object() {
                pt.parameters.clone()
            } else {
                json!({ "type": "object", "properties": {} })
            };
            schemas.push(ToolSchema {
                name: pt.name,
                description: pt.description,
                parameters: params,
            });
        }
    }
    schemas
}

async fn merged_tools_json(py_bridge: &PyBridge) -> Vec<Value> {
    let mut tools = tool_info_json();
    let mut seen: std::collections::BTreeSet<String> = tools
        .iter()
        .filter_map(|t| t.get("name").and_then(|v| v.as_str()).map(str::to_string))
        .collect();
    for pt in py_bridge.cached_catalog().await {
        if seen.insert(pt.name.clone()) {
            tools.push(pt.info_json());
        }
    }
    tools
}

async fn ready_payload(state: &AppState) -> Value {
    let settings = state.store.get_settings().unwrap_or_else(|_| json!({}));
    let privacy = settings
        .get("privacy_mode")
        .and_then(|v| v.as_str())
        .unwrap_or("hybrid");
    let (_, history) = state.store.latest_history(40).unwrap_or((None, Vec::new()));
    let providers = state.router.snapshot(privacy);
    let vault = state.router.vault_keys();
    let tools = merged_tools_json(&state.py_bridge).await;
    let approvals: Vec<Value> = state
        .pending_approvals
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .values()
        .map(|a| {
            json!({
                "approval_id": a.approval_id,
                "run_id": a.run_id,
                "call_id": a.call_id,
                "tool": a.tool,
                "summary": a.summary,
                "args": a.args,
                "tier": a.tier,
                "reason": a.reason,
                "can_remember": a.can_remember,
                "timeout_s": 120,
            })
        })
        .collect();
    let (voices, default_voice) = tokio::time::timeout(
        Duration::from_millis(1200),
        state.py_bridge.list_voices(),
    )
    .await
    .unwrap_or_default();
    let wake = state
        .wake_status
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .clone();
    json!({
        "type": "ready",
        "v": PROTOCOL_VERSION,
        "version": APP_VERSION,
        "state": AgentState::Idle,
        "settings": settings,
        "providers": providers,
        "history": history,
        "approvals": approvals,
        "hotkeys": { "summon": "Ctrl+Alt+J", "kill": "Ctrl+Alt+BackSpace" },
        "busy": state.active_run.lock().is_ok_and(|g| g.is_some()),
        "has_window": state.on_window_control.is_some(),
        "can_background": false,
        "integrations": {
            "email": { "configured": false, "has_password": false },
            "mcp": [],
            "tool_count": tools.len(),
            "tools": tools,
            "wake": wake,
            "voices": voices,
            "default_voice": default_voice,
            "vault": vault
        }
    })
}

fn verify_token(provided: &str, expected: &str) -> bool {
    provided.len() == expected.len() && provided.as_bytes().ct_eq(expected.as_bytes()).unwrap_u8() == 1
}

async fn handle_socket(socket: WebSocket, state: AppState) {
    let (mut sender, mut receiver) = socket.split();

    let authed = match tokio::time::timeout(Duration::from_secs(10), receiver.next()).await {
        Ok(Some(Ok(Message::Text(txt)))) => match serde_json::from_str::<ClientMessage>(&txt) {
            Ok(ClientMessage::Hello { token, v }) if v == PROTOCOL_VERSION => {
                verify_token(&token, &state.token)
            }
            _ => false,
        },
        _ => false,
    };

    if !authed {
        let _ = sender
            .send(Message::Close(Some(CloseFrame {
                code: WS_CLOSE_UNAUTHORIZED,
                reason: "unauthorized".into(),
            })))
            .await;
        return;
    }

    if sender
        .send(Message::Text(ready_payload(&state).await.to_string().into()))
        .await
        .is_err()
    {
        return;
    }

    let mut rx = state.events.subscribe();
    loop {
        tokio::select! {
            evt = rx.recv() => {
                match evt {
                    Ok(payload) => {
                        if sender.send(Message::Text(payload.into())).await.is_err() {
                            break;
                        }
                    }
                    Err(broadcast::error::RecvError::Lagged(_)) => continue,
                    Err(broadcast::error::RecvError::Closed) => break,
                }
            }
            incoming = receiver.next() => {
                let Some(Ok(msg)) = incoming else { break };
                let Message::Text(raw) = msg else { continue };
                let parsed = serde_json::from_str::<ClientMessage>(&raw).unwrap_or(ClientMessage::Unknown);
                handle_client_message(parsed, &state, &mut sender).await;
            }
        }
    }
}

async fn send_json(sender: &mut futures_util::stream::SplitSink<WebSocket, Message>, val: &Value) {
    let _ = sender.send(Message::Text(val.to_string().into())).await;
}

fn broadcast_json(events: &broadcast::Sender<String>, val: &Value) {
    let _ = events.send(val.to_string());
}

fn ensure_conversation(state: &AppState) -> Result<String, String> {
    let mut guard = state.active_conv.lock().unwrap_or_else(|e| e.into_inner());
    if let Some(id) = guard.clone() {
        return Ok(id);
    }
    if let Ok((Some(existing), _)) = state.store.latest_history(1) {
        *guard = Some(existing.clone());
        return Ok(existing);
    }
    let fresh = state
        .store
        .new_conversation("New chat")
        .map_err(|e| e.to_string())?;
    *guard = Some(fresh.clone());
    Ok(fresh)
}

async fn handle_voice_socket(socket: WebSocket, state: AppState) {
    let (mut sender, mut receiver) = socket.split();
    let authed = match tokio::time::timeout(Duration::from_secs(10), receiver.next()).await {
        Ok(Some(Ok(Message::Text(txt)))) => serde_json::from_str::<Value>(&txt)
            .ok()
            .filter(|v| v.get("type").and_then(|x| x.as_str()) == Some("hello"))
            .and_then(|v| v.get("token").and_then(|x| x.as_str()).map(str::to_string))
            .is_some_and(|tok| verify_token(&tok, &state.token)),
        _ => false,
    };
    if !authed {
        let _ = sender
            .send(Message::Close(Some(CloseFrame {
                code: WS_CLOSE_UNAUTHORIZED,
                reason: "unauthorized".into(),
            })))
            .await;
        return;
    }
    let settings = state.store.get_settings().unwrap_or_else(|_| json!({}));
    let _ = sender
        .send(Message::Text(
            json!({ "type": "settings", "settings": settings })
                .to_string()
                .into(),
        ))
        .await;

    let mut vrx = state.voice_tx.subscribe();
    loop {
        tokio::select! {
            out = vrx.recv() => {
                match out {
                    Ok(payload) => {
                        if sender.send(Message::Text(payload.into())).await.is_err() {
                            break;
                        }
                    }
                    Err(broadcast::error::RecvError::Lagged(_)) => continue,
                    Err(broadcast::error::RecvError::Closed) => break,
                }
            }
            incoming = receiver.next() => {
                let Some(Ok(msg)) = incoming else { break };
                let Message::Text(raw) = msg else { continue };
                let Ok(val) = serde_json::from_str::<Value>(&raw) else { continue };
                let kind = val.get("type").and_then(|v| v.as_str()).unwrap_or("");
                match kind {
                    "wake.status" => {
                        if let Some(st) = val.get("status").cloned() {
                            *state.wake_status.lock().unwrap_or_else(|e| e.into_inner()) = st;
                            if let Ok(ready) = serde_json::from_value::<Value>(ready_payload(&state).await) {
                                if let Some(integ) = ready.get("integrations").cloned() {
                                    let mut payload = integ;
                                    if let Some(obj) = payload.as_object_mut() {
                                        obj.insert("type".into(), Value::String("integrations".into()));
                                    }
                                    broadcast_json(&state.events, &payload);
                                }
                            }
                        }
                    }
                    "voice.level" => {
                        broadcast_json(&state.events, &val);
                    }
                    "voice.session" => {
                        if val.get("state").and_then(|v| v.as_str()) == Some("listening") {
                            state.barge_in.trip();
                            let bridge = state.py_bridge.clone();
                            tokio::spawn(async move {
                                bridge.stop_speech().await;
                            });
                        }
                        broadcast_json(&state.events, &val);
                    }
                    "user.message" => {
                        if let Some(text) = val.get("text").and_then(|v| v.as_str()) {
                            let clean = text.trim().to_string();
                            if !clean.is_empty() {
                                if let Some(cb) = &state.on_summon {
                                    cb();
                                }
                                broadcast_json(
                                    &state.events,
                                    &json!({ "type": "ui.focus", "reason": "wake", "text": clean }),
                                );
                                spawn_user_turn(state.clone(), clean);
                            }
                        }
                    }
                    "wake.calibration" => {
                        broadcast_json(&state.events, &val);
                    }
                    _ => {}
                }
            }
        }
    }
}

fn cancel_active_run(state: &AppState) -> bool {
    state.barge_in.trip();
    let _ = state.voice_tx.send(json!({ "type": "kill" }).to_string());
    let bridge = state.py_bridge.clone();
    tokio::spawn(async move {
        bridge.stop_speech().await;
    });
    let handle = state
        .active_run
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .take();
    if let Some(h) = handle {
        h.abort();
        true
    } else {
        false
    }
}

fn history_to_chat(items: &[Value]) -> Vec<ChatMessage> {
    items
        .iter()
        .filter_map(|item| {
            let content = item.get("text").and_then(|v| v.as_str())?.to_string();
            match item.get("role").and_then(|v| v.as_str()) {
                Some("user") => Some(ChatMessage::user(content)),
                Some("assistant") => Some(ChatMessage::assistant(content)),
                _ => None,
            }
        })
        .collect()
}

#[allow(clippy::too_many_arguments)]
async fn run_tool_execution(
    state: AppState,
    run_id: String,
    call_id: String,
    conv_id: String,
    contract_id: String,
    tool_name: String,
    tier_u8: u8,
    summary: String,
    args_val: Value,
    spoken: Option<String>,
    use_bridge: bool,
    granted: Vec<String>,
    decided_by: &'static str,
) {
    let args_json = args_val.to_string();
    let engine = if use_bridge { "python_bridge" } else { "dracula_tools" };
    broadcast_json(
        &state.events,
        &json!({
            "type": "tool.start",
            "run_id": run_id,
            "call_id": call_id,
            "tool": tool_name,
            "tier": tier_u8,
            "summary": summary,
            "args": args_val,
            "engine": "dracula_tools",
            "contract_id": contract_id,
        }),
    );
    broadcast_json(
        &state.events,
        &json!({ "type": "state", "state": AgentState::Acting, "detail": summary }),
    );
    let t0 = std::time::Instant::now();
    let outcome = if use_bridge {
        state
            .py_bridge
            .call(&tool_name, &args_val, &granted)
            .await
            .map(|r| r.value)
    } else {
        exec_tool(&tool_name, &args_val, &state.timers).await
    };
    let ms = t0.elapsed().as_millis() as i64;
    match outcome {
        Ok(res_val) => {
            let ver = if use_bridge {
                dracula_tools::verifier::VerificationResult {
                    verified: true,
                    confidence: 0.75,
                    evidence: format!("{tool_name} completed via Python bridge."),
                }
            } else {
                verifier::verify(&tool_name, &args_val, &res_val)
            };
            let _ = state.store.append_audit(
                &run_id,
                &tool_name,
                &args_json,
                tier_u8 as i64,
                "allow",
                decided_by,
                if ver.verified { "ok" } else { "error" },
                ms,
                if ver.verified { None } else { Some(&ver.evidence) },
                engine,
                &contract_id,
            );
            broadcast_json(
                &state.events,
                &json!({
                    "type": "tool.end",
                    "call_id": call_id,
                    "status": if ver.verified { "ok" } else { "error" },
                    "duration_ms": ms,
                    "error": if ver.verified { Value::Null } else { Value::String(ver.evidence.clone()) },
                }),
            );
            broadcast_json(
                &state.events,
                &json!({
                    "type": "verify.result",
                    "tool": tool_name,
                    "verified": ver.verified,
                    "evidence": ver.evidence,
                }),
            );
            let reply = if ver.verified {
                spoken.unwrap_or_else(|| format!("{tool_name}: {res_val}"))
            } else {
                format!("Could not verify {tool_name}: {}", ver.evidence)
            };
            let _ = state.store.append_message(
                &conv_id,
                "assistant",
                &reply,
                Some(engine),
                Some(&tool_name),
            );
            broadcast_json(
                &state.events,
                &json!({
                    "type": "assistant.start",
                    "run_id": run_id,
                    "provider": engine,
                    "provider_label": if use_bridge { "Python Tool Bridge" } else { "Dracula Tools" },
                    "model": tool_name,
                }),
            );
            broadcast_json(
                &state.events,
                &json!({ "type": "assistant.delta", "run_id": run_id, "text": reply }),
            );
            let settings = state.store.get_settings().unwrap_or_else(|_| json!({}));
            spawn_speak(&state, &settings, &reply, &reply);
            broadcast_json(
                &state.events,
                &json!({ "type": "assistant.done", "run_id": run_id, "cancelled": false, "has_tools": true }),
            );
            broadcast_json(
                &state.events,
                &json!({ "type": "state", "state": AgentState::Idle, "detail": "" }),
            );
        }
        Err(err) => {
            let _ = state.store.append_audit(
                &run_id,
                &tool_name,
                &args_json,
                tier_u8 as i64,
                "allow",
                decided_by,
                "error",
                ms,
                Some(&err),
                engine,
                &contract_id,
            );
            let settings = state.store.get_settings().unwrap_or_else(|_| json!({}));
            spawn_speak(
                &state,
                &settings,
                &tool_name,
                &format!("Failed: {tool_name}. {err}"),
            );
            broadcast_json(
                &state.events,
                &json!({ "type": "tool.end", "call_id": call_id, "status": "error", "duration_ms": ms, "error": err }),
            );
            broadcast_json(
                &state.events,
                &json!({ "type": "error", "code": "tool", "run_id": run_id, "message": err }),
            );
            broadcast_json(
                &state.events,
                &json!({ "type": "state", "state": AgentState::Idle, "detail": "" }),
            );
        }
    }
    *state.active_run.lock().unwrap_or_else(|e| e.into_inner()) = None;
}

enum ResolvedTool<'a> {
    Native(&'static dracula_tools::ToolMeta),
    Bridge(PyToolMeta),
    Missing(&'a str),
}

fn spawn_user_turn(state: AppState, text: String) {
    cancel_active_run(&state);
    state.barge_in.clear();
    let trimmed = text.trim().to_string();
    if trimmed.is_empty() {
        return;
    }

    let run_id = Uuid::new_v4().simple().to_string()[..12].to_string();
    let conv_id = match ensure_conversation(&state) {
        Ok(id) => id,
        Err(err) => {
            broadcast_json(
                &state.events,
                &json!({ "type": "error", "code": "store", "message": err }),
            );
            return;
        }
    };

    let mut gate = ContractGate::default();
    let contract = gate.open_for(&trimmed).clone();
    let _ = state.store.append_message(&conv_id, "user", &trimmed, None, None);

    broadcast_json(
        &state.events,
        &json!({ "type": "user.echo", "text": trimmed, "run_id": run_id }),
    );

    let settings = state.store.get_settings().unwrap_or_else(|_| json!({}));
    let autonomy = if settings.get("autonomy").and_then(|v| v.as_str()) == Some("trusted") {
        Autonomy::Trusted
    } else {
        Autonomy::Guarded
    };

    // Fast-path NLU match -> unified dispatch (native Rust tools first, warm Python bridge for the other 59).
    if let Some(m) = match_any(&state.packs, &trimmed) {
        let state_dispatch = state.clone();
        let run_id_d = run_id.clone();
        let conv_d = conv_id.clone();
        let handle = tokio::spawn(async move {
            broadcast_json(
                &state_dispatch.events,
                &json!({ "type": "state", "state": AgentState::Thinking, "detail": "Thinking..." }),
            );
            let args_val = serde_json::Value::Object(m.args.clone());
            let args_json = args_val.to_string();
            let resolved = if let Some(native) = lookup_tool(&m.tool) {
                ResolvedTool::Native(native)
            } else if let Some(py_meta) = state_dispatch.py_bridge.lookup(&m.tool).await {
                ResolvedTool::Bridge(py_meta)
            } else {
                ResolvedTool::Missing(&m.tool)
            };

            let (name, description, tier, effs, sensitive, use_bridge) = match resolved {
                ResolvedTool::Native(n) => (n.name.to_string(), n.description.to_string(), n.tier, effects_set(n), n.sensitive, false),
                ResolvedTool::Bridge(p) => (p.name.clone(), p.description.clone(), p.tier_enum(), p.effects_set(), p.sensitive, true),
                ResolvedTool::Missing(missing) => {
                    let _ = state_dispatch.store.append_audit(
                        &run_id_d, missing, &args_json, 0, "deferred", "contract", "refused", 0,
                        Some("Tool unavailable in Rust and Python bridge"), "dracula_tools", &contract.id,
                    );
                    broadcast_json(
                        &state_dispatch.events,
                        &json!({
                            "type": "notice",
                            "level": "warn",
                            "message": format!("Matched '{}' (tool: {}), but Python bridge does not expose it.", m.template_id, missing),
                        }),
                    );
                    broadcast_json(&state_dispatch.events, &json!({ "type": "state", "state": AgentState::Idle, "detail": "" }));
                    return;
                }
            };

            let verdict = gate.check(&name, &effs);
            let decision = decide(&name, tier, &description, false, &Default::default(), autonomy, sensitive);
            let call_id = Uuid::new_v4().simple().to_string()[..12].to_string();

            let is_admin_or_dangerous =
                tier == dracula_core::policy::Tier::T3 || sensitive || verdict.always_confirm;
            let auto_allow = (verdict.allowed && decision.action == Action::Allow)
                || (autonomy == Autonomy::Trusted && !is_admin_or_dangerous);
            if auto_allow {
                let decided_by = if verdict.allowed && decision.action == Action::Allow {
                    "policy"
                } else {
                    "trusted_auto"
                };
                run_tool_execution(
                    state_dispatch, run_id_d, call_id, conv_d, contract.id, name,
                    tier as u8, description, args_val, m.spoken, use_bridge, Vec::new(), decided_by,
                )
                .await;
                return;
            }

            if verdict.askable || (!verdict.exceeded_contract && decision.action == Action::Ask) {
                let approval_id = Uuid::new_v4().simple().to_string()[..12].to_string();
                let reason = if !verdict.allowed { verdict.reason } else { decision.reason };
                let can_remember = !verdict.always_confirm && decision.can_remember;
                let granted: Vec<String> = gate.grants().into_iter().collect();
                state_dispatch.pending_approvals.lock().unwrap_or_else(|e| e.into_inner()).insert(
                    approval_id.clone(),
                    PendingApproval {
                        approval_id: approval_id.clone(),
                        run_id: run_id_d.clone(),
                        call_id: call_id.clone(),
                        conv_id: conv_d,
                        contract_id: contract.id,
                        tool: name.clone(),
                        tier: tier as u8,
                        summary: description.clone(),
                        args: args_val.clone(),
                        spoken: m.spoken,
                        use_bridge,
                        granted,
                        reason: reason.clone(),
                        can_remember,
                        taints_run: false,
                        continuation: None,
                    },
                );
                broadcast_json(
                    &state_dispatch.events,
                    &json!({
                        "type": "approval.request",
                        "approval_id": approval_id,
                        "run_id": run_id_d,
                        "call_id": call_id,
                        "tool": name,
                        "summary": description,
                        "args": args_val,
                        "tier": tier as u8,
                        "reason": reason,
                        "can_remember": can_remember,
                        "timeout_s": 120,
                    }),
                );
                let settings_for_ask = state_dispatch.store.get_settings().unwrap_or_else(|_| json!({}));
                spawn_speak(
                    &state_dispatch,
                    &settings_for_ask,
                    &contract.utterance,
                    &format!("Permission needed for {name}. {reason}"),
                );
                broadcast_json(
                    &state_dispatch.events,
                    &json!({ "type": "state", "state": AgentState::AwaitingApproval, "detail": reason }),
                );
                return;
            }

            let reason = if !verdict.allowed { verdict.reason } else { decision.reason };
            let _ = state_dispatch.store.append_audit(
                &run_id_d, &name, &args_json, tier as i64, "ask", "policy", "denied", 0, Some(&reason), "dracula_tools", &contract.id,
            );
            broadcast_json(&state_dispatch.events, &json!({ "type": "notice", "level": "warn", "message": reason }));
            broadcast_json(&state_dispatch.events, &json!({ "type": "state", "state": AgentState::Idle, "detail": "" }));
        });
        *state.active_run.lock().unwrap_or_else(|e| e.into_inner()) = Some(handle.abort_handle());
        return;
    }

    let (_, raw_history) = state.store.latest_history(40).unwrap_or((None, Vec::new()));
    let messages = history_to_chat(&raw_history);
    let max_steps = settings
        .get("max_steps")
        .and_then(|v| v.as_u64())
        .unwrap_or(25)
        .clamp(1, 100) as usize;

    let state_task = state.clone();
    let run_id_task = run_id.clone();
    let handle = tokio::spawn(async move {
        let playbook_hints = tokio::time::timeout(
            Duration::from_millis(600),
            state_task.py_bridge.playbook_hints(&contract.utterance, 3),
        )
        .await
        .unwrap_or_default();
        run_agent_loop(
            state_task,
            run_id_task,
            conv_id,
            LoopContinuation {
                messages,
                settings,
                contract,
                autonomy,
                step: 0,
                max_steps,
                tainted: false,
                remaining_calls: Vec::new(),
                tool_trace: Vec::new(),
                had_error: false,
                last_fail_sig: None,
                consecutive_fails: 0,
                search_calls: 0,
                playbook_hints,
            },
        )
        .await;
    });

    *state.active_run.lock().unwrap_or_else(|e| e.into_inner()) = Some(handle.abort_handle());
}

async fn execute_single_call_for_loop(
    state: &AppState,
    run_id: &str,
    contract_id: &str,
    tc: &ToolCall,
    tier_u8: u8,
    summary: &str,
    use_bridge: bool,
    granted: &[String],
    decided_by: &'static str,
) -> (String, bool) {
    let engine = if use_bridge { "python_bridge" } else { "dracula_tools" };
    let args_json = tc.args.to_string();
    broadcast_json(
        &state.events,
        &json!({
            "type": "tool.start",
            "run_id": run_id,
            "call_id": tc.id,
            "tool": tc.name,
            "tier": tier_u8,
            "summary": summary,
            "args": tc.args,
            "engine": "dracula_tools",
            "contract_id": contract_id,
        }),
    );
    broadcast_json(
        &state.events,
        &json!({ "type": "state", "state": AgentState::Acting, "detail": summary }),
    );
    let t0 = std::time::Instant::now();
    let outcome = if use_bridge {
        state
            .py_bridge
            .call(&tc.name, &tc.args, granted)
            .await
            .map(|r| r.value)
    } else {
        exec_tool(&tc.name, &tc.args, &state.timers).await
    };
    let ms = t0.elapsed().as_millis() as i64;
    match outcome {
        Ok(res_val) => {
            let ver = if use_bridge {
                dracula_tools::verifier::VerificationResult {
                    verified: true,
                    confidence: 0.75,
                    evidence: format!("{} completed via Python bridge.", tc.name),
                }
            } else {
                verifier::verify(&tc.name, &tc.args, &res_val)
            };
            let _ = state.store.append_audit(
                run_id,
                &tc.name,
                &args_json,
                tier_u8 as i64,
                "allow",
                decided_by,
                if ver.verified { "ok" } else { "error" },
                ms,
                if ver.verified { None } else { Some(&ver.evidence) },
                engine,
                contract_id,
            );
            broadcast_json(
                &state.events,
                &json!({
                    "type": "tool.end",
                    "call_id": tc.id,
                    "status": if ver.verified { "ok" } else { "error" },
                    "duration_ms": ms,
                    "error": if ver.verified { Value::Null } else { Value::String(ver.evidence.clone()) },
                }),
            );
            broadcast_json(
                &state.events,
                &json!({
                    "type": "verify.result",
                    "tool": tc.name,
                    "verified": ver.verified,
                    "evidence": ver.evidence,
                }),
            );
            (
                json!({ "ok": ver.verified, "result": res_val, "evidence": ver.evidence }).to_string(),
                !ver.verified,
            )
        }
        Err(err) => {
            let _ = state.store.append_audit(
                run_id,
                &tc.name,
                &args_json,
                tier_u8 as i64,
                "allow",
                decided_by,
                "error",
                ms,
                Some(&err),
                engine,
                contract_id,
            );
            broadcast_json(
                &state.events,
                &json!({ "type": "tool.end", "call_id": tc.id, "status": "error", "duration_ms": ms, "error": err }),
            );
            (json!({ "ok": false, "error": err }).to_string(), true)
        }
    }
}

async fn run_agent_loop(
    state: AppState,
    run_id: String,
    conv_id: String,
    mut cont: LoopContinuation,
) {
    let tools = merged_tool_schemas(&state.py_bridge).await;
    let mut had_any_tool = false;

    loop {
        // First drain any pending tool calls left over after an approval response.
        while !cont.remaining_calls.is_empty() {
            let tc = cont.remaining_calls.remove(0);
            had_any_tool = true;
            let resolved = if let Some(native) = lookup_tool(&tc.name) {
                (
                    native.name.to_string(),
                    native.description.to_string(),
                    native.tier,
                    effects_set(native),
                    native.sensitive,
                    native.taints_run,
                    false,
                    true,
                )
            } else if let Some(py_meta) = state.py_bridge.lookup(&tc.name).await {
                (
                    py_meta.name.clone(),
                    py_meta.description.clone(),
                    py_meta.tier_enum(),
                    py_meta.effects_set(),
                    py_meta.sensitive,
                    py_meta.taints,
                    true,
                    true,
                )
            } else {
                (
                    tc.name.clone(),
                    String::new(),
                    dracula_core::policy::Tier::T0,
                    std::collections::BTreeSet::new(),
                    false,
                    false,
                    false,
                    false,
                )
            };
            let (name, desc, tier, effs, sensitive, taints_run, use_bridge, exists) = resolved;
            if !exists {
                let err_txt = format!("Tool '{name}' is not available.");
                cont.messages.push(ChatMessage::tool_result(
                    tc.id,
                    name,
                    json!({ "error": err_txt }).to_string(),
                    true,
                ));
                continue;
            }

            let verdict = dracula_core::gate::check(&cont.contract, &name, &effs);
            let decision = decide(
                &name,
                tier,
                &desc,
                cont.tainted,
                &Default::default(),
                cont.autonomy,
                sensitive,
            );
            let is_admin_or_dangerous =
                tier == dracula_core::policy::Tier::T3 || sensitive || verdict.always_confirm;
            let safe_note_write =
                is_safe_new_note_write(&cont.contract, &name, &tc.args, cont.autonomy);
            let auto_allow = (verdict.allowed && decision.action == Action::Allow)
                || (cont.autonomy == Autonomy::Trusted && !is_admin_or_dangerous)
                || safe_note_write;
            if auto_allow {
                if name == "web_search" {
                    cont.search_calls += 1;
                    if cont.search_calls > 3 {
                        let msg = "Search limit (3 web_search calls) reached for this request. Use the results already returned or answer/proceed with the remaining steps directly.";
                        cont.messages.push(ChatMessage::tool_result(
                            tc.id,
                            name,
                            json!({ "ok": false, "error": msg }).to_string(),
                            true,
                        ));
                        continue;
                    }
                }
                let decided_by = if verdict.allowed && decision.action == Action::Allow {
                    "policy"
                } else {
                    "trusted_auto"
                };
                let granted: Vec<String> = if safe_note_write {
                    vec!["files_write".into()]
                } else {
                    Vec::new()
                };
                let sig = format!("{}:{}", name, tc.args);
                let (result_json, is_err) = execute_single_call_for_loop(
                    &state,
                    &run_id,
                    &cont.contract.id,
                    &tc,
                    tier as u8,
                    &desc,
                    use_bridge,
                    &granted,
                    decided_by,
                )
                .await;
                if is_err {
                    cont.had_error = true;
                } else {
                    cont.tool_trace.push(name.clone());
                }
                broadcast_json(
                    &state.events,
                    &json!({
                        "type": "bg_task.step",
                        "run_id": run_id,
                        "step": cont.step,
                        "max_steps": cont.max_steps,
                        "tool": name,
                        "status": if is_err { "error" } else { "ok" },
                    }),
                );
                if update_stuck_guard(
                    &mut cont.last_fail_sig,
                    &mut cont.consecutive_fails,
                    &sig,
                    is_err,
                ) {
                    let msg = format!(
                        "Stopped because {name} failed twice in a row with the same arguments."
                    );
                    let _ = state.store.append_message(
                        &conv_id,
                        "assistant",
                        &msg,
                        Some("dracula"),
                        Some("orchestrator"),
                    );
                    broadcast_json(
                        &state.events,
                        &json!({ "type": "assistant.start", "run_id": run_id, "provider": "dracula", "provider_label": "Dracula", "model": "orchestrator" }),
                    );
                    broadcast_json(&state.events, &json!({ "type": "assistant.delta", "run_id": run_id, "text": msg }));
                    broadcast_json(&state.events, &json!({ "type": "assistant.done", "run_id": run_id, "cancelled": false, "has_tools": true }));
                    broadcast_json(&state.events, &json!({ "type": "state", "state": AgentState::Error, "detail": msg }));
                    spawn_speak(&state, &cont.settings, &cont.contract.utterance, &msg);
                    *state.active_run.lock().unwrap_or_else(|e| e.into_inner()) = None;
                    return;
                }
                if taints_run {
                    cont.tainted = true;
                }
                cont.messages
                    .push(ChatMessage::tool_result(tc.id, name, result_json, is_err));
                continue;
            }

            if verdict.askable || (!verdict.exceeded_contract && decision.action == Action::Ask) {
                let approval_id = Uuid::new_v4().simple().to_string()[..12].to_string();
                let reason = if !verdict.allowed {
                    verdict.reason
                } else {
                    decision.reason
                };
                let can_remember = !verdict.always_confirm && decision.can_remember;
                let granted: Vec<String> = dracula_core::contract::RESTRICTED_TOOLS
                    .iter()
                    .filter(|t| cont.contract.allowed_skills.contains(**t))
                    .map(|t| (*t).to_string())
                    .collect();
                let ask_settings = cont.settings.clone();
                let ask_utterance = cont.contract.utterance.clone();
                state
                    .pending_approvals
                    .lock()
                    .unwrap_or_else(|e| e.into_inner())
                    .insert(
                        approval_id.clone(),
                        PendingApproval {
                            approval_id: approval_id.clone(),
                            run_id: run_id.clone(),
                            call_id: tc.id.clone(),
                            conv_id: conv_id.clone(),
                            contract_id: cont.contract.id.clone(),
                            tool: name.clone(),
                            tier: tier as u8,
                            summary: desc.clone(),
                            args: tc.args.clone(),
                            spoken: None,
                            use_bridge,
                            granted,
                            reason: reason.clone(),
                            can_remember,
                            taints_run,
                            continuation: Some(cont),
                        },
                    );
                broadcast_json(
                    &state.events,
                    &json!({
                        "type": "approval.request",
                        "approval_id": approval_id,
                        "run_id": run_id,
                        "call_id": tc.id,
                        "tool": name,
                        "summary": desc,
                        "args": tc.args,
                        "tier": tier as u8,
                        "reason": reason,
                        "can_remember": can_remember,
                        "timeout_s": 120,
                    }),
                );
                spawn_speak(
                    &state,
                    &ask_settings,
                    &ask_utterance,
                    &format!("Permission needed for {name}. {reason}"),
                );
                broadcast_json(
                    &state.events,
                    &json!({ "type": "state", "state": AgentState::AwaitingApproval, "detail": reason }),
                );
                *state.active_run.lock().unwrap_or_else(|e| e.into_inner()) = None;
                return;
            }

            let reason = if !verdict.allowed {
                verdict.reason
            } else {
                decision.reason
            };
            let _ = state.store.append_audit(
                &run_id,
                &name,
                &tc.args.to_string(),
                tier as i64,
                "ask",
                "policy",
                "denied",
                0,
                Some(&reason),
                if use_bridge { "python_bridge" } else { "dracula_tools" },
                &cont.contract.id,
            );
            cont.messages.push(ChatMessage::tool_result(
                tc.id,
                name,
                json!({ "error": reason }).to_string(),
                true,
            ));
        }

        if cont.step >= cont.max_steps {
            let msg = format!("Stopped after {} steps (max_steps reached).", cont.max_steps);
            let _ = state
                .store
                .append_message(&conv_id, "assistant", &msg, Some("dracula"), Some("orchestrator"));
            broadcast_json(
                &state.events,
                &json!({ "type": "assistant.start", "run_id": run_id, "provider": "dracula", "provider_label": "Dracula", "model": "orchestrator" }),
            );
            broadcast_json(&state.events, &json!({ "type": "assistant.delta", "run_id": run_id, "text": msg }));
            broadcast_json(&state.events, &json!({ "type": "assistant.done", "run_id": run_id, "cancelled": false, "has_tools": had_any_tool }));
            broadcast_json(&state.events, &json!({ "type": "state", "state": AgentState::Idle, "detail": "" }));
            spawn_speak(&state, &cont.settings, &cont.contract.utterance, &msg);
            break;
        }
        cont.step += 1;
        if cont.step >= 4 && cont.step % 4 == 0 {
            spawn_speak(
                &state,
                &cont.settings,
                &cont.contract.utterance,
                &format!("Still working, step {} of {}.", cont.step, cont.max_steps),
            );
        }

        broadcast_json(
            &state.events,
            &json!({ "type": "state", "state": AgentState::Thinking, "detail": "Thinking..." }),
        );

        let (delta_tx, mut delta_rx) = mpsc::channel::<String>(64);
        let events_forward = state.events.clone();
        let run_for_delta = run_id.clone();
        let settings_for_start = cont.settings.clone();
        let router_for_start = state.router.clone();
        let forwarder = tokio::spawn(async move {
            let mut announced = false;
            while let Some(chunk) = delta_rx.recv().await {
                if !announced {
                    announced = true;
                    if let Some((spec, model)) = router_for_start.pick_candidates(&settings_for_start).first() {
                        broadcast_json(
                            &events_forward,
                            &json!({
                                "type": "assistant.start",
                                "run_id": run_for_delta,
                                "provider": spec.id,
                                "provider_label": spec.label,
                                "model": model,
                            }),
                        );
                    }
                }
                broadcast_json(
                    &events_forward,
                    &json!({ "type": "assistant.delta", "run_id": run_for_delta, "text": chunk }),
                );
            }
        });

        let system_prompt =
            build_system_prompt_with_hints(&cont.contract.utterance, &cont.playbook_hints);
        let res = state
            .router
            .stream_with_fallback(&cont.settings, &system_prompt, &cont.messages, &tools, delta_tx)
            .await;
        let _ = forwarder.await;

        match res {
            Ok((spec, model, comp)) => {
                if !comp.tool_calls.is_empty() {
                    cont.messages.push(ChatMessage::assistant_tool_calls(
                        comp.text,
                        comp.tool_calls.clone(),
                        comp.raw_gemini_parts,
                    ));
                    cont.remaining_calls = comp.tool_calls;
                    continue;
                }
                let _ = state.store.append_message(
                    &conv_id,
                    "assistant",
                    &comp.text,
                    Some(spec.id),
                    Some(&model),
                );
                if had_any_tool && !cont.had_error && cont.tool_trace.len() >= 2 {
                    let bridge_rec = state.py_bridge.clone();
                    let utt_rec = cont.contract.utterance.clone();
                    let trace_rec = cont.tool_trace.clone();
                    tokio::spawn(async move {
                        bridge_rec.playbook_record(&utt_rec, &trace_rec).await;
                    });
                }
                let spoken_reply = if comp.text.trim().is_empty() && had_any_tool {
                    "Done."
                } else {
                    &comp.text
                };
                let spoken_by_backend =
                    spawn_speak(&state, &cont.settings, &cont.contract.utterance, spoken_reply);
                broadcast_json(
                    &state.events,
                    &json!({
                        "type": "assistant.done",
                        "run_id": run_id,
                        "cancelled": false,
                        "has_tools": had_any_tool,
                        "spoken": spoken_by_backend,
                        "input_tokens": comp.input_tokens,
                        "output_tokens": comp.output_tokens,
                    }),
                );
                broadcast_json(
                    &state.events,
                    &json!({ "type": "state", "state": AgentState::Idle, "detail": "" }),
                );
                break;
            }
            Err(err) => {
                spawn_speak(
                    &state,
                    &cont.settings,
                    &cont.contract.utterance,
                    &format!("Task failed: {}", err.message),
                );
                broadcast_json(
                    &state.events,
                    &json!({
                        "type": "error",
                        "code": err.kind,
                        "run_id": run_id,
                        "message": err.message,
                    }),
                );
                broadcast_json(
                    &state.events,
                    &json!({ "type": "state", "state": AgentState::Error, "detail": err.message }),
                );
                break;
            }
        }
    }
    *state.active_run.lock().unwrap_or_else(|e| e.into_inner()) = None;
}

async fn handle_client_message(
    msg: ClientMessage,
    state: &AppState,
    sender: &mut futures_util::stream::SplitSink<WebSocket, Message>,
) {
    match msg {
        ClientMessage::UserMessage { text } => {
            spawn_user_turn(state.clone(), text);
        }
        ClientMessage::ApprovalRespond {
            approval_id,
            decision,
            remember: _,
        } => {
            let pending = state
                .pending_approvals
                .lock()
                .unwrap_or_else(|e| e.into_inner())
                .remove(&approval_id);
            let Some(req) = pending else {
                return;
            };
            let allow = decision == "allow";
            broadcast_json(
                &state.events,
                &json!({
                    "type": "approval.resolved",
                    "approval_id": approval_id,
                    "decision": if allow { "allow" } else { "deny" },
                }),
            );
            if let Some(mut cont) = req.continuation {
                let state_resume = state.clone();
                let handle = tokio::spawn(async move {
                    if allow {
                        let tc = ToolCall {
                            id: req.call_id,
                            name: req.tool,
                            args: req.args,
                        };
                        let (result_json, is_err) = execute_single_call_for_loop(
                            &state_resume,
                            &req.run_id,
                            &req.contract_id,
                            &tc,
                            req.tier,
                            &req.summary,
                            req.use_bridge,
                            &req.granted,
                            "user",
                        )
                        .await;
                        if is_err {
                            cont.had_error = true;
                        } else {
                            cont.tool_trace.push(tc.name.clone());
                        }
                        broadcast_json(
                            &state_resume.events,
                            &json!({
                                "type": "bg_task.step",
                                "run_id": req.run_id,
                                "step": cont.step,
                                "max_steps": cont.max_steps,
                                "tool": tc.name,
                                "status": if is_err { "error" } else { "ok" },
                            }),
                        );
                        if req.taints_run {
                            cont.tainted = true;
                        }
                        cont.messages
                            .push(ChatMessage::tool_result(tc.id, tc.name, result_json, is_err));
                    } else {
                        let _ = state_resume.store.append_audit(
                            &req.run_id,
                            &req.tool,
                            &req.args.to_string(),
                            req.tier as i64,
                            "deny",
                            "user",
                            "denied",
                            0,
                            Some("Denied by user"),
                            if req.use_bridge { "python_bridge" } else { "dracula_tools" },
                            &req.contract_id,
                        );
                        cont.messages.push(ChatMessage::tool_result(
                            req.call_id,
                            req.tool,
                            json!({ "error": "Denied by user." }).to_string(),
                            true,
                        ));
                    }
                    run_agent_loop(state_resume, req.run_id, req.conv_id, cont).await;
                });
                *state.active_run.lock().unwrap_or_else(|e| e.into_inner()) =
                    Some(handle.abort_handle());
            } else if allow {
                let state_exec = state.clone();
                let handle = tokio::spawn(run_tool_execution(
                    state_exec,
                    req.run_id,
                    req.call_id,
                    req.conv_id,
                    req.contract_id,
                    req.tool,
                    req.tier,
                    req.summary,
                    req.args,
                    req.spoken,
                    req.use_bridge,
                    req.granted,
                    "user",
                ));
                *state.active_run.lock().unwrap_or_else(|e| e.into_inner()) = Some(handle.abort_handle());
            } else {
                let _ = state.store.append_audit(
                    &req.run_id,
                    &req.tool,
                    &req.args.to_string(),
                    req.tier as i64,
                    "deny",
                    "user",
                    "denied",
                    0,
                    Some("Denied by user"),
                    if req.use_bridge { "python_bridge" } else { "dracula_tools" },
                    &req.contract_id,
                );
                broadcast_json(
                    &state.events,
                    &json!({ "type": "state", "state": AgentState::Idle, "detail": "Denied." }),
                );
                let settings = state.store.get_settings().unwrap_or_else(|_| json!({}));
                spawn_speak(&state, &settings, &req.tool, "Cancelled.");
            }
        }
        ClientMessage::SettingsSet { patch } => match state.store.update_settings(&patch) {
            Ok(updated) => {
                broadcast_json(&state.events, &json!({ "type": "settings", "settings": updated }));
                let _ = state
                    .voice_tx
                    .send(json!({ "type": "settings", "settings": updated }).to_string());
            }
            Err(err) => {
                send_json(
                    sender,
                    &json!({ "type": "error", "code": "settings", "message": err.to_string() }),
                )
                .await;
            }
        },
        ClientMessage::SecretSet { provider, value } => match state.router.set_secret(&provider, &value) {
            Ok(()) => {
                let settings = state.store.get_settings().unwrap_or_else(|_| json!({}));
                let privacy = settings
                    .get("privacy_mode")
                    .and_then(|v| v.as_str())
                    .unwrap_or("hybrid");
                let providers = state.router.refresh_all(privacy).await;
                broadcast_json(&state.events, &json!({ "type": "providers", "providers": providers }));
            }
            Err(err) => {
                send_json(
                    sender,
                    &json!({ "type": "error", "code": "secret", "message": err }),
                )
                .await;
            }
        },
        ClientMessage::ProvidersRefresh { .. } => {
            let settings = state.store.get_settings().unwrap_or_else(|_| json!({}));
            let privacy = settings
                .get("privacy_mode")
                .and_then(|v| v.as_str())
                .unwrap_or("hybrid");
            let providers = state.router.refresh_all(privacy).await;
            broadcast_json(&state.events, &json!({ "type": "providers", "providers": providers }));
        }
        ClientMessage::ConversationNew => {
            cancel_active_run(state);
            match state.store.new_conversation("New chat") {
                Ok(id) => {
                    *state.active_conv.lock().unwrap_or_else(|e| e.into_inner()) = Some(id);
                    broadcast_json(&state.events, &json!({ "type": "history", "messages": [] }));
                }
                Err(err) => {
                    send_json(
                        sender,
                        &json!({ "type": "error", "code": "store", "message": err.to_string() }),
                    )
                    .await;
                }
            }
        }
        ClientMessage::AuditQuery {
            before_id,
            tool,
            min_tier,
            limit,
        } => {
            let append = before_id.is_some();
            match state
                .store
                .query_audit(before_id, tool.as_deref(), min_tier, limit.unwrap_or(50))
            {
                Ok((rows, has_more)) => {
                    let items: Vec<AuditItem> = rows
                        .into_iter()
                        .map(|r| AuditItem {
                            id: r.id,
                            ts: r.ts,
                            run_id: r.run_id,
                            tool: r.tool,
                            args: serde_json::from_str(&r.args_json).unwrap_or_else(|_| json!({})),
                            tier: r.tier,
                            decision: r.decision,
                            decided_by: r.decided_by,
                            status: r.status,
                            duration_ms: r.duration_ms,
                            error: r.error,
                            engine: r.engine,
                            contract_id: r.contract_id,
                        })
                        .collect();
                    send_json(
                        sender,
                        &json!({ "type": "audit.page", "items": items, "has_more": has_more, "append": append }),
                    )
                    .await;
                }
                Err(err) => {
                    send_json(
                        sender,
                        &json!({ "type": "error", "code": "audit", "message": err.to_string() }),
                    )
                    .await;
                }
            }
        }
        ClientMessage::RunCancel => {
            let was_active = cancel_active_run(state);
            if was_active {
                broadcast_json(
                    &state.events,
                    &json!({ "type": "assistant.done", "run_id": "", "cancelled": true }),
                );
            }
            broadcast_json(
                &state.events,
                &json!({ "type": "state", "state": AgentState::Idle, "detail": "Stopped." }),
            );
        }
        ClientMessage::WindowControl { action } => {
            if let Some(cb) = &state.on_window_control {
                cb(&action);
            }
        }
        ClientMessage::VoicePreview { voice } => {
            let mut preview_settings = state.store.get_settings().unwrap_or_else(|_| json!({}));
            if let Some(obj) = preview_settings.as_object_mut() {
                let v = obj.entry("voice").or_insert_with(|| json!({}));
                if let Some(vo) = v.as_object_mut() {
                    vo.insert("speak".into(), Value::Bool(true));
                    if !voice.trim().is_empty() {
                        vo.insert("tts_voice".into(), Value::String(voice.trim().to_string()));
                    }
                }
            }
            if state.active_run.lock().is_ok_and(|g| g.is_none()) {
                state.barge_in.clear();
            }
            spawn_speak(
                state,
                &preview_settings,
                "Good day. I am Dracula, at your service.",
                "Good day. I am Dracula, at your service.",
            );
        }
        ClientMessage::ClientError { message, stack } => {
            warn!(target: "dracula_hud", "HUD error: {message} {:?}", stack);
        }
        ClientMessage::Hello { .. } => {}
        _ => {
            send_json(
                sender,
                &json!({
                    "type": "notice",
                    "level": "info",
                    "message": "This action is not migrated to the Rust backend yet (see docs/RUST_MIGRATION.md Phase 3–5). Legacy Python runtime under src/dracula/ remains available."
                }),
            )
            .await;
        }
    }
}

fn parse_nvidia_smi(raw: &str) -> Option<Value> {
    let line = raw.lines().find(|l| !l.trim().is_empty())?;
    let cols: Vec<&str> = line.split(',').map(str::trim).collect();
    if cols.len() < 5 {
        return None;
    }
    let name = cols[0].to_string();
    let percent = cols[1].parse::<f64>().ok()?;
    let used_mb = cols[2].parse::<f64>().ok()?;
    let total_mb = cols[3].parse::<f64>().ok()?;
    let temp_c = cols[4].parse::<f64>().ok();
    Some(json!({
        "name": name,
        "percent": percent.round(),
        "vram_used_gb": (used_mb / 1024.0 * 100.0).round() / 100.0,
        "vram_total_gb": (total_mb / 1024.0 * 100.0).round() / 100.0,
        "temp_c": temp_c.map(|t| t.round()),
    }))
}

fn sample_gpu_nvidia_smi() -> Option<Value> {
    let mut cmd = std::process::Command::new("nvidia-smi");
    cmd.args([
        "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu",
        "--format=csv,noheader,nounits",
    ])
    .stdin(std::process::Stdio::null())
    .stderr(std::process::Stdio::null());
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x0800_0000); // CREATE_NO_WINDOW
    }
    let out = cmd.output().ok()?;
    if !out.status.success() {
        return None;
    }
    parse_nvidia_smi(&String::from_utf8_lossy(&out.stdout))
}

fn sample_telemetry(
    sys: &mut System,
    disks: &Disks,
    nets: &Networks,
    prev_net: &mut (u64, u64),
    gpu: Option<Value>,
    top_cache: &mut Vec<TopProcess>,
    refresh_procs: bool,
) -> Telemetry {
    sys.refresh_cpu_usage();
    sys.refresh_memory();
    if refresh_procs {
        sys.refresh_processes(sysinfo::ProcessesToUpdate::All, true);
    }

    let cpu_percent = (sys.global_cpu_usage() as f64 * 10.0).round() / 10.0;
    let ram_total_gb = (sys.total_memory() as f64 / 1_073_741_824.0 * 100.0).round() / 100.0;
    let ram_used_gb = (sys.used_memory() as f64 / 1_073_741_824.0 * 100.0).round() / 100.0;
    let ram_percent = if ram_total_gb > 0.0 {
        ((ram_used_gb / ram_total_gb) * 1000.0).round() / 10.0
    } else {
        0.0
    };

    let disk_list: Vec<DiskInfo> = disks
        .iter()
        .map(|d| {
            let total_gb = d.total_space() as f64 / 1_073_741_824.0;
            let free_gb = d.available_space() as f64 / 1_073_741_824.0;
            let percent = if total_gb > 0.0 {
                ((total_gb - free_gb) / total_gb * 1000.0).round() / 10.0
            } else {
                0.0
            };
            DiskInfo {
                mount: d.mount_point().to_string_lossy().into_owned(),
                free_gb: (free_gb * 10.0).round() / 10.0,
                total_gb: (total_gb * 10.0).round() / 10.0,
                percent,
            }
        })
        .take(4)
        .collect();

    let (mut rx_total, mut tx_total) = (0u64, 0u64);
    for (_, data) in nets.iter() {
        rx_total = rx_total.saturating_add(data.total_received());
        tx_total = tx_total.saturating_add(data.total_transmitted());
    }
    let net_down_kbps = if prev_net.0 > 0 {
        rx_total.saturating_sub(prev_net.0) as f64 / 1024.0
    } else {
        0.0
    };
    let net_up_kbps = if prev_net.1 > 0 {
        tx_total.saturating_sub(prev_net.1) as f64 / 1024.0
    } else {
        0.0
    };
    *prev_net = (rx_total, tx_total);

    if refresh_procs {
        let mut by_name: HashMap<String, (f64, f64, usize)> = HashMap::new();
        for proc_info in sys.processes().values() {
            let name = proc_info.name().to_string_lossy().into_owned();
            let entry = by_name.entry(name).or_insert((0.0, 0.0, 0));
            entry.0 += proc_info.memory() as f64 / 1_048_576.0;
            entry.1 += proc_info.cpu_usage() as f64;
            entry.2 += 1;
        }
        let mut top: Vec<TopProcess> = by_name
            .into_iter()
            .map(|(name, (mem_mb, cpu_percent, count))| TopProcess {
                name,
                mem_mb: (mem_mb * 10.0).round() / 10.0,
                cpu_percent: (cpu_percent * 10.0).round() / 10.0,
                count,
            })
            .collect();
        top.sort_by(|a, b| b.mem_mb.partial_cmp(&a.mem_mb).unwrap_or(std::cmp::Ordering::Equal));
        top.truncate(5);
        *top_cache = top;
    }

    Telemetry {
        cpu_percent,
        ram_percent,
        ram_used_gb,
        ram_total_gb,
        gpu,
        disks: disk_list,
        net_down_kbps: (net_down_kbps * 10.0).round() / 10.0,
        net_up_kbps: (net_up_kbps * 10.0).round() / 10.0,
        battery: None,
        top: top_cache.clone(),
    }
}

pub fn build_router(state: AppState, ui_dist: PathBuf) -> Router {
    let index = ui_dist.join("index.html");
    let spa = ServeDir::new(ui_dist).not_found_service(ServeFile::new(index));
    Router::new()
        .route("/api/health", get(health))
        .route("/ws", get(ws_handler))
        .route("/ws/voice", get(ws_voice_handler))
        .fallback_service(spa)
        .with_state(state)
}

pub struct ServerHandle {
    pub port: u16,
    pub token: String,
    pub url: String,
    py_bridge: Arc<PyBridge>,
    shutdown_tx: Option<tokio::sync::oneshot::Sender<()>>,
    hotkeys: Arc<Mutex<Option<hotkeys::HotkeyHandle>>>,
    orb_child: Arc<Mutex<Option<std::process::Child>>>,
    voice_child: Arc<Mutex<Option<std::process::Child>>>,
    control_file: PathBuf,
}

impl ServerHandle {
    pub fn shutdown(mut self) {
        if let Some(hk) = self.hotkeys.lock().unwrap_or_else(|e| e.into_inner()).take() {
            hk.stop();
        }
        if let Some(mut orb) = self.orb_child.lock().unwrap_or_else(|e| e.into_inner()).take() {
            let _ = orb.kill();
            let _ = orb.wait();
        }
        if let Some(mut vc) = self.voice_child.lock().unwrap_or_else(|e| e.into_inner()).take() {
            let _ = vc.kill();
            let _ = vc.wait();
        }
        let _ = std::fs::remove_file(&self.control_file);
        if let Some(tx) = self.shutdown_tx.take() {
            let _ = tx.send(());
        }
        let bridge = self.py_bridge.clone();
        std::thread::spawn(move || {
            if let Ok(rt) = tokio::runtime::Builder::new_current_thread().enable_all().build() {
                rt.block_on(bridge.shutdown());
            }
        });
    }
}

fn find_python_exe(root: &std::path::Path) -> Option<PathBuf> {
    if let Ok(explicit) = std::env::var("DRACULA_PYTHON") {
        let p = PathBuf::from(explicit);
        if p.is_file() {
            return Some(p);
        }
    }
    [
        root.join(".venv").join("Scripts").join("pythonw.exe"),
        root.join(".venv").join("Scripts").join("python.exe"),
        root.join(".venv").join("bin").join("python"),
        root.join(".venv").join("bin").join("python3"),
    ]
    .into_iter()
    .find(|p| p.is_file())
}

pub fn run_doctor(explicit_root: Option<PathBuf>) -> Value {
    let root = explicit_root.unwrap_or_else(root_dir);
    let _ = load_dotenv(root.join(".env"));
    let packs = load_all(root.join("packs"));
    let rt = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .expect("doctor tokio runtime");
    rt.block_on(async move {
        let py_bridge = Arc::new(PyBridge::new(&root));
        let bridge_tools = py_bridge.refresh_catalog().await.unwrap_or_default();
        let total_tools = merged_tools_json(&py_bridge).await.len();
        let db = db_path(&root);
        let store_ok = Store::open(&db, None).is_ok();
        let router = ProviderRouter::new();
        let vault = router.vault_keys();
        let report = json!({
            "runtime": "rust+python-bridge",
            "version": APP_VERSION,
            "protocol": PROTOCOL_VERSION,
            "phase": 6,
            "os": std::env::consts::OS,
            "arch": std::env::consts::ARCH,
            "packs_loaded": packs.len(),
            "rust_tools": tool_info_json().len(),
            "python_bridge_available": py_bridge.is_available(),
            "python_bridge_tools": bridge_tools.len(),
            "tools_offered": total_tools,
            "sqlite_ok": store_ok,
            "ui_dist_present": root.join("ui").join("dist").join("index.html").is_file(),
            "configured_providers": vault,
        });
        py_bridge.shutdown().await;
        report
    })
}

/// Start the Dracula backend on a dedicated background Tokio thread.
/// Falls back to an ephemeral loopback port if `preferred_port` is already in use.
pub fn spawn_server(
    preferred_port: u16,
    explicit_root: Option<PathBuf>,
    on_summon: Option<SummonFn>,
    on_window_control: Option<WindowControlFn>,
) -> Result<ServerHandle, String> {
    let (ready_tx, ready_rx) = std::sync::mpsc::channel::<Result<ServerHandle, String>>();
    std::thread::Builder::new()
        .name("dracula-server-rt".into())
        .spawn(move || {
            let rt = match tokio::runtime::Builder::new_multi_thread().enable_all().build() {
                Ok(r) => r,
                Err(e) => {
                    let _ = ready_tx.send(Err(format!("Failed to start Tokio runtime: {e}")));
                    return;
                }
            };
            rt.block_on(async move {
                let root = explicit_root.unwrap_or_else(root_dir);
                let _ = load_dotenv(root.join(".env"));
                let packs = Arc::new(load_all(root.join("packs")));
                let py_bridge = Arc::new(PyBridge::new(&root));
                let bridge_tools = py_bridge.refresh_catalog().await.unwrap_or_default();
                let total_tools = merged_tools_json(&py_bridge).await.len();
                info!(
                    "Loaded {} language packs, {} native Rust tools, {} Python bridge tools ({} total offered)",
                    packs.len(),
                    tool_info_json().len(),
                    bridge_tools.len(),
                    total_tools
                );

                let db = db_path(&root);
                let store = match Store::open(&db, None) {
                    Ok(s) => Arc::new(s),
                    Err(e) => {
                        let _ = ready_tx.send(Err(format!("Failed to open SQLite store: {e}")));
                        return;
                    }
                };
                let timers = match TimerManager::open(&db) {
                    Ok(t) => Arc::new(t),
                    Err(e) => {
                        let _ = ready_tx.send(Err(format!("Failed to open SQLite timers: {e}")));
                        return;
                    }
                };
                let router = Arc::new(ProviderRouter::new());
                let token = launch_token();
                let (events, _) = broadcast::channel::<String>(128);
                let (voice_tx, _) = broadcast::channel::<String>(32);
                let is_desktop_mode = on_summon.is_some();
                let initial_wake = default_wake_status(if is_desktop_mode { "starting" } else { "off" });
                let state = AppState {
                    store,
                    router,
                    timers: timers.clone(),
                    py_bridge: py_bridge.clone(),
                    packs,
                    token: token.clone(),
                    events: events.clone(),
                    voice_tx,
                    wake_status: Arc::new(Mutex::new(initial_wake)),
                    active_conv: Arc::new(Mutex::new(None)),
                    active_run: Arc::new(Mutex::new(None)),
                    pending_approvals: Arc::new(Mutex::new(HashMap::new())),
                    barge_in: BargeInFlag::new(),
                    on_summon: on_summon.clone(),
                    on_window_control,
                };

                let listener = match tokio::net::TcpListener::bind(SocketAddr::from(([127, 0, 0, 1], preferred_port))).await {
                    Ok(l) => l,
                    Err(_) => match tokio::net::TcpListener::bind(SocketAddr::from(([127, 0, 0, 1], 0))).await {
                        Ok(l) => l,
                        Err(e) => {
                            let _ = ready_tx.send(Err(format!("Failed to bind loopback port: {e}")));
                            return;
                        }
                    },
                };
                let bound_port = listener.local_addr().map(|a| a.port()).unwrap_or(preferred_port);
                let url = format!("http://127.0.0.1:{bound_port}/#t={token}");
                let data_dir = db.parent().map(PathBuf::from).unwrap_or_else(|| root.join("data"));
                let _ = std::fs::create_dir_all(&data_dir);
                let control_file = data_dir.join("control.json");
                let control_payload = json!({
                    "url": format!("http://127.0.0.1:{bound_port}"),
                    "host": "127.0.0.1",
                    "port": bound_port,
                    "token": token,
                    "pid": std::process::id(),
                });
                let _ = std::fs::write(&control_file, control_payload.to_string());

                // Launch the floating native Win32/GTK animated Orb overlay and wake-word listener in desktop mode.
                let orb_child = Arc::new(Mutex::new(if is_desktop_mode {
                    find_python_exe(&root).and_then(|py| {
                        let code = format!(
                            "from pathlib import Path; from dracula.core.orb.child import run_orb_child; raise SystemExit(run_orb_child(data_dir=Path(r'{}'), emit_heartbeats=False, parent_pid={}))",
                            data_dir.display(),
                            std::process::id()
                        );
                        std::process::Command::new(py)
                            .args(["-c", &code])
                            .current_dir(&root)
                            .stdin(std::process::Stdio::null())
                            .stdout(std::process::Stdio::null())
                            .stderr(std::process::Stdio::null())
                            .spawn()
                            .ok()
                    })
                } else {
                    None
                }));
                let voice_child = Arc::new(Mutex::new(if is_desktop_mode {
                    find_python_exe(&root).and_then(|py| {
                        let code = format!(
                            "from pathlib import Path; from dracula.core.voice_child import run_voice_child; raise SystemExit(run_voice_child(data_dir=Path(r'{}'), emit_heartbeats=False, parent_pid={}))",
                            data_dir.display(),
                            std::process::id()
                        );
                        std::process::Command::new(py)
                            .args(["-c", &code])
                            .current_dir(&root)
                            .stdin(std::process::Stdio::null())
                            .stdout(std::process::Stdio::null())
                            .stderr(std::process::Stdio::null())
                            .spawn()
                            .ok()
                    })
                } else {
                    None
                }));

                let probe_router = state.router.clone();
                let probe_store = state.store.clone();
                let probe_events = state.events.clone();
                tokio::spawn(async move {
                    let privacy = probe_store
                        .get_settings()
                        .ok()
                        .and_then(|s| s.get("privacy_mode").and_then(|v| v.as_str()).map(str::to_string))
                        .unwrap_or_else(|| "hybrid".into());
                    let providers = probe_router.refresh_all(&privacy).await;
                    broadcast_json(&probe_events, &json!({ "type": "providers", "providers": providers }));
                });

                let timer_events = events.clone();
                tokio::spawn(async move {
                    let mut ticker = tokio::time::interval(Duration::from_secs(1));
                    loop {
                        ticker.tick().await;
                        if let Ok(due) = timers.pop_due() {
                            for t in due {
                                broadcast_json(&timer_events, &json!({ "type": "schedule.fire", "name": t.label, "id": t.id }));
                            }
                        }
                    }
                });

                tokio::spawn(async move {
                    let mut sys = System::new_all();
                    let mut disks = Disks::new_with_refreshed_list();
                    let mut nets = Networks::new_with_refreshed_list();
                    let mut prev_net = (0u64, 0u64);
                    let mut gpu_cache: Option<Value> = None;
                    let mut top_cache: Vec<TopProcess> = Vec::new();
                    let mut ticks: u64 = 0;
                    let mut ticker = tokio::time::interval(Duration::from_secs(2));
                    loop {
                        ticker.tick().await;
                        if events.receiver_count() == 0 {
                            continue;
                        }
                        let refresh_procs = ticks % 3 == 0;
                        if ticks % 2 == 0 {
                            gpu_cache = tokio::task::spawn_blocking(sample_gpu_nvidia_smi)
                                .await
                                .ok()
                                .flatten();
                        }
                        ticks = ticks.wrapping_add(1);
                        disks.refresh(true);
                        nets.refresh(true);
                        let sample = sample_telemetry(
                            &mut sys,
                            &disks,
                            &nets,
                            &mut prev_net,
                            gpu_cache.clone(),
                            &mut top_cache,
                            refresh_procs,
                        );
                        let mut val = serde_json::to_value(sample).unwrap_or_else(|_| json!({}));
                        if let Some(obj) = val.as_object_mut() {
                            obj.insert("type".into(), Value::String("telemetry".into()));
                        }
                        let _ = events.send(val.to_string());
                    }
                });

                let hotkey_events_summon = state.events.clone();
                let hotkey_state_kill = state.clone();
                let hk = hotkeys::start(
                    Arc::new(move || {
                        if let Some(cb) = &on_summon {
                            cb();
                        }
                        broadcast_json(&hotkey_events_summon, &json!({ "type": "ui.focus", "reason": "hotkey" }));
                    }),
                    Arc::new(move || {
                        let was_active = cancel_active_run(&hotkey_state_kill);
                        if was_active {
                            broadcast_json(&hotkey_state_kill.events, &json!({ "type": "assistant.done", "run_id": "", "cancelled": true }));
                        }
                        broadcast_json(&hotkey_state_kill.events, &json!({ "type": "state", "state": AgentState::Idle, "detail": "Stopped by kill switch." }));
                    }),
                );
                info!("Hotkeys: {} ({})", hk.status.backend, hk.status.detail);
                let hk_slot = Arc::new(Mutex::new(Some(hk)));

                let (shutdown_tx, shutdown_rx) = tokio::sync::oneshot::channel::<()>();
                let _ = ready_tx.send(Ok(ServerHandle {
                    port: bound_port,
                    token,
                    url: url.clone(),
                    py_bridge: py_bridge.clone(),
                    shutdown_tx: Some(shutdown_tx),
                    hotkeys: hk_slot,
                    orb_child,
                    voice_child,
                    control_file,
                }));

                let app = build_router(state, root.join("ui").join("dist"));
                info!("Dracula Rust server listening at {url}");
                let _ = axum::serve(listener, app)
                    .with_graceful_shutdown(async move {
                        let _ = shutdown_rx.await;
                    })
                    .await;
                py_bridge.shutdown().await;
            });
        })
        .map_err(|e| format!("Failed to spawn server thread: {e}"))?;

    ready_rx
        .recv()
        .map_err(|_| "Server thread exited before becoming ready.".to_string())?
}

pub fn run_blocking(port: u16) -> Result<(), String> {
    let handle = spawn_server(port, None, None, None)?;
    let _url = handle.url.clone();
    loop {
        std::thread::park();
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn token_verification_rejects_wrong_tokens() {
        let expected = "0123456789abcdef0123456789abcdef";
        assert!(verify_token(expected, expected));
        assert!(!verify_token("wrong", expected));
        assert!(!verify_token("0123456789abcdef0123456789abcdee", expected));
        let parsed: ClientMessage =
            serde_json::from_str(r#"{"type":"voice.preview","voice":"Microsoft George"}"#).unwrap();
        assert!(matches!(parsed, ClientMessage::VoicePreview { voice } if voice == "Microsoft George"));
    }

    #[test]
    fn language_lock_enforces_english_for_english_input() {
        let en = build_system_prompt("Open Chrome and search YouTube");
        assert!(en.contains("strictly in English only"));
        let hi = build_system_prompt("क्रोम खोलो और आवाज़ कम करो");
        assert!(hi.contains("Devanagari"));
        let hl = build_system_prompt("chrome kholo aur volume kam karo");
        assert!(hl.contains("Hinglish"));
    }

    #[test]
    fn speech_helpers_and_stuck_guard_behave_safely() {
        assert!(should_speak(&json!({})));
        assert!(!should_speak(&json!({ "voice": { "speak": false } })));
        assert_eq!(detect_reply_language("Open Chrome"), "en");
        assert_eq!(detect_reply_language("क्रोम खोलो"), "hi");
        assert_eq!(concise_for_speech("**Done** `ok` #1", 80), "Done ok 1");

        let mut last = None;
        let mut count = 0;
        assert!(!update_stuck_guard(&mut last, &mut count, "files_read:a", true));
        assert!(update_stuck_guard(&mut last, &mut count, "files_read:a", true));
        assert!(!update_stuck_guard(&mut last, &mut count, "files_read:a", false));
        assert_eq!(count, 0);

        let hinted = build_system_prompt_with_hints("Open notepad", "Playbook: search -> copy");
        assert!(hinted.contains("Playbook: search -> copy"));
    }

    #[test]
    fn safe_new_note_write_only_allows_new_plain_text_when_requested() {
        let mut gate = ContractGate::default();
        let save_contract = gate.open_for("Search and save result in notepad").clone();
        let tmp = std::env::temp_dir().join("dracula_nonexistent_test_note_987654.txt");
        let _ = std::fs::remove_file(&tmp);

        assert!(is_safe_new_note_write(
            &save_contract,
            "files_write",
            &json!({ "path": tmp.to_string_lossy(), "content": "hello" }),
            Autonomy::Trusted
        ));
        assert!(!is_safe_new_note_write(
            &save_contract,
            "files_write",
            &json!({ "path": tmp.to_string_lossy(), "content": "hello" }),
            Autonomy::Guarded
        ));
        assert!(!is_safe_new_note_write(
            &save_contract,
            "files_write",
            &json!({ "path": tmp.to_string_lossy(), "content": "hello", "overwrite": true }),
            Autonomy::Trusted
        ));
        assert!(!is_safe_new_note_write(
            &save_contract,
            "files_write",
            &json!({ "path": "C:\\Users\\me\\Desktop\\evil.ps1", "content": "x" }),
            Autonomy::Trusted
        ));
        assert!(!is_safe_new_note_write(
            &save_contract,
            "files_write",
            &json!({ "path": "C:\\Users\\me\\.env", "content": "x" }),
            Autonomy::Trusted
        ));
        assert!(!is_safe_new_note_write(
            &save_contract,
            "shell_run",
            &json!({ "command": "dir" }),
            Autonomy::Trusted
        ));
        let mut gate2 = ContractGate::default();
        let chat_contract = gate2.open_for("What is the weather?").clone();
        assert!(!is_safe_new_note_write(
            &chat_contract,
            "files_write",
            &json!({ "path": tmp.to_string_lossy(), "content": "hello" }),
            Autonomy::Trusted
        ));
    }

    #[test]
    fn parses_nvidia_smi_csv_output() {
        let g = parse_nvidia_smi("NVIDIA GeForce RTX 2050, 32, 682, 4096, 57\n").unwrap();
        assert_eq!(g["name"], "NVIDIA GeForce RTX 2050");
        assert_eq!(g["percent"], 32.0);
        assert_eq!(g["vram_total_gb"], 4.0);
        assert_eq!(g["temp_c"], 57.0);
        assert!(parse_nvidia_smi("garbage").is_none());
    }

    #[tokio::test]
    async fn health_endpoint_reports_rust_phase_6() {
        let resp = health().await.into_response();
        assert!(resp.status().is_success());
        let body = axum::body::to_bytes(resp.into_body(), 4096).await.unwrap();
        let json: Value = serde_json::from_slice(&body).unwrap();
        assert_eq!(json["ok"], true);
        assert_eq!(json["runtime"], "rust");
        assert_eq!(json["phase"], 6);
        assert_eq!(json["protocol"], PROTOCOL_VERSION);
    }
}
