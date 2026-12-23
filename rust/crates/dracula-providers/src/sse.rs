//! Real `reqwest` SSE streaming clients for Gemini native, OpenAI-compatible, and Anthropic APIs.

use std::time::Duration;

use futures_util::StreamExt;
use reqwest::{Client, Response};
use serde_json::{json, Value};
use tokio::sync::mpsc;

use crate::{
    ensure_privacy_allowed, ChatMessage, Completion, ProviderError, ProviderKind, ProviderSpec,
    Role, ToolCall,
};

const NON_CHAT_HINTS: &[&str] = &[
    "embed",
    "rerank",
    "imagen",
    "image",
    "nano-banana",
    "veo",
    "aqa",
    "tts",
    "audio",
    "whisper",
    "dall-e",
    "robotics",
    "deep-research",
    "lyria",
    "computer-use",
    "antigravity",
    "moderation",
    "realtime",
];

fn is_chat_model(name: &str) -> bool {
    let low = name.to_lowercase();
    !name.is_empty() && !NON_CHAT_HINTS.iter().any(|h| low.contains(h))
}

fn parse_retry_after(resp: &Response) -> Option<f64> {
    resp.headers()
        .get("retry-after")
        .and_then(|v| v.to_str().ok())
        .and_then(|s| s.trim().parse::<f64>().ok())
        .map(|v| v.max(0.0))
}

fn translate_http(label: &str, status: u16, body: &str, retry_after: Option<f64>) -> ProviderError {
    match status {
        401 | 403 => ProviderError::new(format!("{label} rejected the API key."), true, "auth", None),
        404 => ProviderError::new(format!("{label}: model or endpoint not found."), true, "bad_request", None),
        429 => ProviderError::new(format!("{label} rate limit reached."), true, "rate_limit", retry_after),
        s if s >= 500 => ProviderError::new(format!("{label} server error ({s})."), true, "server", retry_after),
        s => {
            let snippet: String = body.chars().take(240).collect();
            ProviderError::new(format!("{label} rejected the request ({s}): {snippet}"), false, "bad_request", None)
        }
    }
}

pub fn build_http_client(local: bool) -> Client {
    Client::builder()
        .connect_timeout(Duration::from_secs(if local { 3 } else { 8 }))
        .timeout(Duration::from_secs(120))
        .build()
        .expect("reqwest rustls client builds cleanly")
}

pub async fn list_models(
    client: &Client,
    spec: &ProviderSpec,
    api_key: Option<&str>,
    privacy_mode: &str,
) -> Result<Vec<String>, ProviderError> {
    let base = spec.base_url.trim_end_matches('/');
    ensure_privacy_allowed(privacy_mode, base)?;
    let url = format!("{base}/models");
    let mut req = client.get(&url).timeout(Duration::from_secs(if spec.local { 4 } else { 10 }));
    if let Some(key) = api_key.filter(|k| !k.is_empty()) {
        req = match spec.kind {
            ProviderKind::GeminiNative => req.header("x-goog-api-key", key),
            ProviderKind::Anthropic => req
                .header("x-api-key", key)
                .header("anthropic-version", "2023-06-01"),
            ProviderKind::OpenAiCompat => req.bearer_auth(key),
        };
    }
    let resp = req.send().await.map_err(|e| {
        if e.is_timeout() {
            ProviderError::new(format!("{} timed out.", spec.label), true, "timeout", None)
        } else {
            ProviderError::new(format!("{} is not reachable.", spec.label), true, "unreachable", None)
        }
    })?;
    let status = resp.status().as_u16();
    let retry_after = parse_retry_after(&resp);
    let body = resp.text().await.unwrap_or_default();
    if status >= 400 {
        return Err(translate_http(spec.label, status, &body, retry_after));
    }
    let data: Value = serde_json::from_str(&body)
        .map_err(|_| ProviderError::new(format!("{} returned invalid model metadata.", spec.label), true, "error", None))?;
    let mut ids = Vec::new();
    match spec.kind {
        ProviderKind::GeminiNative => {
            if let Some(arr) = data.get("models").and_then(|v| v.as_array()) {
                for entry in arr {
                    let supports_gen = entry
                        .get("supportedGenerationMethods")
                        .and_then(|v| v.as_array())
                        .is_some_and(|ms| ms.iter().any(|m| m.as_str() == Some("generateContent")));
                    if !supports_gen {
                        continue;
                    }
                    if let Some(name) = entry
                        .get("name")
                        .and_then(|v| v.as_str())
                        .map(|s| s.strip_prefix("models/").unwrap_or(s))
                    {
                        if is_chat_model(name) {
                            ids.push(name.to_string());
                        }
                    }
                }
            }
        }
        ProviderKind::OpenAiCompat | ProviderKind::Anthropic => {
            if let Some(arr) = data.get("data").and_then(|v| v.as_array()) {
                for entry in arr {
                    if let Some(id) = entry.get("id").and_then(|v| v.as_str()) {
                        if is_chat_model(id) {
                            ids.push(id.to_string());
                        }
                    }
                }
            }
        }
    }
    ids.sort();
    ids.dedup();
    Ok(ids)
}

