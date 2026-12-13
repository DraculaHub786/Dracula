"""Unicode text handling shared by the wake word and, from T2.3, the NLU packs.

The inherited code assumed Latin script in three separate places: the wake-word regex
``[A-Za-z]+``, the English-only speech model, and a hard-coded ``language="en"``. The first
is the one that fails silently rather than loudly.

``str.isalnum()`` and ``re``'s ``\\w`` both report a Devanagari vowel sign as a word
boundary, because matras are category ``Mn``/``Mc`` rather than ``Lo``. So the transcript
"ड्रैकुला Chrome खोलो" tokenises to ``ड``, ``र``, ``क``, ``ल``, ``Chrome``, ``ख``, ``ल`` -
every vowel sign dropped and the word unrecognisable. A combining mark belongs to the letter
in front of it, so a token has to carry it.

This module is deliberately about script, not about meaning. Language detection and the
per-language number words belong to the NLU packs; keeping the two apart means the tokeniser
can be tested against real transcripts without loading a pack.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass

# Devanagari block. The nukta is a combining dot some keyboards insert under a consonant;
# removing it makes "ज़" compare equal to "ज", which is how people actually edit these words.
_DEVANAGARI_START = 0x0900
_DEVANAGARI_END = 0x0980
_NUKTA = "\u093c"
_DANDA = "\u0964"
_DOUBLE_DANDA = "\u0965"
_DEVANAGARI_ZERO = 0x0966
_DEVANAGARI_NINE = 0x096f

_APOSTROPHES = frozenset({"'", "\u2019", "\u02bc"})

# Punctuation that mean the same thing in an utterance as the ASCII form. The danda is a
# full stop in Hindi and Marathi, and a transcript will contain it as often as ".".
_PUNCTUATION = {
    _DANDA: ".", _DOUBLE_DANDA: ".", "\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"',
    "\u2013": "-", "\u2014": "-", "\u00a0": " ", "\u2009": " ", "\u202f": " ",
}

_COMBINING_CATEGORIES = frozenset({"Mn", "Mc", "Me"})


def is_combining(char: str) -> bool:
    """True for a mark that modifies the character before it (a matra, a nukta, an accent)."""
    return unicodedata.category(char) in _COMBINING_CATEGORIES


def is_devanagari(char: str) -> bool:
    return _DEVANAGARI_START <= ord(char) < _DEVANAGARI_END


def normalise(text: str) -> str:
    """Canonical form for comparison: NFC, no nukta, Devanagari digits as ASCII, Unicode punctuation.

    Case and spacing are preserved - the command handed back to the orchestrator is the user's
    own sentence and should read the way they said it.
    """
    if not text:
        return ""
    folded = unicodedata.normalize("NFC", text).replace(_NUKTA, "")
    folded = "".join(_PUNCTUATION.get(char, char) for char in folded)
    digits = "".join(
        str(ord(char) - _DEVANAGARI_ZERO) if _DEVANAGARI_ZERO <= ord(char) <= _DEVANAGARI_NINE else char
        for char in folded
    )
    return unicodedata.normalize("NFC", digits)


@dataclass(frozen=True)
class Token:
    """A word and where it sits in the original string, so a caller can cut around it."""

    text: str
    start: int
    end: int

    @property
    def lower(self) -> str:
        return self.text.casefold()


def words(text: str) -> list[Token]:
    """Split into words, keeping every combining mark attached to its letter.

    A word starts at a letter or digit and continues through letters, digits and combining
    marks. An apostrophe continues a word only when a letter follows it, so "don't" stays one
    token and a quoted 'word' does not gain a leading mark.
    """
    tokens: list[Token] = []
    start = -1
    for index, char in enumerate(text):
        if char.isalpha() or char.isdigit():
            if start < 0:
                start = index
        elif is_combining(char):
            # Continues the word in progress. A mark with no letter before it is not a word.
            continue
        elif char in _APOSTROPHES and start >= 0 and index + 1 < len(text) and text[index + 1].isalpha():
            continue
        elif start >= 0:
            tokens.append(Token(text[start:index], start, index))
            start = -1
    if start >= 0:
        tokens.append(Token(text[start:], start, len(text)))
    return tokens


def skeleton(word: str) -> str:
    """The consonants of a word, vowel signs and nukta removed.

    Devanagari spells a name many ways for the same sound - "ड्रैकुला", "ड्रेकुला",
    "डराकुला" - and which one comes back depends on the speaker and the model. The consonant
    frame is stable across all of them: "ड्रैकुला" and "dracula" both reduce to ड-र-क-ल.
    Latin input is returned unchanged and lower-cased, because sounding a Latin word out is
    what the existing spellings table already does.
    """
    if not word:
        return ""
    if not any(is_devanagari(char) for char in word):
        return word.casefold()
    kept = [char for char in word if is_devanagari(char) and not is_combining(char)]
    # An independent vowel (अ, इ, उ ...) is a letter with no consonant frame; a name's skeleton
    # should be consonants, so drop the vowels as well as the signs.
    return "".join(char for char in kept if char not in _DEVANAGARI_VOWELS)


# The independent vowels. Long enough to be worth a constant, and they are exactly the
# characters that would otherwise make two unrelated words share a skeleton.
_DEVANAGARI_VOWELS = frozenset(
    "अआइईउऊऋॠऌएऐओऔऍऑऎऒ"
)
