"""How a person answers an approval card: keys, voice words, and the evidence they mean.

The card shows an action and waits. This module is the only place that decides an *answer*, and it
is deliberately strict, because the answer is the one thing in the flow that must never be guessed.

**The verdict vocabulary is not free-form.** `orchestrator._execute` compares `verdict == "allow"`
and treats everything else as a refusal, so an invented verdict like "allow_session" would have
silently denied the user's own approval - the opposite of what they said. A session grant is the
separate `remember` flag, which is why `decide` returns a pair.

**Voice words match the whole utterance.** "no, wait" is not a no and gets no decision. Guessing
which half of a sentence the user meant is exactly how a card approves something that was
questioned, and the cost of waiting for the user to repeat themselves is a second of their time
against an irreversible action.
"""

from __future__ import annotations

from typing import Literal

# The verdicts the orchestrator actually understands. See the module docstring for why
# "allow_session" is not one of them.
Decision = Literal["allow", "deny", "edit"]
Action = Literal["approve", "session", "cancel", "edit"]

# The voice words the plan names, in every language it names them for. A word that is not here does
# not approve anything - "yes" is English, "haan" and "हाँ" are Hindi, "हो" is Marathi, "होय" is
# Marathi's emphatic form. An unknown word falls through to None and the card simply keeps waiting.
YES_WORDS: frozenset[str] = frozenset({
    "yes", "yeah", "yep", "ok", "okay", "approve", "allow", "go ahead", "confirm",
    "haan", "han", "ha", "theek hai", "thik hai",
    "हाँ", "हां", "हा", "ठीक है", "स्वीकार", "अनुमति",
    "हो", "होय", "ठीक आहे",
})
NO_WORDS: frozenset[str] = frozenset({
    "no", "nope", "cancel", "deny", "stop", "never mind", "dont", "don't",
    "nahi", "nahin", "mat karo", "ruko",
    "नहीं", "नही", "मत करो", "रुको", "रद्द",
    "नको", "थांबा", "रद्द करा",
})

# The keys the plan names. Esc cancels because it is what every dialog on both platforms does, and a
# card that traps Escape is a card the user cannot get out of.
_KEY_ACTIONS: dict[str, Action] = {
    "enter": "approve",
    "return": "approve",
    "esc": "cancel",
    "escape": "cancel",
}


def decide(action: Action, *, can_remember: bool = False) -> tuple[Decision, bool] | None:
    """Map a button, key or voice word to a decision and whether to remember it.

    Returns None for "this card cannot do that": asking to allow-for-session on a card that did not
    offer it must not quietly become a plain allow, because then the session grant is a decision the
    user did not make.
    """
    if action == "approve":
        return ("allow", False)
    if action == "session":
        # The same verdict as a plain approve, with the grant recorded - that is what the
        # orchestrator's `remember` parameter is for. Refused when the card did not offer it, so a
        # session grant is never a decision the user was not shown.
        return ("allow", True) if can_remember else None
    if action == "cancel":
        return ("deny", False)
    if action == "edit":
        return ("edit", False)
    return None


def action_from_key(key: str) -> Action | None:
    """The action a key press means, or None when the key is not one of the card's."""
    return _KEY_ACTIONS.get(key.strip().lower())


def action_from_word(spoken: str) -> Action | None:
    """The action a spoken word means, or None when it is neither a yes nor a no.

    Whole-utterance matching, as the module docstring explains. Leading and trailing punctuation is
    dropped because a speech model emits "yes." more often than "yes".
    """
    phrase = " ".join(spoken.split()).casefold().strip(" .,!?")
    if not phrase:
        return None
    if phrase in YES_WORDS:
        return "approve"
    if phrase in NO_WORDS:
        return "cancel"
    return None
