//! Language pack loader & template NLU matcher reusing `packs/*.yaml` verbatim.

use std::collections::BTreeMap;
use std::path::Path;

use regex::Regex;
use serde::{Deserialize, Serialize};
use thiserror::Error;

use crate::text::normalise;

#[derive(Debug, Error)]
pub enum PackError {
    #[error("io error reading {path}: {source}")]
    Io {
        path: String,
        source: std::io::Error,
    },
    #[error("yaml parse error in {path}: {source}")]
    Yaml {
        path: String,
        source: serde_yaml::Error,
    },
}

#[derive(Debug, Clone, Deserialize)]
pub struct SlotSpec {
    #[serde(rename = "type")]
    pub kind: String,
    #[serde(default)]
    pub arg: Option<String>,
    #[serde(default)]
    pub min: Option<f64>,
    #[serde(default)]
    pub max: Option<f64>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct TemplateSpec {
    pub id: String,
    pub tool: String,
    #[serde(default)]
    pub patterns: Vec<String>,
    #[serde(default)]
    pub slots: BTreeMap<String, SlotSpec>,
    #[serde(default, rename = "const")]
    pub const_args: BTreeMap<String, serde_yaml::Value>,
    #[serde(default)]
    pub spoken: Option<String>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct LanguagePack {
    pub language: String,
    pub name: String,
    #[serde(default)]
    pub status: Option<String>,
    #[serde(default)]
    pub connectors: Vec<String>,
    #[serde(default)]
    pub markers: Vec<String>,
    #[serde(default)]
    pub send_words: Vec<String>,
    #[serde(default)]
    pub stop_words: Vec<String>,
    #[serde(default)]
    pub confirm_words: Vec<String>,
    #[serde(default)]
    pub deny_words: Vec<String>,
    #[serde(default)]
    pub templates: Vec<TemplateSpec>,
}

#[derive(Debug, Clone)]
struct CompiledPattern {
    regex: Regex,
    slots: Vec<String>,
    template_idx: usize,
}

#[derive(Debug, Clone)]
pub struct CompiledPack {
    pub spec: LanguagePack,
    patterns: Vec<CompiledPattern>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct NluMatch {
    pub language: String,
    pub template_id: String,
    pub tool: String,
    pub args: serde_json::Map<String, serde_json::Value>,
    pub spoken: Option<String>,
}

fn compile_literal_with_choices(raw: &str) -> String {
    let mut out = String::new();
    let mut rest = raw;
    while let Some(open) = rest.find('[') {
        out.push_str(&regex::escape(&rest[..open]));
        let after = &rest[open + 1..];
        if let Some(close) = after.find(']') {
            let alts: Vec<String> = after[..close]
                .split('|')
                .map(|a| regex::escape(a.trim()))
                .collect();
            out.push_str("(?:");
            out.push_str(&alts.join("|"));
            out.push(')');
            rest = &after[close + 1..];
        } else {
            out.push_str(&regex::escape("["));
            rest = after;
        }
    }
    out.push_str(&regex::escape(rest));
    out
}

fn compile_pattern(raw: &str, slots: &BTreeMap<String, SlotSpec>) -> Option<(Regex, Vec<String>)> {
    let norm = normalise(raw).trim().to_lowercase();
    let mut expr = String::from("(?i)^");
    let mut names = Vec::new();
    let mut rest = norm.as_str();
    while let Some(open) = rest.find('{') {
        let before = &rest[..open];
        expr.push_str(&compile_literal_with_choices(before));
        let after = &rest[open + 1..];
        let close = after.find('}')?;
        let slot_name = after[..close].trim();
        let group = match slots.get(slot_name).map(|s| s.kind.as_str()) {
            Some("number") => r"(\d+(?:\.\d+)?)",
            Some("domain") => r"((?:https?://)?[a-z0-9-]+(?:\.[a-z0-9-]+)+(?:/\S*)?)",
            _ => r"(.+?)",
        };
        expr.push_str(group);
        names.push(slot_name.to_string());
        rest = &after[close + 1..];
    }
    expr.push_str(&compile_literal_with_choices(rest));
    expr.push('$');
    Regex::new(&expr).ok().map(|r| (r, names))
}

fn yaml_to_json(val: &serde_yaml::Value) -> serde_json::Value {
    serde_json::to_value(val).unwrap_or(serde_json::Value::Null)
}

impl CompiledPack {
    pub fn from_yaml_str(path: &str, raw: &str) -> Result<Self, PackError> {
        let spec: LanguagePack = serde_yaml::from_str(raw).map_err(|source| PackError::Yaml {
            path: path.to_string(),
            source,
        })?;
        let mut patterns = Vec::new();
        for (idx, tpl) in spec.templates.iter().enumerate() {
            for pat in &tpl.patterns {
                if let Some((regex, slots)) = compile_pattern(pat, &tpl.slots) {
                    patterns.push(CompiledPattern {
                        regex,
                        slots,
                        template_idx: idx,
                    });
                }
            }
        }
        Ok(Self { spec, patterns })
    }

    pub fn load(path: impl AsRef<Path>) -> Result<Self, PackError> {
        let p = path.as_ref();
        let raw = std::fs::read_to_string(p).map_err(|source| PackError::Io {
            path: p.to_string_lossy().into_owned(),
            source,
        })?;
        Self::from_yaml_str(&p.to_string_lossy(), &raw)
    }

    pub fn match_text(&self, text: &str) -> Option<NluMatch> {
        let cleaned = normalise(text)
            .trim()
            .trim_end_matches(['.', '!', '?'])
            .trim()
            .to_lowercase();
        if cleaned.is_empty() {
            return None;
        }
        for cp in &self.patterns {
            let Some(caps) = cp.regex.captures(&cleaned) else {
                continue;
            };
            let tpl = &self.spec.templates[cp.template_idx];
            let mut args = serde_json::Map::new();
            for (k, v) in &tpl.const_args {
                args.insert(k.clone(), yaml_to_json(v));
            }
            let mut spoken = tpl.spoken.clone();
            let mut valid = true;
            for (i, slot_name) in cp.slots.iter().enumerate() {
                let raw_val = caps.get(i + 1).map(|m| m.as_str().trim()).unwrap_or("");
                let spec = tpl.slots.get(slot_name);
                let arg_key = spec
                    .and_then(|s| s.arg.as_deref())
                    .unwrap_or(slot_name.as_str())
                    .to_string();
                let json_val = match spec.map(|s| s.kind.as_str()) {
                    Some("number") => {
                        let Ok(num) = raw_val.parse::<f64>() else {
                            valid = false;
                            break;
                        };
                        if let Some(min) = spec.and_then(|s| s.min) {
                            if num < min {
                                valid = false;
                                break;
                            }
                        }
                        if let Some(max) = spec.and_then(|s| s.max) {
                            if num > max {
                                valid = false;
                                break;
                            }
                        }
                        if num.fract() == 0.0 {
                            serde_json::Value::from(num as i64)
                        } else {
                            serde_json::Value::from(num)
                        }
                    }
                    Some("domain") => {
                        if raw_val.contains(' ') || !raw_val.contains('.') {
                            valid = false;
                            break;
                        }
                        serde_json::Value::String(raw_val.to_string())
                    }
                    _ => {
                        // Never swallow multi-step sentences (e.g. "notepad and paste ...") into a single-step slot.
                        if matches!(tpl.tool.as_str(), "apps_open" | "web_open" | "window_focus" | "window_close")
                            && (raw_val.contains(" and ")
                                || raw_val.contains(" then ")
                                || raw_val.contains(" aur ")
                                || raw_val.contains(" और ")
                                || raw_val.contains(" फिर "))
                        {
                            valid = false;
                            break;
                        }
                        serde_json::Value::String(raw_val.to_string())
                    }
                };
                if let Some(s) = spoken.as_mut() {
                    *s = s.replace(&format!("{{{slot_name}}}"), raw_val);
                }
                args.insert(arg_key, json_val);
            }
            if valid {
                return Some(NluMatch {
                    language: self.spec.language.clone(),
                    template_id: tpl.id.clone(),
                    tool: tpl.tool.clone(),
                    args,
                    spoken,
                });
            }
        }
        None
    }
}

/// Load `en.yaml`, `hi.yaml`, `mr.yaml`, and `bho.yaml` if present under `dir`.
pub fn load_all(dir: impl AsRef<Path>) -> Vec<CompiledPack> {
    let base = dir.as_ref();
    let mut packs = Vec::new();
    for name in ["en.yaml", "hi.yaml", "mr.yaml", "bho.yaml"] {
        let p = base.join(name);
        if p.is_file() {
            if let Ok(pack) = CompiledPack::load(&p) {
                packs.push(pack);
            }
        }
    }
    packs
}

const HINGLISH_MARKERS: &[&str] = &[
    "kholo", "khol", "karo", "kar", "batao", "chala", "chalao", "band", "bhejo", "bhej",
    "dikhao", "aawaz", "awaz", "kam", "badhao", "badha", "likho", "roko", "rok", "kya",
    "hai", "mera", "meri", "aur", "phir", "dhundo", "dhoondho", "ugda", "pathva", "liha",
];

/// Detect whether the user's text contains Devanagari script or Hinglish words.
pub fn prefers_english_only(text: &str) -> bool {
    if text.chars().any(|c| ('\u{0900}'..='\u{097f}').contains(&c)) {
        return false;
    }
    let low = normalise(text).to_lowercase();
    !low.split(|c: char| !c.is_alphanumeric())
        .any(|w| HINGLISH_MARKERS.contains(&w))
}

pub fn match_any(packs: &[CompiledPack], text: &str) -> Option<NluMatch> {
    if prefers_english_only(text) {
        return packs
            .iter()
            .find(|p| p.spec.language == "en")
            .and_then(|p| p.match_text(text));
    }
    packs.iter().find_map(|p| p.match_text(text))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::path::PathBuf;

    fn packs_dir() -> PathBuf {
        PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .parent()
            .unwrap()
            .parent()
            .unwrap()
            .parent()
            .unwrap()
            .join("packs")
    }

    #[test]
    fn loads_real_yaml_packs_and_matches_en_and_hi() {
        let packs = load_all(packs_dir());
        assert!(packs.len() >= 2, "expected at least en and hi packs");

        let en = match_any(&packs, "set volume to 45").expect("en volume match");
        assert_eq!(en.tool, "volume_set");
        assert_eq!(en.language, "en");
        assert_eq!(en.args.get("percent").and_then(|v| v.as_i64()), Some(45));
        assert!(prefers_english_only("Open Chrome and search YouTube"));
        assert!(!prefers_english_only("chrome kholo aur volume kam karo"));
        assert!(!prefers_english_only("आवाज़ ४०"));

        let hi = match_any(&packs, "आवाज़ ४०").expect("hi devanagari digits match");
        assert_eq!(hi.tool, "volume_set");
        assert_eq!(hi.args.get("percent").and_then(|v| v.as_i64()), Some(40));

        assert!(match_any(&packs, "set volume to 250").is_none(), "out-of-range slot rejected");
        assert!(
            match_any(&packs, "open notepad and paste the lyrics of the worlds smallest violin there").is_none(),
            "multi-step natural request must go to the LLM tool loop, not web_open"
        );
        let site = match_any(&packs, "open example.org").expect("domain match");
        assert_eq!(site.tool, "web_open");
        assert_eq!(site.args.get("url").and_then(|v| v.as_str()), Some("example.org"));
    }
}
