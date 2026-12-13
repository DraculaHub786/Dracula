"""Refuse any click, keystroke or hotkey aimed at Dracula's own window.

The plan's standing rule 5 is one sentence - "No approval by injected input into Dracula's own
cards" - and it is the rule that makes the approval card worth showing. If the assistant can click
its own Approve button, then a tool call the user never saw can approve the next one, and every
other check in the safety core is decoration.

The rule cannot be enforced in the card. A card that refuses to be clicked by the mouse API it is
itself using is a card that trusts the thing it is defending against. So the check lives here, at
the level of the input tools, and it is a *refusal*: `ui_click`, `ui_type` and `ui_hotkey` ask this
module first and raise when the answer is "that window is ours".

How a window is identified, and why in this order:

1. **By process, when we can.** A control's top-level window carries a `ProcessId`, and the answer
   is either our own pid or it is not. That comparison cannot be spoofed by a page title, a document
   name, or a window that styles itself to look like ours.
2. **By title, only when we cannot.** The macOS snapshot reports an application name and no pid.
   There the title is the only signal available, so it is used - and it is deliberately
   over-inclusive, matching our names as whole words anywhere in the title.

The asymmetry is the point. Rule 2 can only ever refuse too much: a person clicking a button in a
document called "dracula notes.pdf" is told no and can rename or move the window. Rule 1 cannot be
fooled. Neither can ever approve something, which is the direction that matters.

`refusal_reason` is pure - it takes a title and a pid and returns a reason string or None - so the
whole rule can be tested without a display, a window, or Windows.
"""

from __future__ import annotations

import os

from .text import normalise, words

# The names a window of ours may carry. Lower-case, and matched as whole words, so a profile called
# "Dracula" in Chrome is not the same thing as *our* window titled "Dracula".
SELF_NAMES: tuple[str, ...] = ("dracula", "jarvis")  # legacy-migration-shim


def names_for(assistant_name: str = "") -> tuple[str, ...]:
    """Return configured + built-in self window names for title fallback checks."""
    cleaned = [t.lower for t in words(normalise(assistant_name or ""))]
    return tuple(dict.fromkeys([*SELF_NAMES, *cleaned]))


def _tokens(text: str) -> set[str]:
    """The words in a title, using the project's Unicode tokeniser.

    Not `re.findall(r"\\w+")`: that treats every Devanagari matra as a boundary and splits ड्रैकुला
    into ड / र / क / ल, so a window titled in Hindi could never be recognised as ours. `text.words`
    exists for exactly this and is already the one tokeniser the wake word and the NLU packs share.
    """
    return {token.lower for token in words(normalise(text))}


def title_is_ours(title: str, names: tuple[str, ...] = SELF_NAMES) -> bool:
    """Whether a window title names us. Over-inclusive on purpose: a false yes costs a refusal."""
    if not title:
        return False
    return bool(_tokens(title) & set(names))


def refusal_reason(
    title: str,
    process_id: int | None,
    *,
    our_pid: int | None = None,
    names: tuple[str, ...] = SELF_NAMES,
) -> str | None:
    """Why input aimed at this window must be refused, or None when it may proceed.

    `process_id` of None means "the host could not tell us", which is not the same as "not ours".
    See the module docstring: the process rule is exact and decides outright when the pid is known;
    the title rule is the fallback for hosts that cannot report one.
    """
    if process_id is not None:
        mine = os.getpid() if our_pid is None else our_pid
        if process_id == mine:
            return (
                "That window belongs to Dracula itself. Dracula does not click or type into its own "
                "window — an approval is yours to give."
            )
        # A pid we can read is the strongest fact available, and it says this is not us. Trusting it
        # is what keeps the title rule from refusing a document that happens to be named after us.
        return None

    if not (title or "").strip():
        return (
            "Cannot identify the target window (missing process ID and title), so Dracula "
            "refuses injected input here."
        )
    if title_is_ours(title, names):
        return (
            "That looks like Dracula's own window. Dracula does not click or type into its own window "
            "— an approval is yours to give."
        )
    return None


def assert_not_self(
    title: str,
    process_id: int | None,
    *,
    our_pid: int | None = None,
    names: tuple[str, ...] = SELF_NAMES,
) -> None:
    """The exception-raising form the tools call. Kept separate so the reason stays a value."""
    reason = refusal_reason(title, process_id, our_pid=our_pid, names=names)
    if reason is not None:
        from dracula.tools.registry import ToolError

        raise ToolError(reason)
