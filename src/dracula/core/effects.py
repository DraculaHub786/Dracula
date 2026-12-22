"""The effect vocabulary every tool and every contract is expressed in.

An *effect* is what an action does to the world, in the smallest terms a user could
plausibly mean. The Task Contract (T1.1) is built from effects, never from tool names:
that way "open Chrome and search Kimi" grants *navigate* and cannot be stretched to
cover a send, a delete or an install.

`ALWAYS_CONFIRM` matches the legacy `sensitive=True` flag; the tool table in
`tools/registry.py` maps one to the other.
"""

from __future__ import annotations

import re
from typing import Literal, get_args

from .text import normalise

Effect = Literal[
    "read", "navigate", "type", "click", "submit", "send_external",
    "delete", "install", "spend", "auth_grant", "system_change",
    "disrupt",  # interrupts the machine, the network or a running program: power, Wi-Fi, Bluetooth
]
Risk = Literal["green", "yellow", "red", "black"]

EFFECTS: frozenset[str] = frozenset(get_args(Effect))
RISK_ORDER: dict[str, int] = {"green": 0, "yellow": 1, "red": 2, "black": 3}

# Act outside the machine, or cannot be undone. Never auto-approved.
ALWAYS_CONFIRM: frozenset[str] = frozenset(
    {"auth_grant", "send_external", "delete", "install", "spend", "disrupt"}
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
    "disrupt": "red",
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
    (
        (
            r"\b(settings?|preferences?|toggle|enable|disable|turn on|turn off|turn it up|turn it down|"
            + r"volume|mute|unmute|silence|louder|quieter|softer|play|pause|unpause|resume|next|previous|skip|"
            + r"last song|go back a track|stop music|stop playback|stop playing|lock|timer|countdown|note|screenshot|capture|"
            + r"reminder|reminders|remind|alarm|calendar|event|schedule|draft|cancel|"
            + r"rename|move|paste|create|make|new|organi[sz]e|sort|save|brightness|brighter|dimmer|dim|"
            + r"wifi|wi-fi|bluetooth|yaad\s*dilao|folder|"
            + r"close|minimize|minimise|maximize|maximise|restore|copy|clipboard|"
            + r"badhao|badha\s*do|kam\s*karo|chalao|chala\s*do|shuru\s*karo|roko|rok\s*do|band\s*karo)\b"
        ),
        "system_change",
    ),
    (
        (
            r"(आवाज|वाल्यूम|वॉल्यूम|म्यूट|अनम्यूट|जोर\s*करो|बढाओ|बढा\s*दो|तेज\s*करो|धीमी\s*करो|"
            + r"कम\s*करो|कम\s*कर\s*दो|बंद\s*करो|बंद\s*कर\s*दो|चलाओ|शुरू\s*करो|रोको|रोक\s*दो|"
            + r"अगला|पिछला|लाक|लॉक|कापी|कॉपी|क्लिपबोर्ड|टाइमर|नोट|स्क्रीनशॉट|कैप्चर|लगाओ|फोटो\s*लो|"
            + r"रिमाइंडर|अलार्म|कैलेंडर|ड्राफ्ट|रद्द|याद\s*दिला|बनाओ|बना\s*दो|नाम\s*बदल|सेव|band\s*karo)"
        ),
        "system_change",
    ),
    (
        (
            r"\b(type|write|enter|fill|dictate|execute|ipconfig|netstat|tracert|nslookup|arp|"
            r"(?:do|run|perform)\s+(?:the\s+|a\s+)?(?:commands?|comands?|network\s+scan|scan|ping|tracert|ipconfig|netstat)|"
            r"likho|likh\s*do|likh|likhen|likhiye|liha)\b"
        ),
        "type",
    ),
    (r"(लिखो|लिखें|लिखिए|लिख\s*दो|टाइप|लिहा|टाइप\s*करा)", "type"),
    (r"\b(?:click|press|tap)\b|\bplay\s+(?!music\b|pause\b)[a-z0-9]", "click"),
    (r"(क्लिक|दबाओ|दाबा|क्लिक\s*करा|स्क्रॉल)", "click"),
    (r"\b(?:scroll|select|choose|drag|hover|tick|double[- ]?click|right[- ]?click)\b", "click"),
    (r"\b(?:run|execute|show|display|view|list|check)\b", "navigate"),
    (
        (
            r"\b(open|launch|start|go to|goto|visit|browse|search|navigate|find|focus|switch|"
            + r"kholo|khol|dhundo|dhoondho|ugda|par\s*jao)\b"
        ),
        "navigate",
    ),
    (r"\bplay\s+(?!music\b|pause\b)[a-z0-9]", "navigate"),
    (r"(खोलो|खोल|चालू\s*करो|उघडा|उघड|शोध|सर्च|ढूंढो|स्विच|पर\s*जाओ|पर\s*आओ)", "navigate"),
)

_COMPILED_EFFECT_WORDS: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pattern, re.IGNORECASE), effect) for pattern, effect in _EFFECT_WORDS
)

# Reading is always possible: every action starts by looking at something, and a contract
# that could not read could not verify its own outcome.
_BASE_EFFECTS: frozenset[str] = frozenset({"read"})


def effects_from_utterance(utterance: str) -> frozenset[str]:
    """The effects the user's own sentence asks for, plus `read`. Never more than that."""
    text = normalise(utterance)
    found = set(_BASE_EFFECTS)
    for pattern, effect in _COMPILED_EFFECT_WORDS:
        if pattern.search(text):
            found.add(effect)
    return frozenset(found)
