"""Loading a language pack from YAML, and refusing to load a broken one (T2.3).

A pack is data: pattern templates with typed slots, the words that mean send/stop/confirm,
and the reply strings. Loading it is the one place that can tell whether the data is
well-formed, so it is also the place that refuses bad data loudly.

Two checks matter more than the rest, because they are the two ways this table can rot:

* **Every template names an offered tool.** The inherited fast path named `app_launch`,
  `system_lock` and `system_sleep`, none of which exist. Nothing raised: the orchestrator
  looked the name up, found nothing, and the user's simple command silently became a model
  turn. A template that names an unreachable tool is the same bug with a different file
  extension, so `load_pack` raises.
* **Every slot placeholder in a pattern is declared, and every declared slot is used.** A
  pattern with `{number}` and no slot spec would compile to a group nothing ever reads, and
  the argument would arrive empty.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

# .../src/dracula/dracula/nlu/pack.py -> parents[4] is the repository root.
PACKS_DIR = Path(__file__).resolve().parents[4] / "packs"

# What a slot can be. `text` covers app names, sites, searches and dictated text: at parse
# time they are all "the rest of the words", and the tool validates the result.
SLOT_TYPES = frozenset({"number", "text", "word", "domain"})

# T2.6: how much a pack can be trusted. A `beta` pack is one no native speaker has reviewed.
# The work order requires that review for Marathi and Bhojpuri, and it has not happened, so
# the label is carried in the data rather than in a comment nobody reads. It is deliberately
# not used to change matching: a beta pack that matched nothing would be worse than one whose
# phrases are imperfect, and the label exists to inform the user, not to disable the feature.
STATUSES = frozenset({"stable", "beta"})


class PackError(Exception):
    """A pack is malformed. Raised at load, never at match time."""


@dataclass(frozen=True)
class Slot:
    """One typed hole in a pattern."""

    name: str
    type: str
    arg: str  # which tool argument this fills
    values: dict[str, Any] = field(default_factory=dict)  # for `word` slots: spoken form -> value
    default: Any = None
    clamp: tuple[int, int] | None = None  # for `number`: the accepted range


@dataclass(frozen=True)
class Template:
    """One way of saying one thing."""

    id: str
    tool: str
    patterns: tuple[str, ...]
    spoken: str
    slots: dict[str, Slot]
    const: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Pack:
    """A language pack: templates, the connector words that join two commands, and the
    words that mean send, stop, confirm and deny."""

    language: str
    name: str
    templates: tuple[Template, ...]
    connectors: tuple[str, ...]
    # T2.4: the words that say which language this is. Empty is allowed - a pack that cannot
    # be told apart by markers falls back to the user's preference, not to a guess.
    markers: frozenset[str]
    send_words: frozenset[str]
    stop_words: frozenset[str]
    confirm_words: frozenset[str]
    deny_words: frozenset[str]
    # T2.6: "stable" or "beta". Last because it has a default, and a dataclass forbids a
    # defaulted field before one that has none.
    status: str = "stable"

    def template_for(self, tool: str) -> Template | None:
        return next((t for t in self.templates if t.tool == tool), None)


def _slot_from(name: str, raw: dict[str, Any]) -> Slot:
    kind = str(raw.get("type") or "")
    if kind not in SLOT_TYPES:
        raise PackError(f"slot {name!r}: unknown type {kind!r}; expected one of {sorted(SLOT_TYPES)}")
    arg = str(raw.get("arg") or name)
    clamp = None
    if raw.get("min") is not None or raw.get("max") is not None:
        clamp = (int(raw.get("min", 0)), int(raw.get("max", 100)))
    values = raw.get("values") or {}
    if kind == "word" and not values:
        raise PackError(f"slot {name!r}: a `word` slot needs a `values` table")
    return Slot(name=name, type=kind, arg=arg, values=dict(values), default=raw.get("default"), clamp=clamp)


def _template_from(raw: dict[str, Any], offered: frozenset[str]) -> Template:
    template_id = str(raw.get("id") or "")
    if not template_id:
        raise PackError("a template is missing `id`")
    tool = str(raw.get("tool") or "")
    if tool not in offered:
        # The failure this exists to prevent: a name that resolves to nothing at run time.
        raise PackError(f"template {template_id!r} names {tool!r}, which is not an offered tool")
    patterns = raw.get("patterns") or []
    if not patterns:
        raise PackError(f"template {template_id!r} has no patterns")
    slots = {name: _slot_from(name, spec or {}) for name, spec in (raw.get("slots") or {}).items()}
    spoken = str(raw.get("spoken") or "")
    if not spoken:
        raise PackError(f"template {template_id!r} has no `spoken` reply")
    # Every placeholder must be a declared slot, and every declared slot must appear somewhere,
    # or the pack carries a specification nothing can ever fill.
    declared = set(slots)
    used: set[str] = set()
    for pattern in patterns:
        used.update(_placeholders(str(pattern)))
    if used - declared:
        raise PackError(f"template {template_id!r}: patterns use undeclared slots {sorted(used - declared)}")
    if declared - used:
        raise PackError(f"template {template_id!r}: slots {sorted(declared - used)} are declared but never used")
    return Template(id=template_id, tool=tool, patterns=tuple(str(p) for p in patterns), spoken=spoken,
                    slots=slots, const=dict(raw.get("const") or {}))


def _placeholders(pattern: str) -> list[str]:
    out: list[str] = []
    depth = 0
    current: list[str] = []
    for char in pattern:
        if char == "{":
            depth, current = 1, []
        elif char == "}" and depth:
            depth = 0
            name = "".join(current).strip()
            if name:
                out.append(name)
        elif depth:
            current.append(char)
    return out


def _words(raw: Any) -> frozenset[str]:
    return frozenset(str(w).casefold() for w in (raw or []))


def _marker_words(raw: Any) -> frozenset[str]:
    """Marker words, normalised exactly as a transcript is.

    Without this, "आवाज़" in the pack keeps its combining nukta while the same word in an
    utterance is NFC-folded with the nukta stripped by `dracula.text.normalise`, so the two
    are different strings that render identically and never compare equal. Marker matching
    then silently returns nothing, which looks like "the detector does not work" rather than
    like a one-character mismatch.
    """
    from .. import text as textlib

    return frozenset(textlib.normalise(str(w)).casefold() for w in (raw or []) if str(w).strip())


def load_pack(path: Path, offered: frozenset[str]) -> Pack:
    """Read one pack file, or raise PackError naming the file and the problem."""
    if not path.exists():
        raise PackError(f"pack file not found: {path}")
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise PackError(f"{path.name}: invalid YAML: {exc}") from exc
    language = str(raw.get("language") or "").strip()
    if not language:
        raise PackError(f"{path.name}: missing `language`")
    status = str(raw.get("status") or "stable").strip().lower()
    if status not in STATUSES:
        raise PackError(f"{path.name}: `status` must be one of {sorted(STATUSES)}, not {status!r}")
    templates = tuple(_template_from(t, offered) for t in (raw.get("templates") or []))
    if not templates:
        raise PackError(f"{path.name}: no templates")
    seen: set[str] = set()
    for template in templates:
        if template.id in seen:
            raise PackError(f"{path.name}: duplicate template id {template.id!r}")
        seen.add(template.id)
    return Pack(
        language=language,
        name=str(raw.get("name") or language),
        templates=templates,
        connectors=tuple(str(c).casefold() for c in (raw.get("connectors") or [])),
        status=status,
        markers=_marker_words(raw.get("markers")),
        send_words=_words(raw.get("send_words")),
        stop_words=_words(raw.get("stop_words")),
        confirm_words=_words(raw.get("confirm_words")),
        deny_words=_words(raw.get("deny_words")),
    )


def available(offered: frozenset[str], directory: Path = PACKS_DIR) -> list[Path]:
    """Pack files present on disk, sorted so loading order is deterministic."""
    if not directory.is_dir():
        return []
    return sorted(p for p in directory.glob("*.yaml") if p.stem != "numbers_hi")


def load_all(offered: frozenset[str], directory: Path = PACKS_DIR) -> dict[str, Pack]:
    """Every pack on disk, keyed by language code."""
    packs: dict[str, Pack] = {}
    for path in available(offered, directory):
        pack = load_pack(path, offered)
        if pack.language in packs:
            raise PackError(f"two packs declare language {pack.language!r}: {path.name}")
        packs[pack.language] = pack
    return packs
