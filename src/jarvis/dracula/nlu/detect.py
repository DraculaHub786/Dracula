"""Which language is this utterance in? (T2.4)

The work order gives an order, and the order is the whole design:

1. **What the speech model detected.** Whisper reports the language it heard. That is the
   strongest signal available and it is almost always right when the model is multilingual.
   It is also sometimes absent (an English-only model) and occasionally wrong on one word,
   so it is first but not final.
2. **Marker words.** A bank of function words per pack, because script alone cannot separate
   Hindi from Marathi - both are Devanagari - and because Hinglish is Latin-script Hindi,
   which no script detector can find. "करो" is Hindi where "करा" is Marathi; "karo" in
   Latin letters is still Hindi.
3. **The user's preference.** Their configured reply language. This is the fallback, not the
   answer: the point of T2.4 is to answer in the language actually spoken, not the one in
   Settings.

Two things this deliberately does not do. It does not guess between Hindi and Bhojpuri by
script, because they share one and guessing wrong picks a reply voice for the wrong
language; Bhojpuri is T2.6 and brings its own markers. And it does not require a confident
answer - an utterance with no markers and no detected language is not "unknown", it is the
preference, because refusing to reply is worse than replying in the default.
"""

from __future__ import annotations

from dataclasses import dataclass

from .. import languages as lang
from .. import text as textlib
from .pack import Pack

# How much a marker word is worth, and what counts as enough to decide.
#
# One marker is enough. The first version required two, which meant a real command like
# "Chrome खोलो" (one marker, "खोलो") scored below the bar and fell through to the preference -
# and since the preference defaults to auto, ordinary Hindi commands were detected as English.
# A marker here is a function word or a common verb, not a product name, so a single hit is a
# genuine signal; the score still rises with each additional marker, and the margin over the
# runner-up is what decides a contested sentence.
_MARKER_WEIGHT = 0.5
_MARKER_THRESHOLD = 0.5


@dataclass(frozen=True)
class Detection:
    """The language an utterance is in, and why - so a wrong answer can be explained."""

    language: str
    source: str  # "speech" | "markers" | "preference"
    confidence: float

    @property
    def is_confident(self) -> bool:
        return self.confidence >= 0.7


def marker_scores(text: str, packs: dict[str, Pack]) -> dict[str, float]:
    """How strongly each pack's vocabulary appears in `text`.

    Whole tokens only, normalised the same way matching normalises. A marker that is a
    substring of a longer word ("is" inside "this") must not count, or every English
    sentence would score for every pack.
    """
    folded = textlib.normalise(text or "").casefold()
    tokens = {token.lower for token in textlib.words(folded)}
    if not tokens:
        return {}
    scores: dict[str, float] = {}
    for code, pack in packs.items():
        hits = len(tokens & pack.markers)
        if hits:
            # A tie goes to the non-English pack, and the reason is a fact about how people
            # actually speak. "play karo" matches one marker in each pack - "play" is English,
            # "karo" is Hindi - but English speakers do not say "karo" while Hindi speakers say
            # "play" constantly. Borrowed English content words are ordinary; borrowed Hindi
            # grammar is not. So a tie means Hinglish, and Hinglish is Hindi. The epsilon can
            # never promote a pack over one with genuinely more evidence.
            bonus = 0.0 if code == "en" else 0.01
            scores[code] = hits * _MARKER_WEIGHT + bonus
    return scores


def _strip_region(code: str) -> str:
    return (code or "").strip().lower().split("-")[0]


def detect(text: str, packs: dict[str, Pack], *, heard: str = "", preference: str = "auto") -> Detection:
    """The language of one utterance, by the order the work order gives.

    `heard` is the code the speech model reported (may be "" or "auto"); `preference` is the
    user's configured language (may be "auto").
    """
    supported = set(packs)

    # 1. What the model heard. Accepted only if we have a pack for it: a Marathi answer when
    #    only Hindi and English packs exist would pick a reply voice and then find no rules.
    spoken = _strip_region(heard)
    if spoken and spoken not in ("", "auto") and spoken in supported:
        return Detection(spoken, "speech", 0.9)

    # 2. Marker words, when one language is clearly ahead.
    scores = marker_scores(text, packs)
    if scores:
        best = max(scores, key=lambda code: scores[code])
        runner_up = max((v for k, v in scores.items() if k != best), default=0.0)
        if scores[best] >= _MARKER_THRESHOLD and scores[best] > runner_up:
            # Calibrated against the sample transcripts rather than guessed. A single distinct
            # function word ("karo" in "play karo") is enough to be confident: a common verb in
            # the right language almost never appears by accident in the other one. Two markers
            # score higher still, so "Chrome kholo aur ..." cannot be beaten by a stray English
            # word sitting beside it.
            hits = scores[best] / _MARKER_WEIGHT
            confidence = min(0.9, 0.7 + 0.08 * (hits - 1) + 0.05 * (scores[best] - runner_up))
            return Detection(best, "markers", confidence)

    # 3. The user's preference, when it is a real choice rather than "auto".
    chosen = _strip_region(preference)
    if chosen and chosen not in ("", "auto") and chosen in supported:
        return Detection(chosen, "preference", 0.5)

    # Nothing said anything. English, which always has a pack and a voice.
    return Detection("en", "preference", 0.3)


def spoken_code(detected: Detection, preference: str = "auto") -> str:
    """The language to answer in.

    Deliberately thin. `languages.reply_language` is already the one implementation of "which
    language do we speak"; it is used by the voice engines and has its own tests. A second
    implementation here would give the product two answers to the same question, which is how
    a reply ends up spoken by a voice that does not match its words.

    What this adds is the confidence gate only: a confident detection is passed as `heard` so
    it wins, and a weak one is withheld so the user's preference decides. A single stray marker
    word must not flip the voice mid-conversation.
    """
    return lang.reply_language(preference, detected.language if detected.is_confident else "")


def instruction(detected: Detection, preference: str = "auto") -> str:
    """A sentence for the model's instructions, or "" when there is nothing to say.

    Without this the words are written in whatever language the model drifts into while the
    voice is chosen from the detected language, so a Hindi question can be answered in English
    by a Hindi voice. T2.4 is "reply in the language the user spoke", and that is a fact about
    the text as much as about the voice. English returns "" so the English prompt is unchanged.
    """
    entry = lang.BY_CODE.get(spoken_code(detected, preference))
    if entry is None or entry.is_english:
        return ""
    return f"The user is speaking {entry.name}. Reply in {entry.name}."
