//! OS keyring + `.env` secret loading (never logs or prints secret values).

use std::collections::BTreeMap;
use std::path::Path;

pub const KEYRING_SERVICE: &str = "dracula";

/// Map provider id to standard environment variable names.
pub fn env_key_for(provider_id: &str) -> &'static [&'static str] {
    match provider_id {
        "gemini" => &["GEMINI_API_KEY", "GOOGLE_API_KEY"],
        "openai" => &["OPENAI_API_KEY"],
        "anthropic" => &["ANTHROPIC_API_KEY"],
        "groq" => &["GROQ_API_KEY"],
        "nvidia" => &["NVIDIA_API_KEY"],
        "openrouter" => &["OPENROUTER_API_KEY"],
        _ => &[],
    }
}

/// Populate process env vars from `.env` without overwriting already-set env vars.
pub fn load_dotenv(path: impl AsRef<Path>) -> usize {
    let Ok(raw) = std::fs::read_to_string(path.as_ref()) else {
        return 0;
    };
    let mut loaded = 0;
    for line in raw.lines() {
        let trimmed = line.trim();
        if trimmed.is_empty() || trimmed.starts_with('#') {
            continue;
        }
        let body = trimmed.strip_prefix("export ").map(str::trim).unwrap_or(trimmed);
        let Some((k, v)) = body.split_once('=') else {
            continue;
        };
        let key = k.trim();
        let mut val = v.trim();
        if val.len() >= 2
            && ((val.starts_with('"') && val.ends_with('"'))
                || (val.starts_with('\'') && val.ends_with('\'')))
        {
            val = &val[1..val.len() - 1];
        }
        if !key.is_empty() && !val.is_empty() && std::env::var_os(key).is_none() {
            // Single-threaded startup call site only.
            unsafe { std::env::set_var(key, val) };
            loaded += 1;
        }
    }
    loaded
}

pub fn get_secret(provider_id: &str, overrides: &BTreeMap<String, String>) -> Option<String> {
    if let Some(v) = overrides.get(provider_id).filter(|s| !s.is_empty()) {
        return Some(v.clone());
    }
    if let Ok(entry) = keyring::Entry::new(KEYRING_SERVICE, provider_id) {
        if let Ok(val) = entry.get_password() {
            if !val.trim().is_empty() {
                return Some(val);
            }
        }
    }
    for env_name in env_key_for(provider_id) {
        if let Ok(val) = std::env::var(env_name) {
            if !val.trim().is_empty() {
                return Some(val);
            }
        }
    }
    None
}

pub fn set_secret(provider_id: &str, value: &str) -> Result<(), String> {
    let entry = keyring::Entry::new(KEYRING_SERVICE, provider_id)
        .map_err(|e| format!("keyring init failed: {e}"))?;
    if value.trim().is_empty() {
        let _ = entry.delete_credential();
        Ok(())
    } else {
        entry
            .set_password(value.trim())
            .map_err(|e| format!("keyring store failed: {e}"))
    }
}
