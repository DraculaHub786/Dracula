"""T8.4: system-wide verbatim dictation (with Devanagari clipboard paste) and password-safe ReadAloud."""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from ..text import normalise

_SPOKEN_PUNCTUATION: tuple[tuple[str, str], ...] = (
    (r"\bquestion mark\b", "?"),
    (r"\bexclamation mark\b", "!"),
    (r"\b(full stop|period)\b", "."),
    (r"\bcomma\b", ","),
    (r"\bnew line\b", "\n"),
    (r"पूर्ण\s*विराम", "।"),
    (r"प्रश्न\s*चिह्न", "?"),
)
_DELETE_LAST_SENTENCE = frozenset({"delete last sentence", "पिछला वाक्य हटाओ", "अंतिम वाक्य हटाओ"})
_SELECT_THAT = frozenset({"select that", "select last", "उसे चुनो", "उसको सेलेक्ट करो"})


def apply_spoken_punctuation(text: str) -> str:
    out = text
    for pattern, mark in _SPOKEN_PUNCTUATION:
        out = re.sub(rf"\s*{pattern}\s*", f"{mark} " if mark != "\n" else "\n", out, flags=re.IGNORECASE)
    return re.sub(r"[ \t]+([.,!?।])", r"\1", out).strip()


def delete_last_sentence(buffer: str) -> str:
    stripped = buffer.rstrip()
    if not stripped:
        return ""
    parts = re.split(r"(?<=[.!?।])\s+", stripped)
    if len(parts) <= 1:
        return ""
    return " ".join(parts[:-1]).strip()


class SystemDictation:
    """Handles verbatim dictation, spoken punctuation, sentence deletion, and non-Latin clipboard paste."""

    def __init__(
        self,
        *,
        type_ascii: Callable[[str], None],
        paste_text: Callable[[str], None],
        get_clipboard: Callable[[], str | None],
        set_clipboard: Callable[[str], None],
        select_last: Callable[[int], None] | None = None,
        backspace: Callable[[int], None] | None = None,
    ) -> None:
        self.type_ascii = type_ascii
        self.paste_text = paste_text
        self.get_clipboard = get_clipboard
        self.set_clipboard = set_clipboard
        self.select_last = select_last
        self.backspace = backspace
        self.history: list[str] = []

    def _emit_text(self, text: str) -> None:
        if not text:
            return
        if text.isascii():
            self.type_ascii(text)
            return
        # Non-Latin (e.g. Devanagari) must use clipboard paste, preserving the user's clipboard.
        previous = self.get_clipboard()
        try:
            self.set_clipboard(text)
            self.paste_text(text)
        finally:
            if previous is not None:
                self.set_clipboard(previous)

    def handle(self, utterance: str) -> dict[str, Any]:
        norm = normalise(utterance or "").strip().casefold().strip(".!?")
        if norm in _SELECT_THAT:
            last = self.history[-1] if self.history else ""
            if last and self.select_last:
                self.select_last(len(last))
            return {"action": "select_that", "length": len(last)}
        if norm in _DELETE_LAST_SENTENCE:
            last = self.history.pop() if self.history else ""
            if last and self.backspace:
                self.backspace(len(last))
            return {"action": "delete_last_sentence", "removed": last}

        rendered = apply_spoken_punctuation(utterance)
        self._emit_text(rendered)
        if rendered:
            self.history.append(rendered)
        return {"action": "dictated", "text": rendered, "used_clipboard": not rendered.isascii()}


def extract_readable_text(snapshot: dict[str, Any]) -> str:
    """Collect readable text from a UI/browser snapshot while strictly skipping password fields."""
    chunks: list[str] = []
    title = str(snapshot.get("window") or snapshot.get("title") or "").strip()
    if title:
        chunks.append(title)
    for line in snapshot.get("visible_text") or []:
        clean = str(line or "").strip()
        if clean:
            chunks.append(clean)
    for item in snapshot.get("elements") or snapshot.get("nodes") or []:
        if item.get("password_field") or item.get("forbidden"):
            continue
        if str(item.get("type") or "").lower() == "password" or str(item.get("kind") or "").lower() in ("password", "secret", "payment"):
            continue
        name = str(item.get("name") or "").strip()
        val = str(item.get("value") or "").strip()
        if name and val:
            chunks.append(f"{name}: {val}")
        elif name:
            chunks.append(name)
        elif val:
            chunks.append(val)
    return ". ".join(chunks)


def read_aloud(snapshot: dict[str, Any], speak: Callable[[str], None]) -> str:
    """Read safe non-password screen content aloud."""
    text = extract_readable_text(snapshot)
    if text:
        speak(text)
    return text
