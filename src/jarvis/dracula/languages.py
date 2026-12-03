"""Speech and reply language, chosen once and passed everywhere (T2.1, T2.2, T2.4).

Three separate things are easy to conflate and must not be:

* **The model.** Whisper ships English-only models (``base.en``) and multilingual ones
  (``small``). An English-only model does not degrade when asked for another language - it
  mis-transcribes or fails - so "remove the forced ``language='en'``" cannot mean "always
  pass None". It means pass what the model in hand can accept.
* **The request language.** What the recogniser is told to expect for one utterance. For a
  multilingual model that is either the user's chosen language or ``None`` (detect).
* **The reply language.** What the assistant answers in. T2.4: answer in the language the
  user spoke, which is not always the one they configured.

The inherited code had a single hard-coded ``"en"`` at five places plus ``STT_MODEL =
"base.en"``, so Hindi speech was transcribed as English. This module is the one place that
knows which model can serve which language.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Language:
    """One language the assistant can listen and reply in."""

    code: str  # ISO 639-1, the form Whisper and edge-tts both take
    name: str  # English name, for Settings and log lines
    native: str  # the name in its own script, for the language picker
    # Voice-name fragments for system TTS, most specific first. Windows voices are named
    # "Microsoft Kalpana - Hindi (India)"; macOS ones "Lekha". A cloud engine uses `code`.
    voice_hints: tuple[str, ...] = ()

    @property
    def is_english(self) -> bool:
        return self.code == "en"


ENGLISH = Language("en", "English", "English", ("english", "david", "zira", "guy", "aria"))
HINDI = Language("hi", "Hindi", "हिन्दी", ("hindi", "kalpana", "hemant", "swara", "madhur"))
MARATHI = Language("mr", "Marathi", "मराठी", ("marathi", "aarohi", "manohar"))
BHOJPURI = Language("bho", "Bhojpuri", "भोजपुरी", ("bhojpuri", "hindi"))

SUPPORTED: tuple[Language, ...] = (ENGLISH, HINDI, MARATHI, BHOJPURI)
BY_CODE: dict[str, Language] = {language.code: language for language in SUPPORTED}

# Devanagari is shared by Hindi, Marathi and Bhojpuri, so the script narrows to "Indic" rather
# than guessing between them. Guessing wrong would pick a reply voice for the wrong language,
# and the NLU packs' marker words settle it properly.
_SCRIPT_LANGUAGES: tuple[tuple[int, int, tuple[str, ...]], ...] = (
    (0x0900, 0x0980, ("hi", "mr", "bho")),  # Devanagari
    (0x0980, 0x0A00, ("bn",)),              # Bengali
    (0x0A00, 0x0A80, ("pa",)),              # Gurmukhi
    (0x0A80, 0x0B00, ("gu",)),              # Gujarati
    (0x0B80, 0x0C00, ("ta",)),              # Tamil
    (0x0C00, 0x0C80, ("te",)),              # Telugu
)

# Models worth trying for a language, best first. The first entry is what a fresh install loads.
#
# **English stays on `base.en`.** It scored 0.0% word error and 100% intent on the T7.4 sample,
# and the multilingual `base` scored 9.1% on the same clips - an English-only model is both more
# accurate and faster on English, so there is nothing to trade.
#
# **Indic moved to `medium` at T7.4, and the change was measured, not chosen.** The first version
# of this table put `small` first because the wake path runs continuously on CPU and `small` is
# several times faster. `docs/eval_hi.md` shows that reasoning is not enough to justify it:
# `small` transcribes Hindi at 78.6% word error with 17% intent accuracy, `medium` at 71.4% with
# 33%. Intent accuracy is what the user experiences, and doubling it is worth the inference cost.
#
# The cost is real and is not hidden: `medium` is roughly 1.5 GB on disk against `small`'s 500 MB,
# and noticeably slower per utterance on CPU. A user who cares about latency more than accuracy
# can set `small` in Settings, and `resolve_model` will honour it - a configured model is only
# overridden when it cannot serve the language at all.
#
# **Neither number is good yet.** 33% intent means two in three Hindi commands still reach the
# model. This table is the best of the models measured here, not a claim that Hindi works.
_DEFAULT_MODELS: dict[str, tuple[str, ...]] = {
    "en": ("base.en", "small.en", "base", "small"),
    "indic": ("medium", "small", "base"),
}


def english_only(model_name: str) -> bool:
    """Whether a Whisper model can only transcribe English.

    The naming convention is the only signal available without loading the model, and it is
    the one the Whisper distribution follows: ``tiny.en``, ``base.en``, ``small.en``,
    ``medium.en``.
    """
    return model_name.endswith(".en")


def default_model(code: str) -> str:
    """A sensible speech model for a language code."""
    tier = "en" if _normalise(code) == "en" else "indic"
    return _DEFAULT_MODELS[tier][0]


def request_language(model_name: str, preference: str = "auto") -> str | None:
    """What to pass as ``language=`` to ``WhisperModel.transcribe``.

    * English-only model → always ``"en"``. It cannot be told otherwise.
    * Multilingual model with a preference → that language code.
    * Multilingual model with ``auto`` → ``None``, which makes Whisper detect the language.
    """
    if english_only(model_name):
        return "en"
    choice = _normalise(preference)
    return None if choice in ("", "auto") else choice


def resolve_model(preference: str, configured_model: str = "") -> str:
    """The speech model to load for a language preference.

    A configured model is honoured when it can serve the language: switching to Hindi while
    ``base.en`` is selected would otherwise leave the user with a model that cannot hear them,
    which looks exactly like the wake word being broken.
    """
    choice = _normalise(preference)
    if not configured_model:
        return default_model(choice)
    if choice in ("", "auto", "en"):
        return configured_model  # an English or automatic preference needs nothing bigger
    return default_model(choice) if english_only(configured_model) else configured_model


def script_suggests(text: str) -> tuple[str, ...]:
    """Language codes whose script appears in `text`, most likely first.

    Only a hint. "Chrome kholo" is Hindi written in Latin letters and this returns nothing for
    it; the NLU packs' marker words are what recognise Hinglish.
    """
    seen: list[str] = []
    for char in text or "":
        point = ord(char)
        for start, end, codes in _SCRIPT_LANGUAGES:
            if start <= point < end and codes[0] not in seen:
                seen.extend(codes)
                break
    return tuple(seen)


def reply_language(preference: str, heard: str = "") -> str:
    """Which language to answer in (T2.4).

    The order the work order gives: what the speech model detected, then a marker word, then
    the user's preference. A detected code outside the supported set falls through rather than
    being returned, so an English reply comes back with an English voice instead of none.
    """
    code = _normalise(heard)
    if code in BY_CODE:
        return code
    for guess in script_suggests(heard):
        if guess in BY_CODE:
            return guess
    choice = _normalise(preference)
    return choice if choice in BY_CODE else "en"


# Region per language, for engines that want a full BCP-47 tag rather than an ISO 639-1 code.
# NVIDIA's Riva is the one that does; everything else takes the two-letter form.
_REGION: dict[str, str] = {"en": "US", "hi": "IN", "mr": "IN", "bho": "IN"}


def bcp47(code: str) -> str:
    """``hi`` → ``hi-IN``. For engines that reject a bare language code (Riva's ``language_code``)."""
    folded = _normalise(code)
    if folded not in BY_CODE:
        folded = "en"
    return f"{folded}-{_REGION.get(folded, 'US')}"


def engine_code(preference: str, model_name: str = "") -> str:
    """The ISO 639-1 code to send to a cloud engine, or ``""`` when the engine should detect.

    ``""`` is meaningful and is not the same as ``"en"``: every engine here has a way to detect
    (omit the field, or a ``detect_language`` flag), and sending ``"en"`` for an unknown
    preference is what made Hindi transcription requests go out labelled English.
    """
    choice = _normalise(preference)
    if choice in ("", "auto"):
        return ""
    if model_name and english_only(model_name):
        return "en"  # the engine's model cannot do anything else either
    return choice if choice in BY_CODE else ""


# Edge TTS voices per language (free, no key, 400+). A male voice where one exists, to match the
# assistant's English default; the first entry is used and the rest are fallbacks.
_EDGE_VOICES: dict[str, tuple[str, ...]] = {
    "en": ("en-US-GuyNeural", "en-GB-RyanNeural", "en-US-DavisNeural"),
    "hi": ("hi-IN-MadhurNeural", "hi-IN-SwaraNeural"),
    "mr": ("mr-IN-ManoharNeural", "mr-IN-AarohiNeural"),
    # Edge TTS has no Bhojpuri voice; Hindi is the closest and is how the work order says to route it.
    "bho": ("hi-IN-MadhurNeural", "hi-IN-SwaraNeural"),
}


def edge_voice(preference: str, configured: str = "") -> str:
    """The Edge TTS voice for a language, or the configured one when it suits that language.

    A configured voice is kept only if its language tag matches: a user who picked an English
    voice and then switched to Hindi wants Hindi spoken, not English read aloud by an English voice.
    """
    choice = _normalise(preference)
    code = choice if choice in BY_CODE else "en"
    if configured and configured.lower().startswith(f"{code}-"):
        return configured
    return _EDGE_VOICES.get(code, _EDGE_VOICES["en"])[0]


def voice_hints(preference: str) -> tuple[str, ...]:
    """Name fragments for a system voice in this language, most specific first.

    Used to find an installed Windows or macOS voice. Empty for English, where the existing
    default-voice selection already works and must not change.
    """
    code = _normalise(preference)
    entry = BY_CODE.get(code)
    return entry.voice_hints if entry and not entry.is_english else ()


def language(code: str) -> Language:
    """Look up a language, falling back to English rather than raising.

    A settings file edited by hand can contain anything; refusing to speak at all because of
    one unknown code is worse than answering in English.
    """
    return BY_CODE.get(_normalise(code), ENGLISH)


def _normalise(code: str) -> str:
    """``hi-IN`` and ``HI`` both become ``hi``; ``auto`` is passed through as-is."""
    folded = (code or "").strip().lower()
    if not folded:
        return "auto"
    return folded.split("-")[0]
