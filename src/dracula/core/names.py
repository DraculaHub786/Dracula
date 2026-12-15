"""Which words wake the assistant, across scripts (T2.1).

The legacy matcher knew one name in one script: a frozenset of Latin misspellings plus a
sound-alike regex (legacy wake compat). A Devanagari transcript produced no wake at all —
not because the name was wrong, but because the tokeniser had already split the word into
single letters before the matcher saw it.

A name is a *sound*, so matching is by sound in both scripts:

* Latin: the measured spellings table, one-edit distance, and the consonant-frame regex that
  already existed. Kept as-is because it is measured and the existing tests pin it.
* Devanagari: the consonant skeleton. "ड्रैकुला", "ड्राकुला" and "ड्रेकुला" all reduce to
  ड-र-क-ल; "ड्रॅक्युला" gains a य from its conjunct, so skeletons are compared with a small
  tolerance rather than for equality.

The assistant's name is configurable and contributes its own spelling. Both built-in names ("Dracula" and legacy wake compat)  # legacy-wake-compat stay acceptable at all times.
"""

from __future__ import annotations

import difflib
import re
import unicodedata
from dataclasses import dataclass

from .text import is_devanagari, skeleton

# Sound-alike Latin spellings per built-in name. These came from measurement against the speech
# model, so they are data rather than something derived at import time.
_LATIN_SPELLINGS: dict[str, frozenset[str]] = {
    "jarvis": frozenset({  # legacy-wake-compat
        "jarvis", "jervis", "jarvus", "jarves", "jarvas", "jarviss", "jarvish", "jarviz", "jarwis", "javis",  # legacy-wake-compat
        "jarvice", "jarvys", "jarvies", "jarbis", "jarfis", "jorvis", "jurvis", "charvis", "djarvis", "zarvis",  # legacy-wake-compat
    }),
    "dracula": frozenset({
        "dracula", "drakula", "draculla", "drakulla", "dracola", "dracura", "dracala", "drakala",
        "drakyla", "dracila", "trakula", "drakulah", "draculah", "drakura", "drakla",
    }),
}

# Devanagari spellings grouped by the name they mean. Storing the words rather than only their
# skeletons keeps the source reviewable: a Hindi speaker can check these by eye.
_DEVANAGARI_SPELLINGS: dict[str, tuple[str, ...]] = {
    "dracula": (
        "ड्रैकुला", "ड्राकुला", "ड्रेकुला", "ड्रॅक्युला", "ड्राक्युला", "ड्रैक्युला",
        "डराकुला", "ड्रेक्युला", "ड्राकुला", "ड्राकूला",
    ),
    "jarvis": (  # legacy-wake-compat
        "जार्विस", "जर्विस", "जारविस", "जर्वीस", "जार्वीस", "जारवीस",
    ),
}

# Words that sound like a name but are ordinary speech. Without this a sentence about "travis"
# or the "service" wakes the assistant constantly, which is worse than a missed wake because the
# user cannot finish a sentence.
_NOT_NAMES = frozenset({
    "travis", "jarvik", "marvin", "service", "nervous", "harvest", "jars", "jarring",
    "jeeves", "chafes", "chavez", "javas", "jobs", "jabs",
    # Devanagari words whose consonant frame collides with a name
    "सर्विस", "सर्वेस", "डर", "कल",
})

# A name said as two words ("jar this", "dra cula"), keyed by the first word. The second word
# must be in the set, which is what keeps a bare "jar" from being a wake.
_SPLIT_NAMES = {"jar": {"vis", "this", "viss", "vice", "wis", "bis", "fis", "us"},
                "char": {"vis", "this", "vice"}, "ja": {"vis", "vice"}, "jah": {"vis", "vice"},
                "jarv": {"is", "us"}, "jarve": {"is", "us"},
                "dra": {"cula", "kula", "culla", "kyula"}, "drac": {"ula", "yula"}}

_GREETINGS = frozenset({"hey", "hi", "hello", "ok", "okay", "yo", "hay", "a", "eh", "oh"})
# Devanagari greetings ("अरे ड्रैकुला"), stripped the same way so they do not end up in the
# command handed to the orchestrator.
_DEVANAGARI_GREETINGS = frozenset({"अरे", "अरै", "ओए", "हे", "हैलो", "ओ", "अजी", "सुनो"})

# Sound-alike regex for legacy wake compat: j/ch, an open vowel, r/n/l, v/b/f, vowel, s.
_JARVIS_SOUND = re.compile(r"^(?:j|dj|zh|ch)[aeou]+h?[rnl]{0,2}[vbf]+[aeiouy]+(?:s|ss|z|sh|ce|se|x)$")  # legacy-wake-compat

