"""Errors shared by the tool layer and the operating-system layer."""

from __future__ import annotations


class ToolError(Exception):
    """A tool failed or refused. The message is safe to show the user and the model."""


class NeedsUser(ToolError):
    """A refusal that is not a failure: the step is one only a person may take.

    `browser_type` raises this for a password, a one-time code or a card number. The orchestrator
    turns it into the `handoff` state (T4.1), which is the difference between "I could not do that"
    - an error, shown briefly and then forgotten - and "you have to do that" - a state that stays
    until the person acts. Conflating them would make the orb show a fault every time the assistant
    correctly declined to type someone's password.

    It subclasses ToolError so every existing `except ToolError` keeps working; the distinction is
    additive, and a caller that has not been taught about handoffs treats it as an ordinary refusal.
    """
