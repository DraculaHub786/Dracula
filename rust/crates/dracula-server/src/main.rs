//! Pure-Rust HTTP/WebSocket server for the Dracula React HUD (`127.0.0.1` loopback only, SEC-2).
//!
//! Phase 1 implements health checks, token-authenticated WebSocket v1, live `sysinfo` telemetry,
//! SQLite settings/conversation/audit operations, and SPA hosting for `ui/dist`. Unmigrated LLM
//! and tool actions report an explicit Phase 2/3 notice rather than returning fake success.

use std::collections::HashMap;
use std::net::SocketAddr;
use std::path::PathBuf;
use std::sync::Arc;
use std::time::Duration;

use axum::extract::ws::{CloseFrame, Message, WebSocket, WebSocketUpgrade};
use axum::extract::State;
use axum::response::IntoResponse;
use axum::routing::get;
use axum::{Json, Router};
use dracula_core::protocol::{
    AgentState, AuditItem, ClientMessage, DiskInfo, Telemetry, TopProcess, APP_VERSION,
    PROTOCOL_VERSION,
};
use dracula_core::store::{Store, CURRENT_SCHEMA_VERSION};
use futures_util::{SinkExt, StreamExt};
use serde_json::{json, Value};
use subtle::ConstantTimeEq;
use sysinfo::{Disks, Networks, System};
use tokio::sync::broadcast;
use tower_http::services::{ServeDir, ServeFile};
use tracing::{info, warn};
use uuid::Uuid;

const DEFAULT_PORT: u16 = 47821;
const WS_CLOSE_UNAUTHORIZED: u16 = 4401;

#[derive(Clone)]
pub struct AppState {
    pub store: Arc<Store>,
    pub token: String,
    pub events: broadcast::Sender<String>,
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
        "phase": 1,
        "safe_mode": false,
        "sqlite_schema": CURRENT_SCHEMA_VERSION,
    }))
}

async fn ws_handler(ws: WebSocketUpgrade, State(state): State<AppState>) -> impl IntoResponse {
    ws.on_upgrade(move |socket| handle_socket(socket, state))
}

fn ready_payload(state: &AppState) -> Value {
    let settings = state.store.get_settings().unwrap_or_else(|_| json!({}));
    json!({
        "type": "ready",
        "v": PROTOCOL_VERSION,
        "version": APP_VERSION,
        "state": AgentState::Idle,
        "settings": settings,
        "providers": [],
        "history": [],
        "approvals": [],
        "hotkeys": { "summon": "Ctrl+Alt+J", "kill": "Ctrl+Alt+BackSpace" },
        "busy": false,
        "has_window": false,
        "can_background": false,
        "integrations": {
            "email": { "configured": false, "has_password": false },
            "mcp": [],
            "tool_count": 0,
            "tools": [],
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
            "vault": []
        }
    })
}

fn verify_token(provided: &str, expected: &str) -> bool {
    provided.len() == expected.len() && provided.as_bytes().ct_eq(expected.as_bytes()).unwrap_u8() == 1
}

async fn handle_socket(socket: WebSocket, state: AppState) {
    let (mut sender, mut receiver) = socket.split();

    // First frame MUST be `{ "type": "hello", "token": ..., "v": 1 }`.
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
        .send(Message::Text(ready_payload(&state).to_string().into()))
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

async fn handle_client_message(
    msg: ClientMessage,
    state: &AppState,
    sender: &mut futures_util::stream::SplitSink<WebSocket, Message>,
) {
    match msg {
        ClientMessage::SettingsSet { patch } => match state.store.update_settings(&patch) {
            Ok(updated) => {
                let out = json!({ "type": "settings", "settings": updated });
                let _ = state.events.send(out.to_string());
            }
            Err(err) => {
                send_json(
                    sender,
                    &json!({ "type": "error", "code": "settings", "message": err.to_string() }),
                )
                .await;
            }
        },
        ClientMessage::ConversationNew => match state.store.new_conversation("New chat") {
            Ok(_) => {
                let _ = state.events.send(json!({ "type": "history", "messages": [] }).to_string());
            }
            Err(err) => {
                send_json(
                    sender,
                    &json!({ "type": "error", "code": "store", "message": err.to_string() }),
                )
                .await;
            }
        },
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
            let _ = state
                .events
                .send(json!({ "type": "state", "state": AgentState::Idle, "detail": "Stopped." }).to_string());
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
                    "message": "This action is not migrated to the Rust backend yet (see docs/RUST_MIGRATION.md Phase 2/3). Legacy Python runtime under src/dracula/ remains available."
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

#[tokio::main]
async fn main() {
    tracing_subscriber::fmt()
        .with_env_filter(
            tracing_subscriber::EnvFilter::try_from_default_env().unwrap_or_else(|_| "info".into()),
        )
        .init();

    let root = root_dir();
    let store = Arc::new(
        Store::open(db_path(&root), None).expect("failed to open SQLite store"),
    );
    let token = launch_token();
    let port: u16 = std::env::var("DRACULA_PORT")
        .ok()
        .and_then(|s| s.parse().ok())
        .unwrap_or(DEFAULT_PORT);
    let (events, _) = broadcast::channel::<String>(64);
    let state = AppState {
        store,
        token: token.clone(),
        events: events.clone(),
    };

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

    let app = build_router(state, root.join("ui").join("dist"));
    let addr = SocketAddr::from(([127, 0, 0, 1], port));
    let listener = tokio::net::TcpListener::bind(addr)
        .await
        .expect("failed to bind loopback port");
    info!("Dracula Rust server listening at http://{addr}/#t={token}");
    axum::serve(listener, app).await.expect("server exited");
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
    async fn health_endpoint_reports_rust_runtime() {
        let resp = health().await.into_response();
        assert!(resp.status().is_success());
        let body = axum::body::to_bytes(resp.into_body(), 4096).await.unwrap();
        let json: Value = serde_json::from_slice(&body).unwrap();
        assert_eq!(json["ok"], true);
        assert_eq!(json["runtime"], "rust");
        assert_eq!(json["protocol"], PROTOCOL_VERSION);
    }
}