_SKELETON_SIMILARITY = 0.8


def _within_one_edit(word: str, target: str) -> bool:
    if word == target:
        return True
    if abs(len(word) - len(target)) > 1:
        return False
    if len(word) == len(target):
        return sum(a != b for a, b in zip(word, target, strict=True)) == 1
    short, long = (word, target) if len(word) < len(target) else (target, word)
    return any(long[:i] + long[i + 1:] == short for i in range(len(long)))


def _similar_skeleton(heard: str, expected: str) -> bool:
    """Whether two consonant frames name the same thing.

    Equal frames are the common case. One consonant different is allowed because a conjunct
    ("क्य" in ड्रॅक्युला) contributes a consonant the plainer spelling lacks, and because a speech
    model may or may not hear a nasal. Beyond that, the ratio test catches the rest.
    """
    if not heard or not expected:
        return False
    if heard == expected:
        return True
    if abs(len(heard) - len(expected)) <= 1:
        if len(heard) == len(expected) and sum(a != b for a, b in zip(heard, expected, strict=True)) <= 1:
            return True
        short, long = (heard, expected) if len(heard) < len(expected) else (expected, heard)
        if any(long[:i] + long[i + 1:] == short for i in range(len(long))):
            return True
    return difflib.SequenceMatcher(None, heard, expected).ratio() >= _SKELETON_SIMILARITY


def _is_latin_name(word: str, name: str) -> bool:
    lowered = unicodedata.normalize("NFC", word).casefold().removesuffix("'s")
    if lowered in _NOT_NAMES:
        return False
    if lowered in _LATIN_SPELLINGS.get(name, frozenset()):
        return True
    # A configured name that is not one of the built-ins ("Nova", "Friday") has no spellings table
    # and no sound-alike regex, so it is matched exactly and then one edit away. The j/g/c guard
    # below belongs to the built-in names only: it exists to stop the sound-alike regex from
    # accepting half the dictionary, and applying it to a custom name made every such name
    # unmatchable unless it happened to start with one of those letters.
    if name not in _LATIN_SPELLINGS:
        return lowered == name or (len(lowered) >= 4 and _within_one_edit(lowered, name))
    if len(lowered) >= 5 and lowered[0] in "jgc" and _within_one_edit(lowered, name):
        return True
    if name == "dracula" and len(lowered) >= 6 and lowered[0] == "d" and _within_one_edit(lowered, name):
        return True
    # The sound-alike regex only describes the legacy wake name.  # legacy-wake-compat
    return name == "jarvis" and 5 <= len(lowered) <= 9 and _JARVIS_SOUND.match(lowered) is not None  # legacy-wake-compat


def _is_devanagari_name(word: str, name: str) -> bool:
    if word in _NOT_NAMES:
        return False
    heard = skeleton(unicodedata.normalize("NFC", word))
    if not heard:
        return False
    for spelling in _DEVANAGARI_SPELLINGS.get(name, ()):
        if _similar_skeleton(heard, skeleton(unicodedata.normalize("NFC", spelling))):
            return True
    # A custom name configured in Devanagari matches itself by skeleton and nothing else.
    if not name.isascii():
        return _similar_skeleton(heard, skeleton(unicodedata.normalize("NFC", name)))
    return False


@dataclass(frozen=True)
class WakeNames:
    """Every spelling that wakes the assistant, in both scripts."""

    names: tuple[str, ...]

    @classmethod
    def from_setting(cls, configured: str = "") -> WakeNames:
        """Build from the configured assistant name.

        A configured name ("Dracula", "Nova") contributes its own letter form
        alongside the built-in names (including legacy wake alias).
        """
        cleaned = re.sub(r"[^a-z\u0900-\u097f]", "", (configured or "").casefold())
        names = ["jarvis", "dracula"]  # legacy-wake-compat
        if cleaned and cleaned not in names:
            names.append(cleaned)
        return cls(tuple(names))

    def matches(self, word: str) -> bool:
        """Whether one token is the assistant's name, in either script."""
        if not word:
            return False
        if any(is_devanagari(char) for char in word):
            return any(_is_devanagari_name(word, name) for name in self.names)
        return any(_is_latin_name(word, name) for name in self.names)

    def split_span(self, first: str, second: str) -> int:
        """How many tokens a split name occupies: 2, or 0 when the pair is not one."""
        key = first.casefold().removesuffix("'s")
        return 2 if second.casefold() in _SPLIT_NAMES.get(key, ()) else 0

    def is_greeting(self, word: str) -> bool:
        return word.casefold() in _GREETINGS or word in _DEVANAGARI_GREETINGS
