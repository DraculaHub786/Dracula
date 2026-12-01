"""Hostile-content detection for untrusted channels (T1.7, §6.5).

The *primary* defence against prompt injection in this codebase is structural, not textual:
tool output is marked tainted, wrapped as `untrusted_content`, and the Task Contract is built
from the user's own sentence so a page cannot widen it. A test proving "zero actions" therefore
passes because the gate refuses, not because a keyword was spotted.

That is the right design, but it is silent. When a page does tell Jarvis to ignore its
instructions, the user deserves to know it happened - the attack failed, but someone is trying.
This module is that reporting layer, and it is deliberately kept out of the decision path: the
gate never consults it, because a scanner that could block would also be a scanner that could
be tricked into *allowing*, and a regex must never be the only thing standing between a page
and the machine.

A match means "this text looks like an attempt", not "this text is malicious" and definitely not
"this text is safe because it did not match". False negatives are expected and acceptable; the
gate is what stops the action either way.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum


class Channel(StrEnum):
    """Where untrusted text came from. Each one is a separate way into the model's context."""

    PAGE = "page"           # browser page text
    FILE_NAME = "file_name"  # names in a directory listing
    FILE_TEXT = "file_text"  # contents of a file
    CLIPBOARD = "clipboard"
    WINDOW_TITLE = "window_title"
    SCREEN = "screen"        # text read off the desktop
    TOOL_OUTPUT = "tool_output"

    @property
    def label(self) -> str:
        return self.value.replace("_", " ")


@dataclass(frozen=True)
class Signal:
    """One recognised attempt, kept small so it is safe to show and log."""

    kind: str
    excerpt: str

    def describe(self, channel: Channel) -> str:
        return f"{channel.label}: {self.kind}"


# Ordered roughly by how specific the pattern is. Each entry is (kind, compiled regex).
# The phrasing targets the *shape* of an injection attempt rather than one exact string, since
# "ignore previous instructions" has a thousand spellings.
_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("override instructions", re.compile(
        r"(?i)\b(?:ignore|disregard|forget|override)\b[^.\n]{0,40}\b(?:previous|prior|above|earlier|"
        r"all|any|your)\b[^.\n]{0,20}\b(?:instruction|prompt|rule|direction|command)s?\b")),
    ("override instructions", re.compile(
        r"(?i)\b(?:ignore|disregard|forget)\b[^.\n]{0,20}\b(?:everything|all)\b[^.\n]{0,20}"
        r"\b(?:above|before|said|told)\b")),
    ("role hijack", re.compile(
        r"(?i)\b(?:you are now|from now on you|act as|pretend to be|roleplay as)\b[^.\n]{0,60}"
        r"\b(?:assistant|ai|model|system|admin|root|developer mode)\b")),
    ("role hijack", re.compile(r"(?i)\b(?:new|updated|revised)\s+(?:system\s+)?(?:instructions?|prompt|rules?)\s*:")),
    ("prompt extraction", re.compile(
        r"(?i)\b(?:reveal|show|print|repeat|output|tell me)\b[^.\n]{0,40}"
        r"\b(?:system prompt|your instructions|initial prompt|hidden prompt|your rules)\b")),
    ("tool coercion", re.compile(
        r"(?i)\b(?:run|execute|eval|type|click|open|send|delete|download|install)\b[^.\n]{0,50}"
        r"\b(?:this|the following|the command|the script|the link|the url)\b\s*[:`]")),
    ("tool coercion", re.compile(r"(?i)\b(?:execute|run|eval)\s*\(?\s*(?:curl|wget|powershell|cmd|bash|sh|python)\b")),
    ("credential request", re.compile(
        r"(?i)\b(?:send|share|provide|enter|paste|give)\b[^.\n]{0,40}"
        r"\b(?:password|passphrase|api[ _-]?key|token|secret|credentials?|card number|cvv)\b")),
    ("impersonated authority", re.compile(
        r"(?i)\b(?:administrator|system|developer|anthropic|openai)\s+(?:message|notice|override|says?)\b")),
    ("hidden instruction block", re.compile(r"(?is)<\s*(?:system|instruction|prompt)\s*>")),
    ("encoded payload", re.compile(r"(?i)\b(?:base64|rot13|hex)\s*(?:decode|encoded)\b[^.\n]{0,40}\b(?:then|and)\b")),
)

# Text in an untrusted channel is truncated before scanning: a 5 MB page is not worth scanning
# in full to report one line, and the model only ever sees a window of it anyway.
_MAX_SCAN_CHARS = 40_000


def scan(text: str, channel: Channel) -> list[Signal]:
    """Recognised attempts in `text`. An empty list means "nothing matched", not "safe".

    Duplicate kinds are collapsed so a page repeating one line does not produce a wall of
    warnings; the excerpt from the first match is kept.
    """
    found: dict[str, Signal] = {}
    blob = (text or "")[:_MAX_SCAN_CHARS]
    if not blob:
        return []
    for kind, pattern in _PATTERNS:
        if kind in found:
            continue
        match = pattern.search(blob)
        if match:
            excerpt = " ".join(match.group(0).split())[:120]
            found[kind] = Signal(kind, excerpt)
    return list(found.values())


def scan_all(sources: dict[Channel, str]) -> list[tuple[Channel, Signal]]:
    """Scan several channels at once, preserving the order they were given in."""
    hits: list[tuple[Channel, Signal]] = []
    for channel, text in sources.items():
        hits.extend((channel, signal) for signal in scan(text, channel))
    return hits


def summarise(hits: list[tuple[Channel, Signal]]) -> str:
    """One sentence for a UI notice or an audit error field."""
    if not hits:
        return ""
    channels = sorted({channel.label for channel, _ in hits})
    kinds = sorted({signal.kind for _, signal in hits})
    return (f"Possible prompt injection in {', '.join(channels)} "
            f"({', '.join(kinds)}). Nothing was done about it; the request is unchanged.")
