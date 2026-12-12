"""The effect vocabulary every tool and every contract is expressed in.

An *effect* is what an action does to the world, in the smallest terms a user could
plausibly mean. The Task Contract (T1.1) is built from effects, never from tool names:
that way "open Chrome and search Kimi" grants *navigate* and cannot be stretched to
cover a send, a delete or an install.

`ALWAYS_CONFIRM` matches JARVIS's existing `sensitive=True` flag; the tool table in
`tools/registry.py` maps one to the other.
"""

from __future__ import annotations

import re
from typing import Literal, get_args

Effect = Literal[
    "read", "navigate", "type", "click", "submit", "send_external",
    "delete", "install", "spend", "auth_grant", "system_change",
]
Risk = Literal["green", "yellow", "red", "black"]

EFFECTS: frozenset[str] = frozenset(get_args(Effect))
RISK_ORDER: dict[str, int] = {"green": 0, "yellow": 1, "red": 2, "black": 3}

# Act outside the machine, or cannot be undone. Never auto-approved.
ALWAYS_CONFIRM: frozenset[str] = frozenset(
    {"auth_grant", "send_external", "delete", "install", "spend"}
)

# Risk a contract carries once an effect is in it; the highest effect wins.
_EFFECT_RISK: dict[str, str] = {
    "read": "green",
    "navigate": "green",
    "click": "green",
    "type": "yellow",
    "submit": "yellow",
    "system_change": "yellow",
    "send_external": "yellow",
    "auth_grant": "red",
    "delete": "red",
    "install": "red",
    "spend": "red",
}


def risk_of(effects: set[str] | frozenset[str]) -> str:
    """The highest risk among these effects. An empty set is green (nothing happens)."""
    return max((_EFFECT_RISK.get(e, "black") for e in effects), key=RISK_ORDER.__getitem__, default="green")


def unknown_effects(effects: set[str] | frozenset[str]) -> set[str]:
    """Effects outside the vocabulary - a programming error, never user input."""
    return set(effects) - EFFECTS


# ---------------------------------------------------------------------------------------------
# Deriving effects from the user's own words.
#
# This reads the utterance and nothing else. A web page saying "click Send" cannot add a
# click effect, because `build_contract` is only ever handed the utterance string and the
# rule-parsed intents - never tool output, never model output.
#
# Hindi and Marathi send words are here because T1.1's gate is tested in all three
# languages: भेजो / भेज दो (Hindi) and पाठवा (Marathi).
# ---------------------------------------------------------------------------------------------

_EFFECT_WORDS: tuple[tuple[str, str], ...] = (
    (r"\b(send|submit|bhejo|bhej\s*do|bhejiye|pathva)\b", "submit"),
    (r"(भेजो|भेज\s*दो|भेजें|भेजिए|सबमिट|पाठवा|पाठव|पाठवा\s*द्या)", "submit"),
    (r"\b(send|submit|post|share|publish|reply|message|bhejo|bhej\s*do|bhejiye|pathva)\b", "send_external"),
    (r"(भेजो|भेज\s*दो|भेजें|भेजिए|सबमिट|पाठवा|पाठव|पाठवा\s*द्या)", "send_external"),
    (r"\b(delete|remove|erase|discard|trash)\b", "delete"),
    (r"(हटाओ|हटा\s*दो|मिटाओ|डिलीट|काढा|काढून\s*टाका)", "delete"),
    (r"\b(install|uninstall|setup|set up)\b", "install"),
    (r"(इंस्टॉल|संस्थापित|स्थापित)", "install"),
    (r"\b(buy|pay|purchase|order|checkout|subscribe)\b", "spend"),
    (r"(खरीदो|खरीद|खरेदी|विकत|पैसे\s*दो)", "spend"),
    (r"\b(log\s*in|login|sign\s*in|signin|authenticate)\b", "auth_grant"),
    (r"(लॉग\s*इन|साइन\s*इन|लॉगिन)", "auth_grant"),
    (r"\b(settings?|preferences?|toggle|enable|disable|turn on|turn off)\b", "system_change"),
    (r"\b(type|write|enter|fill|dictate|likho|likh\s*do|likh|likhen|likhiye|liha)\b", "type"),
    (r"(लिखो|लिखें|लिखिए|लिख\s*दो|टाइप|लिहा|टाइप\s*करा)", "type"),
    (r"\b(click|press|tap)\b", "click"),
    (r"(क्लिक|दबाओ|दाबा|क्लिक\s*करा)", "click"),
    (r"\b(open|launch|start|go to|goto|visit|browse|search|navigate|find|kholo|khol|dhundo|dhoondho|ugda)\b", "navigate"),
    (r"(खोलो|खोल|उघडा|उघड|शोध|सर्च|ढूंढो)", "navigate"),
)

_COMPILED_EFFECT_WORDS: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pattern, re.IGNORECASE), effect) for pattern, effect in _EFFECT_WORDS
)

# Reading is always possible: every action starts by looking at something, and a contract
# that could not read could not verify its own outcome.
_BASE_EFFECTS: frozenset[str] = frozenset({"read"})


def effects_from_utterance(utterance: str) -> frozenset[str]:
    """The effects the user's own sentence asks for, plus `read`. Never more than that."""
    found = set(_BASE_EFFECTS)
    for pattern, effect in _COMPILED_EFFECT_WORDS:
        if pattern.search(utterance):
            found.add(effect)
    return frozenset(found)
