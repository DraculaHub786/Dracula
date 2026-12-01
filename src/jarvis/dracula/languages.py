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

# Models worth trying for a language, best first. Base-tier is the default because the wake
# path runs continuously on CPU; the user can raise it in Settings.
_DEFAULT_MODELS: dict[str, tuple[str, ...]] = {
    "en": ("base.en", "small.en", "base", "small"),
    "indic": ("small", "base", "medium"),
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