fn gemini_contents(messages: &[ChatMessage]) -> Vec<Value> {
    messages
        .iter()
        .filter_map(|m| match m.role {
            Role::User => Some(json!({ "role": "user", "parts": [{ "text": m.content }] })),
            Role::Assistant => Some(json!({ "role": "model", "parts": [{ "text": m.content }] })),
            Role::Tool => None,
        })
        .collect()
}

fn openai_messages(system: &str, messages: &[ChatMessage]) -> Vec<Value> {
    let mut wire = Vec::with_capacity(messages.len() + 1);
    if !system.is_empty() {
        wire.push(json!({ "role": "system", "content": system }));
    }
    for m in messages {
        let role = match m.role {
            Role::User => "user",
            Role::Assistant => "assistant",
            Role::Tool => "tool",
        };
        wire.push(json!({ "role": role, "content": m.content }));
    }
    wire
}

fn anthropic_system_blocks(system: &str) -> Vec<Value> {
    const MARK: &str = "\n\nContext: ";
    if let Some((head, tail)) = system.split_once(MARK) {
        vec![
            json!({ "type": "text", "text": head, "cache_control": { "type": "ephemeral" } }),
            json!({ "type": "text", "text": format!("Context: {tail}") }),
        ]
    } else {
        vec![json!({ "type": "text", "text": system, "cache_control": { "type": "ephemeral" } })]
    }
}

fn anthropic_messages(messages: &[ChatMessage]) -> Vec<Value> {
    messages
        .iter()
        .filter_map(|m| match m.role {
            Role::User => Some(json!({ "role": "user", "content": m.content })),
            Role::Assistant => Some(json!({ "role": "assistant", "content": m.content })),
            Role::Tool => None,
        })
        .collect()
}

/// Stream a chat completion via SSE, sending text deltas to `delta_tx` as they arrive.
pub async fn stream_chat(
    client: &Client,
    spec: &ProviderSpec,
    api_key: Option<&str>,
    privacy_mode: &str,
    model: &str,
    system: &str,
    messages: &[ChatMessage],
    delta_tx: mpsc::Sender<String>,
) -> Result<Completion, ProviderError> {
    let base = spec.base_url.trim_end_matches('/');
    ensure_privacy_allowed(privacy_mode, base)?;

    match spec.kind {
        ProviderKind::GeminiNative => {
            stream_gemini(client, spec, base, api_key, model, system, messages, delta_tx).await
        }
        ProviderKind::OpenAiCompat => {
            stream_openai(client, spec, base, api_key, model, system, messages, delta_tx).await
        }
        ProviderKind::Anthropic => {
            stream_anthropic(client, spec, base, api_key, model, system, messages, delta_tx).await
        }
    }
}

