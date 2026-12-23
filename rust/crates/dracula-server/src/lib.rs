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
use dracula_core::gate::ContractGate;
use dracula_core::packs::{load_all, match_any, CompiledPack};
use dracula_core::policy::{decide, Action, Autonomy};
use dracula_core::protocol::{
    AgentState, AuditItem, ClientMessage, DiskInfo, Telemetry, TopProcess, APP_VERSION,
    PROTOCOL_VERSION,
};
use dracula_core::store::{Store, CURRENT_SCHEMA_VERSION};
use dracula_overlay::hotkeys;
use dracula_providers::secrets::load_dotenv;
use dracula_providers::{ChatMessage, ProviderRouter, Role};
use dracula_tools::py_bridge::{PyBridge, PyToolMeta};
use dracula_tools::timers::TimerManager;
use dracula_tools::{effects_set, execute as exec_tool, lookup as lookup_tool, tool_info_json, verifier};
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
const SYSTEM_PROMPT: &str = "You are Dracula, a concise, honest desktop voice assistant. Reply in the language the user speaks (English, Hindi, Hinglish, or Marathi). Never claim you executed a desktop or browser action unless a tool actually ran and verified it.";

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
    pub active_conv: Arc<Mutex<Option<String>>>,
    pub active_run: Arc<Mutex<Option<AbortHandle>>>,
    pub pending_approvals: Arc<Mutex<HashMap<String, PendingApproval>>>,
    pub barge_in: BargeInFlag,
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
            "wake": {
                "state": "off",
                "error": "",
                "device": "",
                "wakes": 0,
                "silent": true,
                "speech": "off",
                "utterances": 0,
                "near_misses": []
            },
            "voices": [],
            "default_voice": "",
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

fn cancel_active_run(state: &AppState) -> bool {
    state.barge_in.trip();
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
            let role = match item.get("role").and_then(|v| v.as_str()) {
                Some("user") => Role::User,
                Some("assistant") => Role::Assistant,
                _ => return None,
            };
            let content = item.get("text").and_then(|v| v.as_str())?.to_string();
            Some(ChatMessage { role, content })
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
    broadcast_json(
        &state.events,
        &json!({ "type": "state", "state": AgentState::Thinking, "detail": "Thinking..." }),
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

            if verdict.allowed && decision.action == Action::Allow {
                run_tool_execution(
                    state_dispatch, run_id_d, call_id, conv_d, contract.id, name,
                    tier as u8, description, args_val, m.spoken, use_bridge, Vec::new(), "policy",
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

    let state_task = state.clone();
    let run_id_task = run_id.clone();
    let handle = tokio::spawn(async move {
        let (delta_tx, mut delta_rx) = mpsc::channel::<String>(64);
        let events_forward = state_task.events.clone();
        let run_for_delta = run_id_task.clone();
        let mut started = false;

        let forwarder = tokio::spawn(async move {
            while let Some(chunk) = delta_rx.recv().await {
                if !started {
                    started = true;
                }
                broadcast_json(
                    &events_forward,
                    &json!({ "type": "assistant.delta", "run_id": run_for_delta, "text": chunk }),
                );
            }
        });

        // Pre-announce the first candidate so the HUD displays provider/model while streaming.
        if let Some((spec, model)) = state_task.router.pick_candidates(&settings).first() {
            broadcast_json(
                &state_task.events,
                &json!({
                    "type": "assistant.start",
                    "run_id": run_id_task,
                    "provider": spec.id,
                    "provider_label": spec.label,
                    "model": model,
                }),
            );
        }

        let res = state_task
            .router
            .stream_with_fallback(&settings, SYSTEM_PROMPT, &messages, delta_tx)
            .await;
        let _ = forwarder.await;

        match res {
            Ok((spec, model, comp)) => {
                let _ = state_task.store.append_message(
                    &conv_id,
                    "assistant",
                    &comp.text,
                    Some(spec.id),
                    Some(&model),
                );
                broadcast_json(
                    &state_task.events,
                    &json!({
                        "type": "assistant.done",
                        "run_id": run_id_task,
                        "cancelled": false,
                        "has_tools": false,
                        "input_tokens": comp.input_tokens,
                        "output_tokens": comp.output_tokens,
                    }),
                );
                broadcast_json(
                    &state_task.events,
                    &json!({ "type": "state", "state": AgentState::Idle, "detail": "" }),
                );
            }
            Err(err) => {
                broadcast_json(
                    &state_task.events,
                    &json!({
                        "type": "error",
                        "code": err.kind,
                        "run_id": run_id_task,
                        "message": err.message,
                    }),
                );
                broadcast_json(
                    &state_task.events,
                    &json!({ "type": "state", "state": AgentState::Error, "detail": err.message }),
                );
            }
        }
        *state_task.active_run.lock().unwrap_or_else(|e| e.into_inner()) = None;
    });

    *state.active_run.lock().unwrap_or_else(|e| e.into_inner()) = Some(handle.abort_handle());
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
            if allow {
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
            }
        }
        ClientMessage::SettingsSet { patch } => match state.store.update_settings(&patch) {
            Ok(updated) => {
                broadcast_json(&state.events, &json!({ "type": "settings", "settings": updated }));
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

fn sample_telemetry(
    sys: &mut System,
    disks: &Disks,
    nets: &Networks,
    prev_net: &mut (u64, u64),
) -> Telemetry {
    sys.refresh_cpu_usage();
    sys.refresh_memory();
    sys.refresh_processes(sysinfo::ProcessesToUpdate::All, true);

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

    Telemetry {
        cpu_percent,
        ram_percent,
        ram_used_gb,
        ram_total_gb,
        gpu: None,
        disks: disk_list,
        net_down_kbps: (net_down_kbps * 10.0).round() / 10.0,
        net_up_kbps: (net_up_kbps * 10.0).round() / 10.0,
        battery: None,
        top,
    }
}

pub fn build_router(state: AppState, ui_dist: PathBuf) -> Router {
    let index = ui_dist.join("index.html");
    let spa = ServeDir::new(ui_dist).not_found_service(ServeFile::new(index));
    Router::new()
        .route("/api/health", get(health))
        .route("/ws", get(ws_handler))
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
}

impl ServerHandle {
    pub fn shutdown(mut self) {
        if let Some(hk) = self.hotkeys.lock().unwrap_or_else(|e| e.into_inner()).take() {
            hk.stop();
        }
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
                let state = AppState {
                    store,
                    router,
                    timers: timers.clone(),
                    py_bridge: py_bridge.clone(),
                    packs,
                    token: token.clone(),
                    events: events.clone(),
                    active_conv: Arc::new(Mutex::new(None)),
                    active_run: Arc::new(Mutex::new(None)),
                    pending_approvals: Arc::new(Mutex::new(HashMap::new())),
                    barge_in: BargeInFlag::new(),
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
                    let mut ticker = tokio::time::interval(Duration::from_secs(1));
                    loop {
                        ticker.tick().await;
                        if events.receiver_count() == 0 {
                            continue;
                        }
                        disks.refresh(true);
                        nets.refresh(true);
                        let sample = sample_telemetry(&mut sys, &disks, &nets, &mut prev_net);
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
