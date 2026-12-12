"""Spoken numbers as integers, per language (T2.3).

A pack template asks for a slot of type ``number``; this module is what turns "पचास" or
"fifty" into ``50`` before the template is filled. Keeping it separate from the pack loader
means the number words can be corrected without touching the matching code, and the loader
stays a loader.

Only 0-100 is claimed. Hindi above that (एक सौ इक्कीस) needs compounding rules, and nothing
in the offered tool set takes a number above 100: volume is a percentage, a timer is minutes.
Claiming a range this module cannot actually parse would be worse than a narrower truth.
"""

from __future__ import annotations

from pathlib import Path

import yaml

from .. import text as textlib

# .../src/dracula/dracula/nlu/numbers.py -> parents[4] is the repository root.
PACKS_DIR = Path(__file__).resolve().parents[4] / "packs"

# English cardinals, 0-100. Written out rather than derived: English compounding ("fifty-three")
# is irregular enough that a formula gets more cases wrong than this list does.
_EN_WORDS: dict[int, str] = {
    0: "zero", 1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven",
    8: "eight", 9: "nine", 10: "ten", 11: "eleven", 12: "twelve", 13: "thirteen", 14: "fourteen",
    15: "fifteen", 16: "sixteen", 17: "seventeen", 18: "eighteen", 19: "nineteen", 20: "twenty",
    30: "thirty", 40: "forty", 50: "fifty", 60: "sixty", 70: "seventy", 80: "eighty", 90: "ninety",
    100: "hundred",
}

# A few alternates the recogniser returns for the same word.
_EN_ALTERNATES: dict[str, int] = {"oh": 0, "nought": 0, "a hundred": 100}


def _english_table() -> dict[str, int]:
    table = {word: value for value, word in _EN_WORDS.items()}
    for tens in range(20, 100, 10):
        for unit in range(1, 10):
            table[f"{_EN_WORDS[tens]}-{_EN_WORDS[unit]}"] = tens + unit
            table[f"{_EN_WORDS[tens]} {_EN_WORDS[unit]}"] = tens + unit
    table.update(_EN_ALTERNATES)
    return table


def _hindi_table(path: Path = PACKS_DIR / "numbers_hi.yaml") -> dict[str, int]:
    """Every spelling in the data file, normalised the same way a transcript is."""
    if not path.exists():
        return {}
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    table: dict[str, int] = {}
    for value, spellings in (raw.get("numbers") or {}).items():
        for spelling in spellings or []:
            table[textlib.normalise(str(spelling)).casefold()] = int(value)
    return table


_EN_TABLE = _english_table()
_HI_TABLE: dict[str, int] | None = None


def _hindi() -> dict[str, int]:
    global _HI_TABLE
    if _HI_TABLE is None:
        _HI_TABLE = _hindi_table()
    return _HI_TABLE


def table(language: str) -> dict[str, int]:
    """The word-to-value table for a language. English is the fallback for anything unsupported."""
    return _hindi() if language in ("hi", "mr", "bho") else _EN_TABLE


def parse(word: str, language: str = "en") -> int | None:
    """One spoken or written number as an integer, or None if it is not a number.

    ASCII digits are accepted in every language, because a transcript of "volume 50" is
    usually returned as digits regardless of the language the speaker used.
    """
    token = textlib.normalise(word).strip().casefold()
    if not token:
        return None
    if token.isdigit():
        value = int(token)
        return value if 0 <= value <= 100 else None
    return table(language).get(token)


def resolve_tokens(tokens: list[str], language: str = "en") -> tuple[list[int], list[str]]:
    """Split a phrase into the numbers it contains and the words that are not numbers.

    Order is preserved within each list. A pack uses the numbers for its ``number`` slots and
    the leftover words for its ``query`` slots, which is how "volume fifty percent" ends up
    with ``50`` and the word ``percent`` discarded rather than passed as a search term.
    """
    numbers: list[int] = []
    leftovers: list[str] = []
    for token in tokens:
        value = parse(token, language)
        if value is None:
            leftovers.append(token)
        else:
            numbers.append(value)
    return numbers, leftovers
