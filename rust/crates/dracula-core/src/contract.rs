//! The Task Contract: immutable allowance built from one user utterance.
//!
//! Direct port of `src/dracula/core/contract.py`.

use std::collections::BTreeSet;
use std::sync::LazyLock;

use chrono::{DateTime, Duration, Utc};
use regex::Regex;
use serde::{Deserialize, Serialize};
use uuid::Uuid;

use crate::effects::{effects_from_utterance, risk_of, Effect, Risk};

pub const DEFAULT_MAX_STEPS: usize = 12;
pub const CONTRACT_TTL_MINUTES: i64 = 10;
pub const ALWAYS_ALLOWED: &[&str] = &["system_status", "ui_snapshot", "windows_list"];
pub const RESTRICTED_TOOLS: &[&str] = &["files_write", "shell_run", "process_kill"];

static APP_NAMES_RE: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"(?i)\b(?:open|launch|start|run|close)\s+([a-z0-9][a-z0-9 .+#-]{0,40})")
        .expect("valid app regex")
});
static APP_SPLIT_RE: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"(?i)\s+(?:and|then|to|with|on|in)\s+").expect("valid split regex"));
static DOMAIN_RE: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"(?i)\b(?:on|in|at|visit|goto|go to)\s+([a-z0-9-]+(?:\.[a-z0-9-]+)+|[a-z]{3,})\b")
        .expect("valid domain regex")
});
static BARE_DOMAIN_RE: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"(?i)\b([a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|org|net|io|dev|ai|cn|edu|gov))\b")
        .expect("valid bare domain regex")
});
static URL_RE: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"(?i)https?://([^/\s]+)").expect("valid url regex"));

const STOPWORDS: &[&str] = &[
    "the", "a", "an", "it", "this", "that", "my", "me", "and", "then", "please", "for", "to", "up",
];

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ParsedIntent {
    pub name: String,
    #[serde(default)]
    pub args: serde_json::Map<String, serde_json::Value>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct TaskContract {
    pub id: String,
    pub utterance: String,
    pub allowed_skills: BTreeSet<String>,
    pub allowed_apps: BTreeSet<String>,
    pub allowed_domains: BTreeSet<String>,
    pub allowed_effects: BTreeSet<Effect>,
    pub max_risk: Risk,
    pub max_steps: usize,
    pub expires_at: DateTime<Utc>,
}

impl TaskContract {
    pub fn expired(&self, now: DateTime<Utc>) -> bool {
        now >= self.expires_at
    }

    pub fn permits_effect(&self, effect: Effect) -> bool {
        self.allowed_effects.contains(&effect)
    }

    pub fn permits_tool(&self, name: &str, effects: &BTreeSet<Effect>, now: DateTime<Utc>) -> bool {
        if self.expired(now) {
            return false;
        }
        if RESTRICTED_TOOLS.contains(&name) && !self.allowed_skills.contains(name) {
            return false;
        }
        effects.iter().all(|&e| self.permits_effect(e))
    }
}

fn apps_in(utterance: &str) -> BTreeSet<String> {
    let mut found = BTreeSet::new();
    for cap in APP_NAMES_RE.captures_iter(utterance) {
        let raw = cap.get(1).map(|m| m.as_str().trim().to_lowercase()).unwrap_or_default();
        let candidate = APP_SPLIT_RE.split(&raw).next().unwrap_or("").trim();
        if !candidate.is_empty() && !STOPWORDS.contains(&candidate) {
            found.insert(candidate.to_string());
        }
    }
    found
}

fn domains_in(utterance: &str) -> BTreeSet<String> {
    let mut found = BTreeSet::new();
    for cap in URL_RE.captures_iter(utterance) {
        if let Some(m) = cap.get(1) {
            found.insert(m.as_str().to_lowercase());
        }
    }
    for cap in BARE_DOMAIN_RE.captures_iter(utterance) {
        if let Some(m) = cap.get(1) {
            found.insert(m.as_str().to_lowercase());
        }
    }
    for cap in DOMAIN_RE.captures_iter(utterance) {
        if let Some(m) = cap.get(1) {
            let candidate = m.as_str().to_lowercase();
            if !STOPWORDS.contains(&candidate.as_str()) {
                found.insert(candidate);
            }
        }
    }
    found
}

/// Build an immutable contract from the user's utterance and rule-parsed intents only.
pub fn build_contract(utterance: &str, intents: &[ParsedIntent]) -> TaskContract {
    build_contract_at(
        utterance,
        intents,
        Utc::now(),
        Duration::minutes(CONTRACT_TTL_MINUTES),
        DEFAULT_MAX_STEPS,
    )
}

pub fn build_contract_at(
    utterance: &str,
    intents: &[ParsedIntent],
    now: DateTime<Utc>,
    ttl: Duration,
    max_steps: usize,
) -> TaskContract {
    let effects = effects_from_utterance(utterance);
    let mut skills: BTreeSet<String> = ALWAYS_ALLOWED.iter().map(|s| (*s).to_string()).collect();
    for intent in intents {
        skills.insert(intent.name.clone());
    }
    let trimmed: String = utterance.trim().chars().take(2000).collect();
    let risk = risk_of(&effects);
    let id = Uuid::new_v4().simple().to_string()[..16].to_string();
    TaskContract {
        id,
        utterance: trimmed,
        allowed_skills: skills,
        allowed_apps: apps_in(utterance),
        allowed_domains: domains_in(utterance),
        allowed_effects: effects,
        max_risk: risk,
        max_steps: max_steps.clamp(1, 40),
        expires_at: now + ttl,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn build_contract_extracts_apps_domains_and_blocks_unrequested_restricted_tools() {
        let c = build_contract("open Chrome and visit kimi.ai", &[]);
        assert!(c.allowed_apps.contains("chrome"));
        assert!(c.allowed_domains.contains("kimi.ai"));
        assert!(c.allowed_effects.contains(&Effect::Navigate));
        let eff = BTreeSet::from([Effect::Read]);
        assert!(!c.permits_tool("shell_run", &eff, Utc::now()));
        assert!(c.permits_tool("apps_open", &BTreeSet::from([Effect::Navigate]), Utc::now()));
    }
}
