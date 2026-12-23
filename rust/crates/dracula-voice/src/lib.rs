//! Pure-Rust voice primitives (DEC-023 / Phase 5 of `docs/RUST_MIGRATION.md`).
//!
//! Uses `dracula-core::kernels::vad_rms_zcr_i16` for zero-allocation PCM math,
//! keeps wake verification bounded to `<= 2.0 s`, and never saves raw audio to disk.

use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;

use dracula_core::kernels::vad_rms_zcr_i16;
use dracula_core::text::{normalise, words};

pub const SAMPLE_RATE: u32 = 16_000;
pub const WAKE_VERIFY_WINDOW_S: f32 = 2.0;
pub const MAX_WAKE_SAMPLES: usize = (SAMPLE_RATE as f32 * WAKE_VERIFY_WINDOW_S) as usize;

const DEFAULT_WAKE_FORMS: &[&str] = &[
    "dracula",
    "drakula",
    "ड्रेकुला",
    "ड्रैकुला",
    "ड्राकुला",
];

#[derive(Debug, Clone)]
pub struct VoiceActivityDetector {
    pub sample_rate: u32,
    pub energy_threshold: f64,
    pub noise_floor: f64,
    pub min_speech_ms: f64,
}

impl Default for VoiceActivityDetector {
    fn default() -> Self {
        Self::new(SAMPLE_RATE, 180.0, 120.0)
    }
}

impl VoiceActivityDetector {
    pub fn new(sample_rate: u32, energy_threshold: f64, min_speech_ms: f64) -> Self {
        Self {
            sample_rate: sample_rate.max(8_000),
            energy_threshold,
            noise_floor: energy_threshold * 0.4,
            min_speech_ms,
        }
    }

    pub fn is_speech_frame(&mut self, pcm: &[i16]) -> bool {
        if pcm.is_empty() {
            return false;
        }
        let (rms, zcr) = vad_rms_zcr_i16(pcm);
        if rms < self.energy_threshold * 0.8 {
            self.noise_floor = 0.92 * self.noise_floor + 0.08 * rms;
        }
        let gate = self.energy_threshold.max(self.noise_floor * 2.2);
        rms >= gate && (0.01..=0.65).contains(&zcr)
    }

    pub fn speech_ratio(&mut self, pcm: &[i16]) -> f64 {
        let win = ((self.sample_rate as f64) * 0.04) as usize;
        if win == 0 || pcm.len() < win {
            return 0.0;
        }
        let mut total = 0usize;
        let mut voiced = 0usize;
        for chunk in pcm.chunks_exact(win) {
            total += 1;
            if self.is_speech_frame(chunk) {
                voiced += 1;
            }
        }
        if total == 0 {
            0.0
        } else {
            voiced as f64 / total as f64
        }
    }
}

/// Trim an audio buffer to the trailing `WAKE_VERIFY_WINDOW_S` (2.0 s) window.
pub fn bound_wake_window(pcm: &[i16], sample_rate: u32) -> &[i16] {
    let max_len = (sample_rate.max(8_000) as usize) * 2;
    if pcm.len() > max_len {
        &pcm[pcm.len() - max_len..]
    } else {
        pcm
    }
}

/// Encode mono 16-bit signed PCM into an in-memory RIFF/WAVE buffer for cloud STT APIs.
pub fn encode_wav_i16_mono(pcm: &[i16], sample_rate: u32) -> Vec<u8> {
    let data_bytes = (pcm.len() * 2) as u32;
    let mut out = Vec::with_capacity(44 + data_bytes as usize);
    out.extend_from_slice(b"RIFF");
    out.extend_from_slice(&(36u32 + data_bytes).to_le_bytes());
    out.extend_from_slice(b"WAVEfmt ");
    out.extend_from_slice(&16u32.to_le_bytes()); // PCM chunk size
    out.extend_from_slice(&1u16.to_le_bytes()); // PCM format
    out.extend_from_slice(&1u16.to_le_bytes()); // mono
    out.extend_from_slice(&sample_rate.to_le_bytes());
    out.extend_from_slice(&(sample_rate * 2).to_le_bytes()); // byte rate
    out.extend_from_slice(&2u16.to_le_bytes()); // block align
    out.extend_from_slice(&16u16.to_le_bytes()); // bits per sample
    out.extend_from_slice(b"data");
    out.extend_from_slice(&data_bytes.to_le_bytes());
    for &sample in pcm {
        out.extend_from_slice(&sample.to_le_bytes());
    }
    out
}

/// Match `"Dracula"` / `"ड्रेकुला"` / custom aliases anywhere in the transcript and return
/// any command text following the wake word.
pub fn match_wake_word(transcript: &str, aliases: &[String]) -> Option<String> {
    let norm = normalise(transcript);
    let toks = words(&norm);
    for tok in &toks {
        let lower = tok.lower();
        let matched = DEFAULT_WAKE_FORMS.iter().any(|w| *w == lower)
            || aliases.iter().any(|a| normalise(a).to_lowercase() == lower);
        if matched {
            let after = norm[tok.end..]
                .trim_start_matches(|c: char| matches!(c, ',' | ':' | ';' | '-' | '.' | ' '))
                .trim();
            return Some(after.to_string());
        }
    }
    None
}

/// Thread-safe instant barge-in / kill flag shared between hotkey, WS cancel, and audio output.
#[derive(Debug, Clone, Default)]
pub struct BargeInFlag(Arc<AtomicBool>);

impl BargeInFlag {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn trip(&self) {
        self.0.store(true, Ordering::SeqCst);
    }

    pub fn clear(&self) {
        self.0.store(false, Ordering::SeqCst);
    }

    pub fn is_tripped(&self) -> bool {
        self.0.load(Ordering::SeqCst)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn vad_distinguishes_silence_from_tone() {
        let mut vad = VoiceActivityDetector::default();
        let silence = vec![0i16; 16_000];
        assert!(vad.speech_ratio(&silence) < 0.05);

        let tone: Vec<i16> = (0..16_000)
            .map(|i| (((i as f64) * 2.0 * core::f64::consts::PI * 300.0 / 16_000.0).sin() * 5_000.0) as i16)
            .collect();
        assert!(vad.speech_ratio(&tone) > 0.8);
    }

    #[test]
    fn wake_matcher_handles_latin_devanagari_and_command_extraction() {
        assert_eq!(
            match_wake_word("Dracula, open Chrome", &[]).as_deref(),
            Some("open Chrome")
        );
        assert_eq!(
            match_wake_word("ड्रैकुला आवाज़ कम करो", &[]).as_deref(),
            Some("आवाज कम करो")
        );
        assert!(match_wake_word("open the window", &[]).is_none());
    }

    #[test]
    fn wav_header_and_wake_window_bounds_are_valid() {
        let samples = vec![100i16; 48_000];
        let bounded = bound_wake_window(&samples, 16_000);
        assert_eq!(bounded.len(), MAX_WAKE_SAMPLES);
        let wav = encode_wav_i16_mono(&samples[..100], 16_000);
        assert_eq!(&wav[0..4], b"RIFF");
        assert_eq!(&wav[8..12], b"WAVE");
        assert_eq!(wav.len(), 44 + 200);
    }
}
