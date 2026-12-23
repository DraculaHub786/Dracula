//! Unicode text handling shared by wake-word verification and NLU packs.
//!
//! Direct port of `src/dracula/core/text.py`: preserves Devanagari combining marks (matras)
//! on tokens, strips nukta (`\u{093c}`), folds danda and typographic punctuation, and maps
//! Devanagari digits (`\u{0966}`..=`\u{096f}`) to ASCII digits.

use unicode_normalization::UnicodeNormalization;

const DEVANAGARI_START: u32 = 0x0900;
const DEVANAGARI_END: u32 = 0x0980;
const NUKTA: char = '\u{093c}';
const DEVANAGARI_ZERO: u32 = 0x0966;
const DEVANAGARI_NINE: u32 = 0x096f;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Token {
    pub text: String,
    pub start: usize,
    pub end: usize,
}

impl Token {
    pub fn lower(&self) -> String {
        self.text.to_lowercase()
    }
}

pub fn is_devanagari(ch: char) -> bool {
    let cp = ch as u32;
    (DEVANAGARI_START..DEVANAGARI_END).contains(&cp)
}

/// Returns true for combining marks (Devanagari matras, virama, accents, and Mn/Mc/Me ranges).
/// Covers the common Indic/Latin/general combining blocks without pulling an extra Unicode-category crate.
pub fn is_combining(ch: char) -> bool {
    let cp = ch as u32;
    matches!(
        cp,
        0x0300..=0x036F // Combining Diacritical Marks
            | 0x0900..=0x0903 // Devanagari combining signs
            | 0x093A..=0x094F // Devanagari nukta, matras, virama
            | 0x0951..=0x0957 // Devanagari stress/vowel signs
            | 0x0962..=0x0963 // Devanagari vowel signs
            | 0x0981..=0x0983
            | 0x09BC..=0x09CD
            | 0x09D7
            | 0x09E2..=0x09E3
            | 0x1AB0..=0x1AFF
            | 0x1DC0..=0x1DFF
            | 0x20D0..=0x20FF
            | 0xFE20..=0xFE2F
    )
}

fn is_apostrophe(ch: char) -> bool {
    matches!(ch, '\'' | '\u{2019}' | '\u{02bc}')
}

fn fold_punct(ch: char) -> char {
    match ch {
        '\u{0964}' | '\u{0965}' => '.',
        '\u{2018}' | '\u{2019}' => '\'',
        '\u{201c}' | '\u{201d}' => '"',
        '\u{2013}' | '\u{2014}' => '-',
        '\u{00a0}' | '\u{2009}' | '\u{202f}' => ' ',
        other => other,
    }
}

/// Canonical form for matching: NFC, nukta removed, Devanagari digits to ASCII, punctuation folded.
pub fn normalise(text: &str) -> String {
    if text.is_empty() {
        return String::new();
    }
    let folded: String = text
        .nfc()
        .filter(|&ch| ch != NUKTA)
        .map(fold_punct)
        .map(|ch| {
            let cp = ch as u32;
            if (DEVANAGARI_ZERO..=DEVANAGARI_NINE).contains(&cp) {
                char::from_u32(('0' as u32) + (cp - DEVANAGARI_ZERO)).unwrap_or(ch)
            } else {
                ch
            }
        })
        .collect();
    folded.nfc().collect()
}

/// Split into words while keeping combining marks attached to their preceding letter.
pub fn words(text: &str) -> Vec<Token> {
    let mut tokens = Vec::new();
    let chars: Vec<(usize, char)> = text.char_indices().collect();
    let mut start: Option<usize> = None;

    for (idx, &(byte_pos, ch)) in chars.iter().enumerate() {
        if ch.is_alphanumeric() {
            if start.is_none() {
                start = Some(byte_pos);
            }
        } else if is_combining(ch) {
            continue;
        } else if is_apostrophe(ch)
            && start.is_some()
            && chars.get(idx + 1).is_some_and(|&(_, next)| next.is_alphabetic())
        {
            continue;
        } else if let Some(s) = start.take() {
            tokens.push(Token {
                text: text[s..byte_pos].to_string(),
                start: s,
                end: byte_pos,
            });
        }
    }
    if let Some(s) = start {
        tokens.push(Token {
            text: text[s..].to_string(),
            start: s,
            end: text.len(),
        });
    }
    tokens
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn normalise_folds_nukta_danda_and_devanagari_digits() {
        assert_eq!(normalise("ज़्यादा १2३।"), "ज्यादा 123.");
        assert_eq!(normalise("“Dracula” — खोलो॥"), "\"Dracula\" - खोलो.");
        assert_eq!(normalise(""), "");
    }

    #[test]
    fn words_keeps_devanagari_matras_and_apostrophes() {
        let toks = words("ड्रैकुला don't Chrome खोलो!");
        let got: Vec<&str> = toks.iter().map(|t| t.text.as_str()).collect();
        assert_eq!(got, vec!["ड्रैकुला", "don't", "Chrome", "खोलो"]);
    }
}
