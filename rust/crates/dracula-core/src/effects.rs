//! Effect vocabulary derived strictly from the user's own utterance.
//!
//! Direct port of `src/dracula/core/effects.py`: never reads page text, tool output, or model output.

use std::collections::BTreeSet;
use std::sync::LazyLock;

use regex::Regex;
use serde::{Deserialize, Serialize};

use crate::text::normalise;

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Effect {
    Read,
    Navigate,
    Type,
    Click,
    Submit,
    SendExternal,
    Delete,
    Install,
    Spend,
    AuthGrant,
    SystemChange,
    Disrupt,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Risk {
    Green = 0,
    Yellow = 1,
    Red = 2,
    Black = 3,
}

impl Effect {
    pub fn as_str(self) -> &'static str {
        match self {
            Effect::Read => "read",
            Effect::Navigate => "navigate",
            Effect::Type => "type",
            Effect::Click => "click",
            Effect::Submit => "submit",
            Effect::SendExternal => "send_external",
            Effect::Delete => "delete",
            Effect::Install => "install",
            Effect::Spend => "spend",
            Effect::AuthGrant => "auth_grant",
            Effect::SystemChange => "system_change",
            Effect::Disrupt => "disrupt",
        }
    }

    pub fn risk(self) -> Risk {
        match self {
            Effect::Read | Effect::Navigate | Effect::Click => Risk::Green,
            Effect::Type | Effect::Submit | Effect::SystemChange | Effect::SendExternal => Risk::Yellow,
            Effect::AuthGrant | Effect::Delete | Effect::Install | Effect::Spend | Effect::Disrupt => Risk::Red,
        }
    }

    /// Effects that always require human confirmation in every autonomy mode.
    pub fn is_always_confirm(self) -> bool {
        matches!(
            self,
            Effect::AuthGrant
                | Effect::SendExternal
                | Effect::Delete
                | Effect::Install
                | Effect::Spend
                | Effect::Disrupt
        )
    }
}

pub fn risk_of(effects: &BTreeSet<Effect>) -> Risk {
    effects.iter().map(|e| e.risk()).max().unwrap_or(Risk::Green)
}

static EFFECT_PATTERNS: LazyLock<Vec<(Regex, Effect)>> = LazyLock::new(|| {
    let raw: &[(&str, Effect)] = &[
        (r"(?i)\b(send|submit|bhejo|bhej\s*do|bhejiye|pathva)\b", Effect::Submit),
        (r"(भेजो|भेज\s*दो|भेजें|भेजिए|सबमिट|पाठवा|पाठव|पाठवा\s*द्या)", Effect::Submit),
        (r"(?i)\b(send|submit|post|share|publish|reply|message|bhejo|bhej\s*do|bhejiye|pathva)\b", Effect::SendExternal),
        (r"(भेजो|भेज\s*दो|भेजें|भेजिए|सबमिट|पाठवा|पाठव|पाठवा\s*द्या)", Effect::SendExternal),
        (r"(?i)\b(delete|remove|erase|discard|trash)\b", Effect::Delete),
        (r"(हटाओ|हटा\s*दो|मिटाओ|डिलीट|काढा|काढून\s*टाका)", Effect::Delete),
        (r"(?i)\b(install|uninstall|setup|set up)\b", Effect::Install),
        (r"(इंस्टॉल|संस्थापित|स्थापित)", Effect::Install),
        (r"(?i)\b(buy|pay|purchase|order|checkout|subscribe)\b", Effect::Spend),
        (r"(खरीदो|खरीद|खरेदी|विकत|पैसे\s*दो)", Effect::Spend),
        (r"(?i)\b(log\s*in|login|sign\s*in|signin|authenticate)\b", Effect::AuthGrant),
        (r"(लॉग\s*इन|साइन\s*इन|लॉगिन)", Effect::AuthGrant),
        (
            r"(?i)\b(settings?|preferences?|toggle|enable|disable|turn on|turn off|turn it up|turn it down|volume|mute|unmute|silence|louder|quieter|softer|play|pause|unpause|resume|next|previous|skip|last song|go back a track|stop music|stop playback|stop playing|lock|timer|countdown|note|screenshot|capture|reminder|reminders|remind|alarm|calendar|event|schedule|draft|cancel|rename|move|paste|create|make|new|organi[sz]e|sort|save|brightness|brighter|dimmer|dim|wifi|wi-fi|bluetooth|yaad\s*dilao|folder|close|minimize|minimise|maximize|maximise|restore|copy|clipboard|badhao|badha\s*do|kam\s*karo|chalao|chala\s*do|shuru\s*karo|roko|rok\s*do|band\s*karo)\b",
            Effect::SystemChange,
        ),
        (
            r"(आवाज|वाल्यूम|वॉल्यूम|म्यूट|अनम्यूट|जोर\s*करो|बढाओ|बढा\s*दो|तेज\s*करो|धीमी\s*करो|कम\s*करो|कम\s*कर\s*दो|बंद\s*करो|बंद\s*कर\s*दो|चलाओ|शुरू\s*करो|रोको|रोक\s*दो|अगला|पिछला|लाक|लॉक|कापी|कॉपी|क्लिपबोर्ड|टाइमर|नोट|स्क्रीनशॉट|कैप्चर|लगाओ|फोटो\s*लो|रिमाइंडर|अलार्म|कैलेंडर|ड्राफ्ट|रद्द|याद\s*दिला|बनाओ|बना\s*दो|नाम\s*बदल|सेव|band\s*karo)",
            Effect::SystemChange,
        ),
        (
            r"(?i)\b(type|write|enter|fill|dictate|execute|ipconfig|netstat|tracert|nslookup|arp|(?:do|run|perform)\s+(?:the\s+|a\s+)?(?:commands?|comands?|network\s+scan|scan|ping|tracert|ipconfig|netstat)|likho|likh\s*do|likh|likhen|likhiye|liha)\b",
            Effect::Type,
        ),
        (r"(लिखो|लिखें|लिखिए|लिख\s*दो|टाइप|लिहा|टाइप\s*करा)", Effect::Type),
        (r"(?i)\b(?:click|press|tap|scroll|select|choose|drag|hover|tick|double[- ]?click|right[- ]?click)\b", Effect::Click),
        (r"(क्लिक|दबाओ|दाबा|क्लिक\s*करा|स्क्रॉल)", Effect::Click),
        (
            r"(?i)\b(run|execute|show|display|view|list|check|open|launch|start|go to|goto|visit|browse|search|navigate|find|focus|switch|kholo|khol|dhundo|dhoondho|ugda|par\s*jao)\b",
            Effect::Navigate,
        ),
        (r"(खोलो|खोल|चालू\s*करो|उघडा|उघड|शोध|सर्च|ढूंढो|स्विच|पर\s*जाओ|पर\s*आओ)", Effect::Navigate),
    ];
    raw.iter()
        .map(|(pat, eff)| (Regex::new(pat).expect("valid effect regex"), *eff))
        .collect()
});

