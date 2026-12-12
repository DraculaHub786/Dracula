"""The T7.2 recording script, loaded and checked.

`eval/prompts.yaml` is the list of sentences a speaker reads. It is separate from `manifest.yaml`
for one reason: re-recording a prompt must never rewrite what a previous speaker actually said,
and the manifest has to stay the only thing the measurement reads.

**This module checks the file against the live matcher, every time it loads.** That is not
belt-and-braces; it is the property the whole corpus rests on. A prompt that no pack pattern
matches scores "no intent matched" on perfect audio, which looks exactly like a recognition
failure and is not one. T7.4 measured that mistake for real: five of six Hindi clips were the
recogniser spelling a word differently from the pack, not the recogniser failing to hear it. So a
recording session must never be able to spend an hour of someone's time collecting audio that
could not score well however clearly it was spoken.

The check is cheap - 200 regex matches - and it runs at load, not in a test only. A test would be
skipped by whoever runs the recorder directly.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .. import nlu

# .../src/dracula/dracula/eval/prompts.py -> parents[4] is the repository root.
PROMPTS = Path(__file__).resolve().parents[4] / "eval" / "prompts.yaml"


class PromptError(Exception):
    """The recording script is malformed, or asserts something the packs cannot do."""


@dataclass(frozen=True)
class Prompt:
    """One sentence to record, and what it should produce."""

    id: str
    language: str
    text: str
    tool: str
    args: dict[str, Any] = field(default_factory=dict)

    @property
    def clip_id(self) -> str:
        """Clip ids carry the speaker and condition, so two speakers never collide."""
        return f"{self.id}"


@dataclass(frozen=True)
class Script:
    """The whole recording script, with the bar the work order sets."""

    prompts: tuple[Prompt, ...]
    required_speakers: int
    conditions: tuple[str, ...]

    def by_language(self) -> dict[str, list[Prompt]]:
        grouped: dict[str, list[Prompt]] = {}
        for prompt in self.prompts:
            grouped.setdefault(prompt.language, []).append(prompt)
        return {code: grouped[code] for code in sorted(grouped)}

    def get(self, prompt_id: str) -> Prompt | None:
        return next((p for p in self.prompts if p.id == prompt_id), None)


def _mismatch(prompt: Prompt) -> tuple[str, str, str | None] | None:
    """`(id, wanted, got)` when the packs cannot produce this prompt's tool, else None.

    The property the corpus depends on, in one place. See the module docstring for why this is
    checked at load rather than asserted in a test that whoever runs the recorder never sees.
    """
    found = nlu.match(prompt.text, prompt.language)
    got = found.tool if found else None
    return None if got == prompt.tool else (prompt.id, prompt.tool, got)


def _prompt_from(raw: dict[str, Any]) -> Prompt:
    prompt_id = str(raw.get("id") or "").strip()
    if not prompt_id:
        raise PromptError("a prompt is missing `id`")
    language = str(raw.get("language") or "").strip()
    if not language:
        raise PromptError(f"prompt {prompt_id!r} is missing `language`")
    text = str(raw.get("text") or "").strip()
    if not text:
        raise PromptError(f"prompt {prompt_id!r} has no `text` to read")
    tool = str(raw.get("tool") or "").strip()
    if not tool:
        raise PromptError(f"prompt {prompt_id!r} does not say which tool it expects")
    return Prompt(id=prompt_id, language=language, text=text, tool=tool,
                  args=dict(raw.get("args") or {}))


def load(path: Path = PROMPTS) -> Script:
    """Read and verify the script, or raise PromptError naming the problem."""
    if not path.exists():
        raise PromptError(f"recording script not found: {path}")
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise PromptError(f"{path.name}: invalid YAML: {exc}") from exc

    prompts = tuple(_prompt_from(entry or {}) for entry in (raw.get("prompts") or []))
    if not prompts:
        raise PromptError(f"{path.name}: no prompts")

    seen: set[str] = set()
    for prompt in prompts:
        if prompt.id in seen:
            raise PromptError(f"{path.name}: duplicate prompt id {prompt.id!r}")
        seen.add(prompt.id)

    wrong = [mismatch for prompt in prompts if (mismatch := _mismatch(prompt)) is not None]
    if wrong:
        listed = "; ".join(f"{clip} -> {got or 'no match'} (wanted {want})"
                           for clip, want, got in wrong[:5])
        raise PromptError(
            f"{path.name}: {len(wrong)} prompt(s) do not match the tool they name, so they would "
            f"score as recognition failures however well they are read: {listed}"
        )

    required = int(raw.get("required_speakers") or 0)
    conditions = tuple(str(c).strip().lower() for c in (raw.get("conditions") or []))
    if required < 1:
        raise PromptError(f"{path.name}: `required_speakers` must be at least 1")
    if not conditions:
        raise PromptError(f"{path.name}: `conditions` must name at least one")

    return Script(prompts=prompts, required_speakers=required, conditions=conditions)
