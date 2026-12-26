//! Pure-Rust LLM providers, routing, circuit breaker, model ladder, and privacy guard.

pub mod secrets;
pub mod sse;

use std::collections::BTreeMap;
use std::net::IpAddr;
use std::sync::Mutex;
use std::time::{Duration, Instant};

use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use thiserror::Error;
use tokio::sync::mpsc;
use url::Url;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ProviderKind {
    GeminiNative,
    OpenAiCompat,
    Anthropic,
}

#[derive(Debug, Clone, Copy)]
pub struct ProviderSpec {
    pub id: &'static str,
    pub label: &'static str,
    pub kind: ProviderKind,
    pub base_url: &'static str,
    pub local: bool,
    pub needs_key: bool,
    pub default_model: &'static str,
    pub key_help: &'static str,
}

pub const PROVIDERS: &[ProviderSpec] = &[
    ProviderSpec {
        id: "gemini",
        label: "Google Gemini",
        kind: ProviderKind::GeminiNative,
        base_url: "https://generativelanguage.googleapis.com/v1beta",
        local: false,
        needs_key: true,
        default_model: "gemini-flash-lite-latest",
        key_help: "aistudio.google.com -> Get API key",
    },
    ProviderSpec {
        id: "nvidia",
        label: "NVIDIA NIM",
        kind: ProviderKind::OpenAiCompat,
        base_url: "https://integrate.api.nvidia.com/v1",
        local: false,
        needs_key: true,
        default_model: "nvidia/nemotron-3.5-lightning-30b-a3b",
        key_help: "build.nvidia.com -> API key (nvapi-...)",
    },
    ProviderSpec {
        id: "anthropic",
        label: "Anthropic",
        kind: ProviderKind::Anthropic,
        base_url: "https://api.anthropic.com/v1",
        local: false,
        needs_key: true,
        default_model: "claude-sonnet-4-5",
        key_help: "console.anthropic.com -> API keys",
    },
    ProviderSpec {
        id: "openai",
        label: "OpenAI",
        kind: ProviderKind::OpenAiCompat,
        base_url: "https://api.openai.com/v1",
        local: false,
        needs_key: true,
        default_model: "gpt-4.1-mini",
        key_help: "platform.openai.com -> API keys",
    },
    ProviderSpec {
        id: "groq",
        label: "Groq",
        kind: ProviderKind::OpenAiCompat,
        base_url: "https://api.groq.com/openai/v1",
        local: false,
        needs_key: true,
        default_model: "llama-3.3-70b-versatile",
        key_help: "console.groq.com -> API keys",
    },
    ProviderSpec {
        id: "openrouter",
        label: "OpenRouter",
        kind: ProviderKind::OpenAiCompat,
        base_url: "https://openrouter.ai/api/v1",
        local: false,
        needs_key: true,
        default_model: "google/gemini-2.5-flash",
        key_help: "openrouter.ai -> Keys",
    },
    ProviderSpec {
        id: "lmstudio",
        label: "LM Studio",
        kind: ProviderKind::OpenAiCompat,
        base_url: "http://127.0.0.1:1234/v1",
        local: true,
        needs_key: false,
        default_model: "",
        key_help: "Local LM Studio server",
    },
    ProviderSpec {
        id: "ollama",
        label: "Ollama",
        kind: ProviderKind::OpenAiCompat,
        base_url: "http://127.0.0.1:11434/v1",
        local: true,
        needs_key: false,
        default_model: "",
        key_help: "Local Ollama server",
    },
    ProviderSpec {
        id: "dracula-local",
        label: "Dracula Local Model",
        kind: ProviderKind::OpenAiCompat,
        base_url: "http://127.0.0.1:8080/v1",
        local: true,
        needs_key: false,
        default_model: "",
        key_help: "Local OpenAI-compatible endpoint (llama.cpp / Ollama / LM Studio)",
    },
];