static PLAY_TARGET_RE: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"(?i)\bplay\s+([a-z0-9]+)").expect("valid play regex"));

/// Matches `play <something>` excluding `play music` / `play pause` (matches Python negative lookahead).
fn has_play_target(text: &str) -> bool {
    PLAY_TARGET_RE.captures_iter(text).any(|cap| {
        let word = cap.get(1).map(|m| m.as_str().to_ascii_lowercase()).unwrap_or_default();
        word != "music" && word != "pause"
    })
}

/// Derive allowed effects solely from the user's utterance (always includes `Read`).
pub fn effects_from_utterance(utterance: &str) -> BTreeSet<Effect> {
    let text = normalise(utterance);
    let mut found = BTreeSet::new();
    found.insert(Effect::Read);
    for (pat, eff) in EFFECT_PATTERNS.iter() {
        if pat.is_match(&text) {
            found.insert(*eff);
        }
    }
    if has_play_target(&text) {
        found.insert(Effect::Click);
        found.insert(Effect::Navigate);
    }
    found
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn send_words_in_en_hi_mr_grant_submit_and_send_external() {
        for sample in ["send it", "इसे भेजो", "पाठवा"] {
            let eff = effects_from_utterance(sample);
            assert!(eff.contains(&Effect::Submit), "missing submit for {sample}");
            assert!(eff.contains(&Effect::SendExternal), "missing send_external for {sample}");
        }
    }

    #[test]
    fn open_chrome_does_not_grant_click_or_send() {
        let eff = effects_from_utterance("open Chrome and search kimi");
        assert!(eff.contains(&Effect::Read));
        assert!(eff.contains(&Effect::Navigate));
        assert!(!eff.contains(&Effect::Click));
        assert!(!eff.contains(&Effect::Submit));
        assert!(!eff.contains(&Effect::SendExternal));
    }

    #[test]
    fn play_song_grants_click_and_navigate_but_play_music_only_system_change() {
        let song = effects_from_utterance("play kesariya");
        assert!(song.contains(&Effect::Click) && song.contains(&Effect::Navigate));
        let music = effects_from_utterance("play music");
        assert!(music.contains(&Effect::SystemChange));
        assert!(!music.contains(&Effect::Click));
    }
}