async fn consume_sse_lines(
    resp: Response,
    mut on_data: impl FnMut(&str) -> bool,
) -> Result<(), ProviderError> {
    let mut stream = resp.bytes_stream();
    let mut buf = String::new();
    while let Some(chunk) = stream.next().await {
        let bytes = chunk.map_err(|e| ProviderError::new(format!("stream read failed: {e}"), true, "stream", None))?;
        buf.push_str(&String::from_utf8_lossy(&bytes));
        while let Some(pos) = buf.find('\n') {
            let line = buf[..pos].trim().to_string();
            buf.drain(..=pos);
            if let Some(payload) = line.strip_prefix("data:") {
                let trimmed = payload.trim();
                if trimmed == "[DONE]" {
                    return Ok(());
                }
                if !trimmed.is_empty() && !on_data(trimmed) {
                    return Ok(());
                }
            }
        }
    }
    if let Some(payload) = buf.trim().strip_prefix("data:") {
        let trimmed = payload.trim();
        if !trimmed.is_empty() && trimmed != "[DONE]" {
            let _ = on_data(trimmed);
        }
    }
    Ok(())
}

#[allow(clippy::too_many_arguments)]
async fn stream_gemini(
    client: &Client,
    spec: &ProviderSpec,
    base: &str,
    api_key: Option<&str>,
    model: &str,
    system: &str,
    messages: &[ChatMessage],
    delta_tx: mpsc::Sender<String>,
) -> Result<Completion, ProviderError> {
    let url = format!("{base}/models/{model}:streamGenerateContent?alt=sse");
    let mut body = json!({ "contents": gemini_contents(messages) });
    if !system.is_empty() {
        body["systemInstruction"] = json!({ "parts": [{ "text": system }] });
    }
    let mut req = client.post(&url).json(&body);
    if let Some(key) = api_key.filter(|k| !k.is_empty()) {
        req = req.header("x-goog-api-key", key);
    }
    let resp = req.send().await.map_err(|e| {
        if e.is_timeout() {
            ProviderError::new("Gemini timed out.", true, "timeout", None)
        } else {
            ProviderError::new("Gemini is not reachable.", true, "unreachable", None)
        }
    })?;
    let status = resp.status().as_u16();
    if status >= 400 {
        let ra = parse_retry_after(&resp);
        let text = resp.text().await.unwrap_or_default();
        return Err(translate_http(spec.label, status, &text, ra));
    }

    let mut full_text = String::new();
    let mut tool_calls = Vec::new();
    let mut input_tokens = 0u64;
    let mut output_tokens = 0u64;

    consume_sse_lines(resp, |raw| {
        let Ok(chunk) = serde_json::from_str::<Value>(raw) else {
            return true;
        };
        if let Some(u) = chunk.get("usageMetadata") {
            input_tokens = u.get("promptTokenCount").and_then(|v| v.as_u64()).unwrap_or(input_tokens);
            output_tokens = u.get("candidatesTokenCount").and_then(|v| v.as_u64()).unwrap_or(output_tokens);
        }
        if let Some(parts) = chunk
            .get("candidates")
            .and_then(|c| c.get(0))
            .and_then(|c| c.get("content"))
            .and_then(|c| c.get("parts"))
            .and_then(|p| p.as_array())
        {
            for part in parts {
                if let Some(t) = part.get("text").and_then(|v| v.as_str()) {
                    if !t.is_empty() {
                        full_text.push_str(t);
                        let _ = delta_tx.try_send(t.to_string());
                    }
                }
                if let Some(fc) = part.get("functionCall") {
                    if let Some(name) = fc.get("name").and_then(|v| v.as_str()) {
                        tool_calls.push(ToolCall {
                            name: name.to_string(),
                            args: fc.get("args").cloned().unwrap_or_else(|| json!({})),
                        });
                    }
                }
            }
        }
        true
    })
    .await?;

    Ok(Completion {
        text: full_text,
        tool_calls,
        input_tokens,
        output_tokens,
    })
}

