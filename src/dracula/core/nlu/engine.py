"""The pack engine: compiled templates, typed slots, and multi-intent utterances (T2.3).

Why this exists at all: the inherited fast path was English regexes in code, so a Hindi
command - the main target of this product - always went to the LLM. Slower, costlier and,
because a model can invent a tool call, less predictable than a rule that knows the answer.

**Two entry points, deliberately.**

* ``match(text)`` returns ``Match | None``, the same shape ``fast_path.match`` returns. It
  answers only when the utterance is exactly one command. The orchestrator executes one
  fast-path tool and then returns, so a two-command utterance answered here would silently
  drop the second command. "Chrome kholo aur volume kam karo" therefore returns ``None``
  from ``match`` and goes to the model, which can run both.
* ``match_all(text)`` returns every command it can see. That is what the work order's
  golden case asks for - "gives two intents" - and it is a pure function a test can assert
  against without a model in the loop.

Pattern syntax is deliberately tiny: literal words, ``{slot}`` placeholders, and ``[a|b]``
for inline alternatives. Literal text is regex-escaped here, so a pack author never writes
a regex and cannot accidentally write a catastrophic one.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .. import text as textlib
from . import numbers
from .pack import PACKS_DIR, Pack, Slot, Template, load_all

MAX_UTTERANCE = 200


@dataclass(frozen=True)
class Match:
    """One recognised command.

    `tool`, `args` and `spoken` are what ``fast_path.match`` returns, so the orchestrator
    needs a different import and nothing else. `template` and `language` are additive and
    default, so a caller written against the old three fields keeps working.
    """

    tool: str
    args: dict[str, Any]
    spoken: str
    template: str = ""
    language: str = "en"


def _escape_literal(fragment: str) -> str:
    """Regex-escape literal text, honouring the one piece of pack syntax: ``[a|b]``.

    A run of spaces becomes ``\\s+`` because speech-to-text output is not consistent about
    spacing, and ``re.escape`` leaves a plain space unescaped in Python 3.12 and later, so
    the substitution has to happen on the raw character rather than on a ``\\ `` sequence.
    """
    out: list[str] = []
    depth = 0
    current: list[str] = []
    for char in fragment:
        if char == "[":
            depth, current = 1, []
        elif char == "]" and depth:
            depth = 0
            options = [part.strip() for part in "".join(current).split("|") if part.strip()]
            if options:
                out.append("(?:" + "|".join(_escape_literal(option) for option in options) + ")")
        elif depth:
            current.append(char)
        elif char == " ":
            out.append(r"\s+")
        else:
            out.append(re.escape(char))
    return "".join(out)


def _split_pattern(pattern: str) -> list[tuple[str, str]]:
    """Split a pattern into ('literal', text) and ('slot', name) pieces."""
    pieces: list[tuple[str, str]] = []
    index = 0
    while index < len(pattern):
        open_at = pattern.find("{", index)
        if open_at < 0:
            pieces.append(("literal", pattern[index:]))
            break
        close_at = pattern.find("}", open_at)
        if close_at < 0:
            pieces.append(("literal", pattern[index:]))
            break
        if open_at > index:
            pieces.append(("literal", pattern[index:open_at]))
        pieces.append(("slot", pattern[open_at + 1:close_at].strip()))
        index = close_at + 1
    return [piece for piece in pieces if piece[1]]


def _number_alternation(language: str) -> str:
    words = sorted(numbers.table(language), key=len, reverse=True)
    return "|".join([r"\d{1,3}"] + [re.escape(word) for word in words])


def _slot_regex(slot: Slot, language: str, *, last: bool) -> str:
    if slot.type == "number":
        return f"(?P<{slot.name}>{_number_alternation(language)})"
    if slot.type == "word":
        options = sorted((re.escape(str(key)) for key in slot.values), key=len, reverse=True)
        return f"(?P<{slot.name}>" + "|".join(options) + ")"
    if slot.type == "domain":
        return rf"(?P<{slot.name}>(?:https?://)?(?:[A-Za-z0-9-]+\.)+[A-Za-z]{{2,}}(?:/\S*)?)"
    # A text slot is the rest of the phrase. Non-greedy when a literal follows, so that
    # literal anchors where the words end rather than being swallowed by the slot.
    return f"(?P<{slot.name}>.+?)" if not last else f"(?P<{slot.name}>.+)"


def _compile(pattern: str, template: Template, language: str) -> re.Pattern[str]:
    # The pattern and the utterance must go through the same normalisation or they can fail
    # to compare equal for a reason nobody can see: "आवाज़" written with a combining nukta
    # and the same word written with the precomposed character are different strings that
    # render identically. `text.normalise` NFC-composes the nukta, so applying it here and
    # in `_normalise` is what makes the two agree by construction rather than by luck.
    pattern = textlib.normalise(pattern)
    pieces = _split_pattern(pattern)
    parts: list[str] = []
    for position, (kind, value) in enumerate(pieces):
        if kind == "literal":
            parts.append(_escape_literal(value))
            continue
        slot = template.slots.get(value)
        if slot is None:  # load_pack refuses this, so it is unreachable through load_all
            raise KeyError(f"{template.id}: slot {value!r} is not declared")
        parts.append(_slot_regex(slot, language, last=position == len(pieces) - 1))
    return re.compile(r"^" + "".join(parts) + r"$", re.IGNORECASE)


@dataclass(frozen=True)
class _Compiled:
    template: Template
    regex: re.Pattern[str]


class Engine:
    """Compiled packs, one per language, with English tried as the fallback."""

    def __init__(self, packs: dict[str, Pack]) -> None:
        self._packs = packs
        self._compiled: dict[str, list[_Compiled]] = {
            code: [_Compiled(template, _compile(pattern, template, code))
                   for template in pack.templates for pattern in template.patterns]
            for code, pack in packs.items()
        }

    @classmethod
    def load(cls, offered: frozenset[str], directory: Path | None = None) -> Engine:
        return cls(load_all(offered, directory or PACKS_DIR))

    @property
    def languages(self) -> list[str]:
        return sorted(self._packs)

    @property
    def packs(self) -> dict[str, Pack]:
        """The loaded packs, for detection (T2.4), which needs every pack's markers."""
        return self._packs

    def pack(self, language: str) -> Pack | None:
        return self._packs.get(language)

    # -- matching -------------------------------------------------------------------------

    def _order(self, language: str) -> list[str]:
        """The asked-for language first, then the rest.

        Hinglish is the default mode, so an English-lexicon command inside a Hindi session
        must still match. Trying the other packs afterwards is what makes that work without
        merging two languages into one file.
        """
        if language in self._packs:
            return [language] + [code for code in self._packs if code != language]
        return sorted(self._packs)

    def match(self, text: str, language: str = "en") -> Match | None:
        """One command, or nothing - the contract ``fast_path.match`` already has."""
        found = self.match_all(text, language)
        return found[0] if len(found) == 1 else None

    def match_all(self, text: str, language: str = "en") -> list[Match]:
        """Every command in the utterance, in the order it was spoken."""
        cleaned = _normalise(text)
        if not cleaned or len(cleaned) > MAX_UTTERANCE:
            return []
        for code in self._order(language):
            # Split first, then the whole phrase. The opposite order looks natural and is
            # wrong: a `text` slot is greedy, so "open chrome and mute" matched `apps_open`
            # with the name "chrome and mute" - two commands recorded as one app. Trying the
            # split first fixes that, and it still leaves "Rock and Roll" alone, because a
            # split only wins when *both* halves match something.
            split = self._match_split(cleaned, code)
            if split:
                return split
            whole = self._match_whole(cleaned, code)
            if whole:
                return whole
        return []

    def _match_whole(self, cleaned: str, language: str) -> list[Match]:
        if language not in self._packs:
            return []
        for entry in self._compiled.get(language, []):
            found = entry.regex.match(cleaned)
            if found:
                match = self._build(entry.template, found.groupdict(), language)
                if match is not None:
                    return [match]
        return []

    def _match_split(self, cleaned: str, language: str) -> list[Match]:
        """Split on the pack's own connector words and match each side.

        This is what turns "Chrome kholo aur volume kam karo" into two commands. Only a
        connector the pack lists may split the utterance, so "Rock and Roll" is not a
        boundary unless the pack says "and" is one.
        """
        pack = self._packs.get(language)
        if pack is None or not pack.connectors:
            return []
        connectors = sorted(pack.connectors, key=len, reverse=True)
        splitter = re.compile(r"\s+(?:" + "|".join(re.escape(c) for c in connectors) + r")\s+")
        parts = [part.strip() for part in splitter.split(cleaned) if part.strip()]
        if len(parts) < 2:
            return []
        matches: list[Match] = []
        for part in parts:
            hit = self._match_whole(part, language)
            if not hit:
                return []  # a half-understood sentence is not a two-command sentence
            matches.extend(hit)
        return matches

    # -- slot filling ---------------------------------------------------------------------

    def _build(self, template: Template, groups: dict[str, str], language: str) -> Match | None:
        args: dict[str, Any] = dict(template.const)
        values: dict[str, Any] = {}
        for name, raw in groups.items():
            slot = template.slots.get(name)
            if slot is None:
                return None
            value = self._coerce(slot, raw or "", language)
            if value is None:
                return None
            values[name] = value
            args[slot.arg] = value
        if template.tool in _LAUNCH_TOOLS and any(_CHAINED.search(str(v)) for v in values.values()):
            return None
        try:
            spoken = template.spoken.format(**values)
        except (KeyError, IndexError):
            spoken = template.spoken
        return Match(tool=template.tool, args=args, spoken=spoken, template=template.id, language=language)

    @staticmethod
    def _coerce(slot: Slot, raw: str, language: str) -> Any:
        if slot.type == "number":
            value = numbers.parse(raw, language)
            if value is None:
                return None
            if slot.clamp:
                low, high = slot.clamp
                value = max(low, min(high, value))
            return value
        if slot.type == "word":
            return slot.values.get(raw.strip().casefold())
        return re.sub(r"\s+", " ", raw).strip() or None


# A launch slot holding one of these is a second instruction, not an app or site name.
_LAUNCH_TOOLS = frozenset({"apps_open", "browser_launch_profile"})
_CHAINED = re.compile(r"\b(?:search|play|type|run|check)\b")


def _normalise(text: str) -> str:
    """The user's sentence in the form the patterns are written in.

    ``dracula.text.normalise`` already handles NFC, the nukta, Devanagari digits and the
    danda (T2.1), so this only adds what matching needs: case folding, single spaces, and
    no trailing punctuation.
    """
    folded = textlib.normalise(text or "").casefold()
    folded = re.sub(r"[?!.,;:]+$", "", folded.strip())
    return re.sub(r"\s+", " ", folded).strip()