pub fn provider_by_id(id: &str) -> Option<&'static ProviderSpec> {
    PROVIDERS.iter().find(|p| p.id == id)
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Role {
    User,
    Assistant,
    Tool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ToolSchema {
    pub name: String,
    pub description: String,
    pub parameters: Value,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ChatMessage {
    pub role: Role,
    pub content: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub tool_call_id: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub tool_name: Option<String>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub tool_calls: Vec<ToolCall>,
    #[serde(default)]
    pub is_error: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub raw_gemini_parts: Option<Vec<Value>>,
}

impl ChatMessage {
    pub fn user(content: impl Into<String>) -> Self {
        Self {
            role: Role::User,
            content: content.into(),
            tool_call_id: None,
            tool_name: None,
            tool_calls: Vec::new(),
            is_error: false,
            raw_gemini_parts: None,
        }
    }

    pub fn assistant(content: impl Into<String>) -> Self {
        Self {
            role: Role::Assistant,
            content: content.into(),
            tool_call_id: None,
            tool_name: None,
            tool_calls: Vec::new(),
            is_error: false,
            raw_gemini_parts: None,
        }
    }

    pub fn assistant_tool_calls(
        content: impl Into<String>,
        tool_calls: Vec<ToolCall>,
        raw_gemini_parts: Vec<Value>,
    ) -> Self {
        Self {
            role: Role::Assistant,
            content: content.into(),
            tool_call_id: None,
            tool_name: None,
            tool_calls,
            is_error: false,
            raw_gemini_parts: (!raw_gemini_parts.is_empty()).then_some(raw_gemini_parts),
        }
    }

    pub fn tool_result(
        tool_call_id: impl Into<String>,
        tool_name: impl Into<String>,
        content: impl Into<String>,
        is_error: bool,
    ) -> Self {
        Self {
            role: Role::Tool,
            content: content.into(),
            tool_call_id: Some(tool_call_id.into()),
            tool_name: Some(tool_name.into()),
            tool_calls: Vec::new(),
            is_error,
            raw_gemini_parts: None,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ToolCall {
    pub id: String,
    pub name: String,
    pub args: Value,
}

#[derive(Debug, Clone, Default)]
pub struct Completion {
    pub text: String,
    pub tool_calls: Vec<ToolCall>,
    pub raw_gemini_parts: Vec<Value>,
    pub input_tokens: u64,
    pub output_tokens: u64,
}

#[derive(Debug, Clone, Error)]
#[error("{message}")]
pub struct ProviderError {
    pub message: String,
    pub retryable: bool,
    pub kind: &'static str,
    pub retry_after_s: Option<f64>,
}

impl ProviderError {
    pub fn new(message: impl Into<String>, retryable: bool, kind: &'static str, retry_after_s: Option<f64>) -> Self {
        Self {
            message: message.into(),
            retryable,
            kind,
            retry_after_s,
        }
    }
}

pub fn is_loopback_url(raw: &str) -> bool {
    let Ok(parsed) = Url::parse(raw) else {
        return false;
    };
    let Some(host) = parsed.host_str() else {
        return false;
    };
    let clean = host.trim_matches(['[', ']']);
    if clean.eq_ignore_ascii_case("localhost") {
        return true;
    }
    clean.parse::<IpAddr>().is_ok_and(|ip| ip.is_loopback())
}

/// Hard guard: `privacy_mode = "local"` blocks every non-loopback HTTP endpoint.
pub fn ensure_privacy_allowed(privacy_mode: &str, url: &str) -> Result<(), ProviderError> {
    if privacy_mode == "local" && !is_loopback_url(url) {
        return Err(ProviderError::new(
            "Blocked by privacy_mode=local: refusing non-loopback connection.",
            false,
            "privacy",
            None,
        ));
    }
    Ok(())
}

/// Per-provider circuit breaker (Closed -> Open after `threshold` failures -> Half-open after cooldown).
#[derive(Debug)]
pub struct CircuitBreaker {
    threshold: u32,
    cooldown: Duration,
    failures: Mutex<BTreeMap<String, (u32, Option<Instant>)>>,
}

impl CircuitBreaker {
    pub fn new(threshold: u32, cooldown: Duration) -> Self {
        Self {
            threshold: threshold.max(1),
            cooldown,
            failures: Mutex::new(BTreeMap::new()),
        }
    }

    pub fn is_open(&self, provider_id: &str) -> bool {
        let guard = self.failures.lock().unwrap_or_else(|e| e.into_inner());
        let Some(&(count, opened_at)) = guard.get(provider_id) else {
            return false;
        };
        if count < self.threshold {
            return false;
        }
        match opened_at {
            Some(at) => at.elapsed() < self.cooldown,
            None => false,
        }
    }

    pub fn record_success(&self, provider_id: &str) {
        let mut guard = self.failures.lock().unwrap_or_else(|e| e.into_inner());
        guard.remove(provider_id);
    }

    pub fn record_failure(&self, provider_id: &str) {
        let mut guard = self.failures.lock().unwrap_or_else(|e| e.into_inner());
        let entry = guard.entry(provider_id.to_string()).or_insert((0, None));
        entry.0 = entry.0.saturating_add(1);
        if entry.0 >= self.threshold {
            entry.1 = Some(Instant::now());
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TaskClass {
    Command,
    Chat,
    Plan,
    Vision,
    Speech,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum LadderTier {
    FastLocal,
    FastCloud,
    Smart,
    Premium,
}

pub fn classify_task(text: &str, has_tools: bool, has_nlu_match: bool) -> TaskClass {
    if has_nlu_match {
        return TaskClass::Command;
    }
    let trimmed = text.trim();
    if has_tools
        && (trimmed.split_whitespace().count() > 16
            || trimmed.contains('\n')
            || trimmed.contains(';')
            || trimmed.to_lowercase().contains(" and then "))
    {
        return TaskClass::Plan;
    }
    TaskClass::Chat
}

pub fn select_tier(task_class: TaskClass, privacy_mode: &str) -> LadderTier {
    if privacy_mode == "local" {
        return LadderTier::FastLocal;
    }
    match task_class {
        TaskClass::Command | TaskClass::Speech => LadderTier::FastCloud,
        TaskClass::Chat => LadderTier::FastCloud,
        TaskClass::Plan | TaskClass::Vision => LadderTier::Smart,
    }
}

#[derive(Debug)]
struct CachedStatus {
    state: String,
    detail: String,
    latency_ms: Option<u64>,
    models: Vec<String>,
    model: Option<String>,
}

pub struct ProviderRouter {
    breaker: CircuitBreaker,
    overrides: Mutex<BTreeMap<String, String>>,
    status: Mutex<BTreeMap<String, CachedStatus>>,
    cloud_client: reqwest::Client,
    local_client: reqwest::Client,
}

impl Default for ProviderRouter {
    fn default() -> Self {
        Self::new()
    }
}

impl ProviderRouter {
    pub fn new() -> Self {
        Self {
            breaker: CircuitBreaker::new(3, Duration::from_secs(30)),
            overrides: Mutex::new(BTreeMap::new()),
            status: Mutex::new(BTreeMap::new()),
            cloud_client: sse::build_http_client(false),
            local_client: sse::build_http_client(true),
        }
    }

    pub fn set_secret(&self, provider_id: &str, value: &str) -> Result<(), String> {
        secrets::set_secret(provider_id, value)?;
        let mut guard = self.overrides.lock().unwrap_or_else(|e| e.into_inner());
        if value.trim().is_empty() {
            guard.remove(provider_id);
        } else {
            guard.insert(provider_id.to_string(), value.trim().to_string());
        }
        Ok(())
    }

    pub fn vault_keys(&self) -> Vec<String> {
        let overrides = self.overrides.lock().unwrap_or_else(|e| e.into_inner());
        PROVIDERS
            .iter()
            .filter(|p| p.needs_key && secrets::get_secret(p.id, &overrides).is_some())
            .map(|p| p.id.to_string())
            .collect()
    }

    pub fn secret_for(&self, provider_id: &str) -> Option<String> {
        let overrides = self.overrides.lock().unwrap_or_else(|e| e.into_inner());
        secrets::get_secret(provider_id, &overrides)
    }

    pub fn snapshot(&self, privacy_mode: &str) -> Vec<Value> {
        let overrides = self.overrides.lock().unwrap_or_else(|e| e.into_inner());
        let cache = self.status.lock().unwrap_or_else(|e| e.into_inner());
        PROVIDERS
            .iter()
            .map(|p| {
                let has_key = !p.needs_key || secrets::get_secret(p.id, &overrides).is_some();
                let blocked = privacy_mode == "local" && !p.local;
                let cached = cache.get(p.id);
                let state = if blocked {
                    "blocked".to_string()
                } else if p.needs_key && !has_key {
                    "no_key".to_string()
                } else if let Some(c) = cached {
                    c.state.clone()
                } else {
                    "unknown".to_string()
                };
                let model = cached
                    .and_then(|c| c.model.clone())
                    .or_else(|| (!p.default_model.is_empty()).then(|| p.default_model.to_string()));
                json!({
                    "id": p.id,
                    "label": p.label,
                    "local": p.local,
                    "needs_key": p.needs_key,
                    "has_key": has_key,
                    "key_help": p.key_help,
                    "state": state,
                    "detail": cached.map(|c| c.detail.as_str()).unwrap_or(""),
                    "latency_ms": cached.and_then(|c| c.latency_ms),
                    "models": cached.map(|c| c.models.clone()).unwrap_or_default(),
                    "model": model,
                    "fast_model": model,
                    "auto": true,
                    "alternates": [],
                    "bench": [],
                    "bench_at": null,
                })
            })
            .collect()
    }

    pub async fn refresh_all(&self, privacy_mode: &str) -> Vec<Value> {
        for spec in PROVIDERS {
            if privacy_mode == "local" && !spec.local {
                continue;
            }
            let key = self.secret_for(spec.id);
            if spec.needs_key && key.is_none() {
                continue;
            }
            let client = if spec.local { &self.local_client } else { &self.cloud_client };
            let start = Instant::now();
            let res = sse::list_models(client, spec, key.as_deref(), privacy_mode).await;
            let elapsed = start.elapsed().as_millis() as u64;
            let mut cache = self.status.lock().unwrap_or_else(|e| e.into_inner());
            match res {
                Ok(models) => {
                    self.breaker.record_success(spec.id);
                    let chosen = if !spec.default_model.is_empty()
                        && models.iter().any(|m| m == spec.default_model)
                    {
                        Some(spec.default_model.to_string())
                    } else {
                        models.first().cloned()
                    };
                    cache.insert(
                        spec.id.to_string(),
                        CachedStatus {
                            state: if chosen.is_some() { "ok".into() } else { "no_model".into() },
                            detail: format!("{} models", models.len()),
                            latency_ms: Some(elapsed),
                            models,
                            model: chosen,
                        },
                    );
                }
                Err(err) => {
                    self.breaker.record_failure(spec.id);
                    cache.insert(
                        spec.id.to_string(),
                        CachedStatus {
                            state: if err.kind == "unreachable" { "unreachable".into() } else { "error".into() },
                            detail: err.message,
                            latency_ms: Some(elapsed),
                            models: Vec::new(),
                            model: None,
                        },
                    );
                }
            }
        }
        self.snapshot(privacy_mode)
    }

    pub fn pick_candidates(&self, settings: &Value) -> Vec<(&'static ProviderSpec, String)> {
        let privacy = settings
            .get("privacy_mode")
            .and_then(|v| v.as_str())
            .unwrap_or("hybrid");
        let manual = settings
            .get("routing")
            .and_then(|r| r.get("mode"))
            .and_then(|v| v.as_str())
            == Some("manual");
        let manual_id = settings
            .get("routing")
            .and_then(|r| r.get("manual_provider"))
            .and_then(|v| v.as_str());
        let mut order: Vec<String> = if manual {
            manual_id.map(|m| vec![m.to_string()]).unwrap_or_default()
        } else {
            settings
                .get("routing")
                .and_then(|r| r.get("order"))
                .and_then(|v| v.as_array())
                .map(|arr| {
                    arr.iter()
                        .filter_map(|v| v.as_str().map(str::to_string))
                        .collect()
                })
                .unwrap_or_else(|| vec!["gemini".into(), "nvidia".into(), "openai".into(), "anthropic".into()])
        };
        if !manual {
            // In auto mode, append remaining configured providers as fallbacks so a single
            // provider rate-limit (HTTP 429) transparently continues on another ready key.
            for spec in PROVIDERS {
                if !order.iter().any(|existing| existing == spec.id) {
                    order.push(spec.id.to_string());
                }
            }
        }

        let cache = self.status.lock().unwrap_or_else(|e| e.into_inner());
        let models_cfg = settings.get("models");
        let mut out = Vec::new();
        for id in order {
            let Some(spec) = provider_by_id(&id) else {
                continue;
            };
            if privacy == "local" && !spec.local {
                continue;
            }
            if self.breaker.is_open(spec.id) {
                continue;
            }
            if spec.needs_key && self.secret_for(spec.id).is_none() {
                continue;
            }
            let model = models_cfg
                .and_then(|m| m.get(spec.id))
                .and_then(|v| v.as_str())
                .filter(|s| !s.is_empty())
                .map(str::to_string)
                .or_else(|| cache.get(spec.id).and_then(|c| c.model.clone()))
                .or_else(|| (!spec.default_model.is_empty()).then(|| spec.default_model.to_string()));
            if let Some(m) = model {
                out.push((spec, m));
            }
        }
        out
    }

    pub async fn stream_with_fallback(
        &self,
        settings: &Value,
        system: &str,
        messages: &[ChatMessage],
        tools: &[ToolSchema],
        delta_tx: mpsc::Sender<String>,
    ) -> Result<(&'static ProviderSpec, String, Completion), ProviderError> {
        let privacy = settings
            .get("privacy_mode")
            .and_then(|v| v.as_str())
            .unwrap_or("hybrid");
        let candidates = self.pick_candidates(settings);
        if candidates.is_empty() {
            return Err(ProviderError::new(
                "No configured LLM provider is available. Add an API key (e.g. GEMINI_API_KEY) or start a local model.",
                false,
                "no_provider",
                None,
            ));
        }
        let mut last_err = None;
        for (spec, model) in candidates {
            let key = self.secret_for(spec.id);
            let client = if spec.local { &self.local_client } else { &self.cloud_client };
            match sse::stream_chat(client, spec, key.as_deref(), privacy, &model, system, messages, tools, delta_tx.clone()).await {
                Ok(comp) => {
                    self.breaker.record_success(spec.id);
                    return Ok((spec, model, comp));
                }
                Err(err) => {
                    self.breaker.record_failure(spec.id);
                    let retryable = err.retryable;
                    last_err = Some(err);
                    if !retryable {
                        break;
                    }
                }
            }
        }
        Err(last_err.unwrap_or_else(|| ProviderError::new("All providers failed.", false, "error", None)))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use axum::response::sse::{Event, Sse};
    use axum::routing::{get, post};
    use axum::{Json, Router};
    use futures_util::stream;
    use std::convert::Infallible;

    #[test]
    fn privacy_local_blocks_non_loopback_and_allows_loopback() {
        assert!(ensure_privacy_allowed("local", "https://generativelanguage.googleapis.com/v1beta").is_err());
        assert!(ensure_privacy_allowed("local", "http://127.0.0.1:11434/v1").is_ok());
        assert!(ensure_privacy_allowed("local", "http://localhost:1234/v1").is_ok());
        assert!(ensure_privacy_allowed("hybrid", "https://api.openai.com/v1").is_ok());
    }

    #[test]
    fn gemini_flattens_unsigned_non_gemini_tool_calls() {
        let msgs = vec![
            ChatMessage::user("search and save"),
            ChatMessage::assistant_tool_calls(
                "",
                vec![ToolCall {
                    id: "call_nv_1".into(),
                    name: "files_write".into(),
                    args: json!({ "path": "a.txt", "content": "hi" }),
                }],
                Vec::new(),
            ),
            ChatMessage::tool_result("call_nv_1", "files_write", r#"{"ok":true}"#, false),
        ];
        let body = sse::build_gemini_contents_for_test(&msgs);
        let serialized = serde_json::to_string(&body).unwrap();
        assert!(!serialized.contains("functionCall"), "unsigned call leaked: {serialized}");
        assert!(!serialized.contains("functionResponse"), "orphan response leaked: {serialized}");
        assert!(serialized.contains("files_write"), "tool context missing: {serialized}");
    }

    #[test]
    fn auto_routing_appends_other_configured_providers_for_fallback() {
        let router = ProviderRouter::new();
        router
            .overrides
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .insert("gemini".into(), "fake-gem".into());
        router
            .overrides
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .insert("nvidia".into(), "fake-nv".into());
        let settings = json!({
            "privacy_mode": "hybrid",
            "routing": { "mode": "auto", "order": ["gemini"], "manual_provider": null }
        });
        let cands: Vec<&str> = router.pick_candidates(&settings).into_iter().map(|(s, _)| s.id).collect();
        assert_eq!(cands[0], "gemini");
        assert_eq!(cands[1], "nvidia", "expected nvidia second after gemini in {cands:?}");

        let manual = json!({
            "privacy_mode": "hybrid",
            "routing": { "mode": "manual", "order": ["gemini"], "manual_provider": "gemini" }
        });
        let mcands: Vec<&str> = router.pick_candidates(&manual).into_iter().map(|(s, _)| s.id).collect();
        assert_eq!(mcands, vec!["gemini"]);
    }

    #[test]
    fn circuit_breaker_opens_after_threshold_and_resets() {
        let cb = CircuitBreaker::new(2, Duration::from_secs(60));
        assert!(!cb.is_open("gemini"));
        cb.record_failure("gemini");
        assert!(!cb.is_open("gemini"));
        cb.record_failure("gemini");
        assert!(cb.is_open("gemini"));
        cb.record_success("gemini");
        assert!(!cb.is_open("gemini"));
    }

    #[tokio::test]
    async fn sse_gemini_and_openai_clients_stream_against_local_mock() {
        let app = Router::new()
            .route(
                "/v1beta/models",
                get(|| async {
                    Json(json!({
                        "models": [
                            { "name": "models/gemini-flash-lite-latest", "supportedGenerationMethods": ["generateContent"] },
                            { "name": "models/text-embedding-004", "supportedGenerationMethods": ["embedContent"] }
                        ]
                    }))
                }),
            )
            .route(
                "/v1beta/models/gemini-flash-lite-latest:streamGenerateContent",
                post(|| async {
                    let events = vec![
                        Ok::<_, Infallible>(Event::default().data(
                            json!({"candidates":[{"content":{"parts":[{"text":"Hello "}]}}]}).to_string(),
                        )),
                        Ok::<_, Infallible>(Event::default().data(
                            json!({
                                "candidates":[{"content":{"parts":[{"text":"from Rust!"}]}}],
                                "usageMetadata":{"promptTokenCount":11,"candidatesTokenCount":4}
                            }).to_string(),
                        )),
                    ];
                    Sse::new(stream::iter(events))
                }),
            );
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        let server = tokio::spawn(async move { axum::serve(listener, app).await.unwrap() });

        let base: &'static str = Box::leak(format!("http://{addr}/v1beta").into_boxed_str());
        let spec = ProviderSpec {
            id: "gemini",
            label: "Mock Gemini",
            kind: ProviderKind::GeminiNative,
            base_url: base,
            local: true,
            needs_key: false,
            default_model: "gemini-flash-lite-latest",
            key_help: "",
        };
        let client = sse::build_http_client(true);
        let models = sse::list_models(&client, &spec, None, "local").await.unwrap();
        assert_eq!(models, vec!["gemini-flash-lite-latest".to_string()]);

        let (tx, mut rx) = mpsc::channel(16);
        let tools = vec![ToolSchema {
            name: "apps_open".into(),
            description: "Open an app".into(),
            parameters: json!({"type":"object","properties":{"name":{"type":"string"}},"required":["name"]}),
        }];
        let comp = sse::stream_chat(
            &client,
            &spec,
            None,
            "local",
            "gemini-flash-lite-latest",
            "You are Dracula.",
            &[ChatMessage::user("Hi")],
            &tools,
            tx,
        )
        .await
        .unwrap();
        assert_eq!(comp.text, "Hello from Rust!");
        assert_eq!(comp.input_tokens, 11);
        assert_eq!(comp.output_tokens, 4);
        assert_eq!(rx.recv().await.as_deref(), Some("Hello "));
        assert_eq!(rx.recv().await.as_deref(), Some("from Rust!"));

        server.abort();
    }

    #[tokio::test]
    async fn sse_gemini_parses_function_call_and_preserves_thought_signature() {
        let app = Router::new().route(
            "/v1beta/models/gemini-flash-lite-latest:streamGenerateContent",
            post(|| async {
                let events = vec![Ok::<_, Infallible>(
                    Event::default().data(
                        json!({
                            "candidates":[{
                                "content":{
                                    "parts":[{
                                        "functionCall":{"name":"apps_open","args":{"name":"chrome"}},
                                        "thoughtSignature":"sig-123"
                                    }]
                                }
                            }]
                        })
                        .to_string(),
                    ),
                )];
                Sse::new(stream::iter(events))
            }),
        );
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        let server = tokio::spawn(async move { axum::serve(listener, app).await.unwrap() });
        let base: &'static str = Box::leak(format!("http://{addr}/v1beta").into_boxed_str());
        let spec = ProviderSpec {
            id: "gemini",
            label: "Mock Gemini",
            kind: ProviderKind::GeminiNative,
            base_url: base,
            local: true,
            needs_key: false,
            default_model: "gemini-flash-lite-latest",
            key_help: "",
        };
        let client = sse::build_http_client(true);
        let (tx, _rx) = mpsc::channel(8);
        let tools = vec![ToolSchema {
            name: "apps_open".into(),
            description: "Open an application".into(),
            parameters: json!({"type":"object","properties":{"name":{"type":"string"}},"required":["name"]}),
        }];
        let comp = sse::stream_chat(
            &client,
            &spec,
            None,
            "local",
            "gemini-flash-lite-latest",
            "Sys",
            &[ChatMessage::user("open chrome")],
            &tools,
            tx,
        )
        .await
        .unwrap();
        assert_eq!(comp.tool_calls.len(), 1);
        assert_eq!(comp.tool_calls[0].name, "apps_open");
        assert_eq!(comp.tool_calls[0].args["name"], "chrome");
        assert_eq!(comp.raw_gemini_parts[0]["thoughtSignature"], "sig-123");
        server.abort();
    }
}