#[allow(clippy::too_many_arguments)]
async fn stream_openai(
    client: &Client,
    spec: &ProviderSpec,
    base: &str,
    api_key: Option<&str>,
    model: &str,
    system: &str,
    messages: &[ChatMessage],
    delta_tx: mpsc::Sender<String>,
) -> Result<Completion, ProviderError> {
    let url = format!("{base}/chat/completions");
    let body = json!({
        "model": model,
        "stream": true,
        "messages": openai_messages(system, messages),
    });
    let mut req = client.post(&url).json(&body);
    if let Some(key) = api_key.filter(|k| !k.is_empty()) {
        req = req.bearer_auth(key);
    }
    let resp = req.send().await.map_err(|e| {
        if e.is_timeout() {
            ProviderError::new(format!("{} timed out.", spec.label), true, "timeout", None)
        } else {
            ProviderError::new(format!("{} is not reachable.", spec.label), true, "unreachable", None)
        }
    })?;
    let status = resp.status().as_u16();
    if status >= 400 {
        let ra = parse_retry_after(&resp);
        let text = resp.text().await.unwrap_or_default();
        return Err(translate_http(spec.label, status, &text, ra));
    }

    let mut full_text = String::new();
    let mut input_tokens = 0u64;
    let mut output_tokens = 0u64;

    consume_sse_lines(resp, |raw| {
        let Ok(chunk) = serde_json::from_str::<Value>(raw) else {
            return true;
        };
        if let Some(u) = chunk.get("usage") {
            input_tokens = u.get("prompt_tokens").and_then(|v| v.as_u64()).unwrap_or(input_tokens);
            output_tokens = u.get("completion_tokens").and_then(|v| v.as_u64()).unwrap_or(output_tokens);
        }
        if let Some(t) = chunk
            .get("choices")
            .and_then(|c| c.get(0))
            .and_then(|c| c.get("delta"))
            .and_then(|d| d.get("content"))
            .and_then(|v| v.as_str())
        {
            if !t.is_empty() {
                full_text.push_str(t);
                let _ = delta_tx.try_send(t.to_string());
            }
        }
        true
    })
    .await?;

    Ok(Completion {
        text: full_text,
        tool_calls: Vec::new(),
        input_tokens,
        output_tokens,
    })
}

#[allow(clippy::too_many_arguments)]
async fn stream_anthropic(
    client: &Client,
    spec: &ProviderSpec,
    base: &str,
    api_key: Option<&str>,
    model: &str,
    system: &str,
    messages: &[ChatMessage],
    delta_tx: mpsc::Sender<String>,
) -> Result<Completion, ProviderError> {
    let url = format!("{base}/messages");
    let mut body = json!({
        "model": model,
        "max_tokens": 4096,
        "stream": true,
        "messages": anthropic_messages(messages),
    });
    if !system.is_empty() {
        body["system"] = Value::Array(anthropic_system_blocks(system));
    }
    let mut req = client
        .post(&url)
        .header("anthropic-version", "2023-06-01")
        .json(&body);
    if let Some(key) = api_key.filter(|k| !k.is_empty()) {
        req = req.header("x-api-key", key);
    }
    let resp = req.send().await.map_err(|e| {
        if e.is_timeout() {
            ProviderError::new("Anthropic timed out.", true, "timeout", None)
        } else {
            ProviderError::new("Anthropic is not reachable.", true, "unreachable", None)
        }
    })?;
    let status = resp.status().as_u16();
    if status >= 400 {
        let ra = parse_retry_after(&resp);
        let text = resp.text().await.unwrap_or_default();
        return Err(translate_http(spec.label, status, &text, ra));
    }

    let mut full_text = String::new();
    let mut input_tokens = 0u64;
    let mut output_tokens = 0u64;

    consume_sse_lines(resp, |raw| {
        let Ok(chunk) = serde_json::from_str::<Value>(raw) else {
            return true;
        };
        let kind = chunk.get("type").and_then(|v| v.as_str()).unwrap_or("");
        if kind == "content_block_delta" {
            if let Some(t) = chunk
                .get("delta")
                .and_then(|d| d.get("text"))
                .and_then(|v| v.as_str())
            {
                if !t.is_empty() {
                    full_text.push_str(t);
                    let _ = delta_tx.try_send(t.to_string());
                }
            }
        } else if kind == "message_start" {
            if let Some(u) = chunk.get("message").and_then(|m| m.get("usage")) {
                input_tokens = u.get("input_tokens").and_then(|v| v.as_u64()).unwrap_or(input_tokens);
            }
        } else if kind == "message_delta" {
            if let Some(u) = chunk.get("usage") {
                output_tokens = u.get("output_tokens").and_then(|v| v.as_u64()).unwrap_or(output_tokens);
            }
        }
        true
    })
    .await?;

    Ok(Completion {
        text: full_text,
        tool_calls: Vec::new(),
        input_tokens,
        output_tokens,
    })
}
