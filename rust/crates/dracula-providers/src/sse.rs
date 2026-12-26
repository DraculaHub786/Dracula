//! Real `reqwest` SSE streaming clients with full tool-calling support for
//! Gemini native, OpenAI-compatible, and Anthropic APIs.

use std::collections::BTreeMap;
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::Duration;

use futures_util::StreamExt;
use reqwest::{Client, Response};
use serde_json::{json, Map, Value};
use tokio::sync::mpsc;

use crate::{
    ensure_privacy_allowed, ChatMessage, Completion, ProviderError, ProviderKind, ProviderSpec,
    Role, ToolCall, ToolSchema,
};

static NEXT_CALL_SEQ: AtomicU64 = AtomicU64::new(1);

fn next_call_id(prefix: &str) -> String {
    format!("{prefix}_{}", NEXT_CALL_SEQ.fetch_add(1, Ordering::Relaxed))
}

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

/// Normalise JSON Schema into Gemini `v1beta` Schema without dropping property names like `title`.
fn clean_gemini_schema(schema: &Value) -> Value {
    match schema {
        Value::Array(arr) => Value::Array(arr.iter().map(clean_gemini_schema).collect()),
        Value::Object(map) => {
            if let Some(Value::Array(any_of)) = map.get("anyOf") {
                let non_null: Vec<&Value> = any_of
                    .iter()
                    .filter(|b| {
                        !(b.as_object()
                            .is_some_and(|o| o.get("type").and_then(|t| t.as_str()) == Some("null") && o.len() <= 2))
                    })
                    .collect();
                if non_null.len() == 1 {
                    if let Some(branch) = non_null[0].as_object() {
                        let mut merged = branch.clone();
                        for (k, v) in map {
                            if k != "anyOf" && !merged.contains_key(k) {
                                merged.insert(k.clone(), v.clone());
                            }
                        }
                        merged.insert("nullable".into(), Value::Bool(true));
                        return clean_gemini_schema(&Value::Object(merged));
                    }
                }
            }
            let mut out = Map::new();
            for (k, v) in map {
                if matches!(k.as_str(), "$schema" | "additionalProperties" | "title" | "default") {
                    continue;
                }
                if k == "properties" {
                    if let Some(props) = v.as_object() {
                        let mut cleaned_props = Map::new();
                        for (pk, pv) in props {
                            cleaned_props.insert(pk.clone(), clean_gemini_schema(pv));
                        }
                        out.insert(k.clone(), Value::Object(cleaned_props));
                        continue;
                    }
                }
                out.insert(k.clone(), clean_gemini_schema(v));
            }
            if !out.contains_key("type") && out.contains_key("properties") {
                out.insert("type".into(), Value::String("object".into()));
            }
            Value::Object(out)
        }
        other => other.clone(),
    }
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

#[cfg(test)]
pub(crate) fn build_gemini_contents_for_test(messages: &[ChatMessage]) -> Vec<Value> {
    gemini_contents(messages)
}

fn gemini_contents(messages: &[ChatMessage]) -> Vec<Value> {
    let mut contents: Vec<Value> = Vec::new();
    // Gemini v1beta rejects historical `functionCall` parts lacking `thoughtSignature` (HTTP 400).
    // When a tool call originated on a non-Gemini provider (e.g. fallback to NVIDIA/OpenAI),
    // flatten that call and its matching tool result into plain text context instead.
    let mut unsigned_call_ids: std::collections::HashSet<String> = std::collections::HashSet::new();
    for m in messages {
        match m.role {
            Role::User => {
                contents.push(json!({ "role": "user", "parts": [{ "text": m.content }] }));
            }
            Role::Assistant => {
                if let Some(raw_parts) = &m.raw_gemini_parts {
                    if !raw_parts.is_empty() {
                        contents.push(json!({ "role": "model", "parts": raw_parts }));
                        continue;
                    }
                }
                let mut text_parts: Vec<String> = Vec::new();
                if !m.content.is_empty() {
                    text_parts.push(m.content.clone());
                }
                for tc in &m.tool_calls {
                    unsigned_call_ids.insert(tc.id.clone());
                    text_parts.push(format!("[Previous tool call {}({})]", tc.name, tc.args));
                }
                if !text_parts.is_empty() {
                    contents.push(json!({ "role": "model", "parts": [{ "text": text_parts.join("\n") }] }));
                }
            }
            Role::Tool => {
                if m.tool_call_id
                    .as_ref()
                    .is_some_and(|id| unsigned_call_ids.contains(id))
                {
                    let name = m.tool_name.as_deref().unwrap_or("tool");
                    let snippet: String = m.content.chars().take(1500).collect();
                    let label = if m.is_error { "error" } else { "result" };
                    contents.push(json!({
                        "role": "user",
                        "parts": [{ "text": format!("[Tool {label} from {name}: {snippet}]") }]
                    }));
                    continue;
                }
                let parsed: Value = serde_json::from_str(&m.content)
                    .unwrap_or_else(|_| json!({ "result": m.content }));
                let response_obj = if m.is_error {
                    json!({ "error": parsed.get("error").cloned().unwrap_or(parsed) })
                } else if parsed.is_object() {
                    parsed
                } else {
                    json!({ "result": parsed })
                };
                let part = json!({
                    "functionResponse": {
                        "name": m.tool_name.as_deref().unwrap_or("tool"),
                        "response": response_obj,
                    }
                });
                let merge = contents.last().is_some_and(|last| {
                    last.get("role").and_then(|v| v.as_str()) == Some("user")
                        && last
                            .get("parts")
                            .and_then(|p| p.as_array())
                            .is_some_and(|ps| !ps.is_empty() && ps.iter().all(|p| p.get("functionResponse").is_some()))
                });
                if merge {
                    if let Some(ps) = contents.last_mut().and_then(|l| l.get_mut("parts")).and_then(|p| p.as_array_mut()) {
                        ps.push(part);
                    }
                } else {
                    contents.push(json!({ "role": "user", "parts": [part] }));
                }
            }
        }
    }
    contents
}

fn openai_messages(system: &str, messages: &[ChatMessage]) -> Vec<Value> {
    let mut wire = Vec::with_capacity(messages.len() + 1);
    if !system.is_empty() {
        wire.push(json!({ "role": "system", "content": system }));
    }
    for m in messages {
        match m.role {
            Role::User => wire.push(json!({ "role": "user", "content": m.content })),
            Role::Assistant => {
                let mut obj = json!({
                    "role": "assistant",
                    "content": if m.content.is_empty() && !m.tool_calls.is_empty() { Value::Null } else { Value::String(m.content.clone()) },
                });
                if !m.tool_calls.is_empty() {
                    let tcs: Vec<Value> = m
                        .tool_calls
                        .iter()
                        .map(|c| {
                            json!({
                                "id": c.id,
                                "type": "function",
                                "function": { "name": c.name, "arguments": c.args.to_string() }
                            })
                        })
                        .collect();
                    obj["tool_calls"] = Value::Array(tcs);
                }
                wire.push(obj);
            }
            Role::Tool => {
                wire.push(json!({
                    "role": "tool",
                    "tool_call_id": m.tool_call_id.as_deref().unwrap_or("call_0"),
                    "content": m.content,
                }));
            }
        }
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
    let mut wire: Vec<Value> = Vec::new();
    for m in messages {
        match m.role {
            Role::User => wire.push(json!({ "role": "user", "content": m.content })),
            Role::Assistant => {
                let mut blocks: Vec<Value> = Vec::new();
                if !m.content.is_empty() {
                    blocks.push(json!({ "type": "text", "text": m.content }));
                }
                for c in &m.tool_calls {
                    blocks.push(json!({ "type": "tool_use", "id": c.id, "name": c.name, "input": c.args }));
                }
                if !blocks.is_empty() {
                    wire.push(json!({ "role": "assistant", "content": blocks }));
                }
            }
            Role::Tool => {
                let block = json!({
                    "type": "tool_result",
                    "tool_use_id": m.tool_call_id.as_deref().unwrap_or("call_0"),
                    "content": m.content,
                    "is_error": m.is_error,
                });
                let merge = wire.last().is_some_and(|last| {
                    last.get("role").and_then(|v| v.as_str()) == Some("user")
                        && last
                            .get("content")
                            .and_then(|c| c.as_array())
                            .is_some_and(|cs| !cs.is_empty() && cs.iter().all(|b| b.get("type").and_then(|t| t.as_str()) == Some("tool_result")))
                });
                if merge {
                    if let Some(cs) = wire.last_mut().and_then(|l| l.get_mut("content")).and_then(|c| c.as_array_mut()) {
                        cs.push(block);
                    }
                } else {
                    wire.push(json!({ "role": "user", "content": [block] }));
                }
            }
        }
    }
    wire
}

/// Stream a chat completion via SSE with tool declarations and parsed tool calls.
#[allow(clippy::too_many_arguments)]
pub async fn stream_chat(
    client: &Client,
    spec: &ProviderSpec,
    api_key: Option<&str>,
    privacy_mode: &str,
    model: &str,
    system: &str,
    messages: &[ChatMessage],
    tools: &[ToolSchema],
    delta_tx: mpsc::Sender<String>,
) -> Result<Completion, ProviderError> {
    let base = spec.base_url.trim_end_matches('/');
    ensure_privacy_allowed(privacy_mode, base)?;

    match spec.kind {
        ProviderKind::GeminiNative => {
            stream_gemini(client, spec, base, api_key, model, system, messages, tools, delta_tx).await
        }
        ProviderKind::OpenAiCompat => {
            stream_openai(client, spec, base, api_key, model, system, messages, tools, delta_tx).await
        }
        ProviderKind::Anthropic => {
            stream_anthropic(client, spec, base, api_key, model, system, messages, tools, delta_tx).await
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
    tools: &[ToolSchema],
    delta_tx: mpsc::Sender<String>,
) -> Result<Completion, ProviderError> {
    let url = format!("{base}/models/{model}:streamGenerateContent?alt=sse");
    let mut body = json!({ "contents": gemini_contents(messages) });
    if !system.is_empty() {
        body["systemInstruction"] = json!({ "parts": [{ "text": system }] });
    }
    if !tools.is_empty() {
        let decls: Vec<Value> = tools
            .iter()
            .map(|t| {
                json!({
                    "name": t.name,
                    "description": t.description,
                    "parameters": clean_gemini_schema(&t.parameters),
                })
            })
            .collect();
        body["tools"] = json!([{ "functionDeclarations": decls }]);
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
    let mut raw_gemini_parts = Vec::new();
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
                raw_gemini_parts.push(part.clone());
                if let Some(t) = part.get("text").and_then(|v| v.as_str()) {
                    if !t.is_empty() {
                        full_text.push_str(t);
                        let _ = delta_tx.try_send(t.to_string());
                    }
                }
                if let Some(fc) = part.get("functionCall") {
                    if let Some(name) = fc.get("name").and_then(|v| v.as_str()) {
                        let args = match fc.get("args") {
                            Some(Value::Object(_)) => fc["args"].clone(),
                            Some(Value::String(s)) => serde_json::from_str(s).unwrap_or_else(|_| json!({})),
                            _ => json!({}),
                        };
                        tool_calls.push(ToolCall {
                            id: next_call_id("gemini"),
                            name: name.to_string(),
                            args,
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
        raw_gemini_parts,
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
    tools: &[ToolSchema],
    delta_tx: mpsc::Sender<String>,
) -> Result<Completion, ProviderError> {
    let url = format!("{base}/chat/completions");
    let mut body = json!({
        "model": model,
        "stream": true,
        "messages": openai_messages(system, messages),
    });
    if !tools.is_empty() {
        let defs: Vec<Value> = tools
            .iter()
            .map(|t| {
                json!({
                    "type": "function",
                    "function": {
                        "name": t.name,
                        "description": t.description,
                        "parameters": t.parameters,
                    }
                })
            })
            .collect();
        body["tools"] = Value::Array(defs);
    }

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
    let mut pending_calls: BTreeMap<usize, (String, String, String)> = BTreeMap::new();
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
        if let Some(delta) = chunk
            .get("choices")
            .and_then(|c| c.get(0))
            .and_then(|c| c.get("delta"))
        {
            if let Some(t) = delta.get("content").and_then(|v| v.as_str()) {
                if !t.is_empty() {
                    full_text.push_str(t);
                    let _ = delta_tx.try_send(t.to_string());
                }
            }
            if let Some(tcs) = delta.get("tool_calls").and_then(|v| v.as_array()) {
                for tc in tcs {
                    let idx = tc.get("index").and_then(|v| v.as_u64()).unwrap_or(0) as usize;
                    let entry = pending_calls
                        .entry(idx)
                        .or_insert_with(|| (String::new(), String::new(), String::new()));
                    if let Some(id) = tc.get("id").and_then(|v| v.as_str()) {
                        entry.0 = id.to_string();
                    }
                    if let Some(f) = tc.get("function") {
                        if let Some(name) = f.get("name").and_then(|v| v.as_str()) {
                            entry.1.push_str(name);
                        }
                        if let Some(args) = f.get("arguments").and_then(|v| v.as_str()) {
                            entry.2.push_str(args);
                        }
                    }
                }
            }
        }
        true
    })
    .await?;

    let tool_calls = pending_calls
        .into_values()
        .filter(|(_, name, _)| !name.is_empty())
        .map(|(id, name, args_str)| {
            let parsed = serde_json::from_str::<Value>(&args_str).unwrap_or_else(|_| json!({}));
            ToolCall {
                id: if id.is_empty() { next_call_id("oai") } else { id },
                name,
                args: if parsed.is_object() { parsed } else { json!({}) },
            }
        })
        .collect();

    Ok(Completion {
        text: full_text,
        tool_calls,
        raw_gemini_parts: Vec::new(),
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
    tools: &[ToolSchema],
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
    if !tools.is_empty() {
        let defs: Vec<Value> = tools
            .iter()
            .map(|t| {
                json!({
                    "name": t.name,
                    "description": t.description,
                    "input_schema": t.parameters,
                })
            })
            .collect();
        body["tools"] = Value::Array(defs);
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
    let mut blocks: BTreeMap<usize, (String, String, String)> = BTreeMap::new();
    let mut input_tokens = 0u64;
    let mut output_tokens = 0u64;

    consume_sse_lines(resp, |raw| {
        let Ok(chunk) = serde_json::from_str::<Value>(raw) else {
            return true;
        };
        let kind = chunk.get("type").and_then(|v| v.as_str()).unwrap_or("");
        match kind {
            "content_block_start" => {
                if let Some(cb) = chunk.get("content_block") {
                    if cb.get("type").and_then(|v| v.as_str()) == Some("tool_use") {
                        let idx = chunk.get("index").and_then(|v| v.as_u64()).unwrap_or(0) as usize;
                        let id = cb.get("id").and_then(|v| v.as_str()).unwrap_or("").to_string();
                        let name = cb.get("name").and_then(|v| v.as_str()).unwrap_or("").to_string();
                        blocks.insert(idx, (id, name, String::new()));
                    }
                }
            }
            "content_block_delta" => {
                let idx = chunk.get("index").and_then(|v| v.as_u64()).unwrap_or(0) as usize;
                if let Some(delta) = chunk.get("delta") {
                    if let Some(t) = delta.get("text").and_then(|v| v.as_str()) {
                        if !t.is_empty() {
                            full_text.push_str(t);
                            let _ = delta_tx.try_send(t.to_string());
                        }
                    } else if let Some(pj) = delta.get("partial_json").and_then(|v| v.as_str()) {
                        if let Some(entry) = blocks.get_mut(&idx) {
                            entry.2.push_str(pj);
                        }
                    }
                }
            }
            "message_start" => {
                if let Some(u) = chunk.get("message").and_then(|m| m.get("usage")) {
                    input_tokens = u.get("input_tokens").and_then(|v| v.as_u64()).unwrap_or(input_tokens);
                }
            }
            "message_delta" => {
                if let Some(u) = chunk.get("usage") {
                    output_tokens = u.get("output_tokens").and_then(|v| v.as_u64()).unwrap_or(output_tokens);
                }
            }
            _ => {}
        }
        true
    })
    .await?;

    let tool_calls = blocks
        .into_values()
        .filter(|(_, name, _)| !name.is_empty())
        .map(|(id, name, raw_json)| {
            let parsed = serde_json::from_str::<Value>(&raw_json).unwrap_or_else(|_| json!({}));
            ToolCall {
                id: if id.is_empty() { next_call_id("ant") } else { id },
                name,
                args: if parsed.is_object() { parsed } else { json!({}) },
            }
        })
        .collect();

    Ok(Completion {
        text: full_text,
        tool_calls,
        raw_gemini_parts: Vec::new(),
        input_tokens,
        output_tokens,
    })
}
