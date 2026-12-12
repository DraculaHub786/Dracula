# path: src/dracula/dracula/browser/dictation.py
"""T5.8: prompt dictation - verbatim in the spoken language, edit commands, verify, send only if asked.

The plan's §10.3 flow:

    utterance / listen -> card preview & edits ("change X to Y", "again", "cancel")
        -> type into message box -> verify with read_field -> submit ONLY if a send word was spoken

**No translation, no silent send.** The dictated text is kept verbatim in whatever language the
user spoke. Before submitting, `read_field` must equal the dictated text, and `extension.submit`
is only reachable when the user's own words include a send word (or explicitly confirm `"Send?"`).
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from enum import Enum
from typing import Any

from ..contract import TaskContract, build_contract
from ..effects import effects_from_utterance
from ..text import normalise
from .packs import SitePack
from .scope import Extension, ScopeError

# Inline quoted prompt, e.g. `Kimi mein 'summarise this PDF' likho` or `Write "hello" in Kimi`.
_QUOTED_PROMPT = re.compile(r"['\"\u2018\u201c]([^'\"\u2019\u201d]+)['\"\u2019\u201d]")

_CHANGE_EN = re.compile(r"^(?:change|replace)\s+(.+?)\s+(?:to|with)\s+(.+)$", re.IGNORECASE)
_CHANGE_HI = re.compile(
    r"^(.+?)\s+(?:ko|को|ki\s+jagah|की\s+जगह)\s+(.+?)(?:\s+(?:karo|करो|kardo|कर\s*दो))?$",
    re.IGNORECASE,
)

_CANCEL_WORDS = frozenset({"cancel", "ruko", "stop", "रद्द", "रद्द करो", "कैंसल", "मत भेजो", "बंद करो"})
_AGAIN_WORDS = frozenset({"again", "redo", "dobara", "phir se", "दोबारा", "फिर से"})
_KEEP_WORDS = frozenset({"ok", "okay", "done", "type", "हाँ", "ठीक", "ठीक है", "लिखो"})
_SEND_WORDS = frozenset({
    "send", "submit", "aur bhejo", "bhejo", "bhej do",
    "भेजो", "भेज दो", "और भेजो", "पाठवा", "सबमिट",
})


class DictationState(Enum):
    """States for one prompt-dictation session."""

    DICTATING = "dictating"
    PREVIEW = "preview"
    TYPED = "typed"
    SUBMITTED = "submitted"
    CANCELLED = "cancelled"
    FAILED = "failed"


@dataclass(frozen=True)
class EditCommand:
    """Parsed user reaction to a dictation preview."""

    kind: str  # keep | change | again | cancel | send | replace
    old: str = ""
    new: str = ""
    text: str = ""


@dataclass(frozen=True)
class DictationResult:
    """Verified outcome of one prompt-dictation run."""

    state: DictationState
    text: str = ""
    verified: bool = False
    submitted: bool = False
    prompt: str = ""
    detail: str = ""


ListenUtterance = Callable[[], Awaitable[str | None]]
ShowCard = Callable[[str], Awaitable[str | None]]
ConfirmSend = Callable[[str], Awaitable[bool | str | None]]


def extract_prompt(utterance: str) -> str:
    """Extract an inline quoted prompt if the command already supplied it."""
    match = _QUOTED_PROMPT.search(utterance or "")
    return match.group(1) if match else ""


def parse_edit(response: str) -> EditCommand:
    """Parse an edit/confirm/cancel command without altering verbatim payload casing."""
    raw = (response or "").strip()
    if not raw:
        return EditCommand("keep")
    norm = normalise(raw).casefold().strip(" .!?")
    if norm in _CANCEL_WORDS:
        return EditCommand("cancel")
    if norm in _AGAIN_WORDS:
        return EditCommand("again")
    if norm in _KEEP_WORDS:
        return EditCommand("keep")
    if norm in _SEND_WORDS or "submit" in effects_from_utterance(raw):
        return EditCommand("send", text=raw)
    match = _CHANGE_EN.match(raw) or _CHANGE_HI.match(raw)
    if match:
        return EditCommand("change", old=match.group(1).strip(), new=match.group(2).strip())
    return EditCommand("replace", text=raw)


def apply_change(draft: str, old: str, new: str) -> tuple[str, bool]:
    """Replace `old` with `new` in `draft` (exact first, then case-insensitive)."""
    if not old:
        return draft, False
    if old in draft:
        return draft.replace(old, new, 1), True
    pattern = re.compile(re.escape(old), re.IGNORECASE)
    updated, count = pattern.subn(lambda _: new, draft, count=1)
    return updated, count > 0


class PromptDictation:
    """T5.8 prompt dictation flow over a scoped browser Extension."""

    def __init__(
        self,
        pack: SitePack,
        *,
        extension: Extension,
        listen_utterance: ListenUtterance,
        show_card: ShowCard | None = None,
        confirm_send: ConfirmSend | None = None,
    ) -> None:
        self.pack = pack
        self.extension = extension
        self.listen_utterance = listen_utterance
        self.show_card = show_card
        self.confirm_send = confirm_send

    async def _reply(self, reply: dict[str, Any]) -> dict[str, Any]:
        if not reply.get("ok"):
            raise RuntimeError(str(reply.get("reason") or reply.get("detail") or "extension refused"))
        inner = reply.get("reply")
        if isinstance(inner, dict) and not inner.get("ok"):
            raise RuntimeError(str(inner.get("reason") or "page refused"))
        return inner if isinstance(inner, dict) else reply

    async def _find_ref(self, element: str) -> int:
        for strategy in self.pack.strategies(element):
            try:
                found = await self._reply(await self.extension.find(strategy.as_message()))
            except RuntimeError:
                continue
            ref = int(found.get("ref") or 0)
            if ref > 0:
                return ref
        raise RuntimeError(f"could not find {element!r} on {self.pack.name}")

    async def _verify_field(self, ref: int, expected: str) -> bool:
        data = await self._reply(await self.extension.read_field(ref))
        return str(data.get("value") or "") == expected

    @staticmethod
    def _with_submit_grant(contract: TaskContract, send_utterance: str) -> TaskContract:
        """Build a submit-capable contract only when the user actually spoke a send word."""
        send_contract = build_contract(send_utterance)
        if "submit" not in send_contract.allowed_effects:
            raise ScopeError("submitting requires a send word from the user")
        return contract.model_copy(update={
            "allowed_effects": set(contract.allowed_effects) | {"submit"},
            "max_risk": "red" if contract.max_risk == "red" else "yellow",
        })

    async def run(self, command_utterance: str = "") -> DictationResult:
        """Execute dictation -> edits -> type -> read_field verify -> optional submit."""
        try:
            return await self._run(command_utterance)
        except (RuntimeError, ScopeError) as exc:
            return DictationResult(DictationState.FAILED, detail=str(exc))

    async def _run(self, command_utterance: str) -> DictationResult:
        draft = extract_prompt(command_utterance)
        if not draft:
            spoken = await self.listen_utterance()
            if not spoken or not spoken.strip():
                return DictationResult(DictationState.CANCELLED, detail="no dictation received")
            draft = spoken.strip()

        send_utterance = command_utterance if "submit" in self.extension.contract.allowed_effects else ""

        if self.show_card is not None:
            for _ in range(10):
                reaction = await self.show_card(draft)
                if reaction is None:
                    break
                cmd = parse_edit(reaction)
                if cmd.kind == "keep":
                    break
                if cmd.kind == "cancel":
                    return DictationResult(DictationState.CANCELLED, text=draft, detail="cancelled")
                if cmd.kind == "again":
                    spoken = await self.listen_utterance()
                    if not spoken or not spoken.strip():
                        return DictationResult(DictationState.CANCELLED, detail="cancelled after again")
                    draft = spoken.strip()
                    continue
                if cmd.kind == "change":
                    updated, matched = apply_change(draft, cmd.old, cmd.new)
                    if matched:
                        draft = updated
                    continue
                if cmd.kind == "send":
                    send_utterance = cmd.text or "send"
                    break
                if cmd.kind == "replace":
                    draft = cmd.text
                    continue

        msg_ref = await self._find_ref("message")
        await self._reply(await self.extension.type(msg_ref, draft))
        if not await self._verify_field(msg_ref, draft):
            return DictationResult(
                DictationState.FAILED,
                text=draft,
                verified=False,
                submitted=False,
                detail="could not verify typed prompt with read_field",
            )

        wants_submit = bool(send_utterance)
        if not wants_submit and self.confirm_send is not None:
            answer = await self.confirm_send("Send?")
            if isinstance(answer, str):
                stripped = answer.strip()
                if stripped and "submit" in effects_from_utterance(stripped):
                    send_utterance = stripped
                    wants_submit = True
            elif answer is True:
                send_utterance = "send"
                wants_submit = True

        if not wants_submit:
            return DictationResult(
                DictationState.TYPED,
                text=draft,
                verified=True,
                submitted=False,
                prompt="Send?",
                detail="typed and verified; awaiting send command",
            )

        # Upgrade extension scope only from the user's explicit send utterance.
        submit_ext = self.extension
        if "submit" not in submit_ext.contract.allowed_effects:
            submit_ext = replace(
                submit_ext,
                contract=self._with_submit_grant(submit_ext.contract, send_utterance),
            )
        self.extension = submit_ext

        # Re-verify field contents immediately before submitting.
        if not await self._verify_field(msg_ref, draft):
            return DictationResult(
                DictationState.FAILED,
                text=draft,
                verified=False,
                submitted=False,
                detail="could not verify prompt before submit",
            )
        send_ref = await self._find_ref("send")
        await self._reply(await self.extension.submit(send_ref))
        return DictationResult(
            DictationState.SUBMITTED,
            text=draft,
            verified=True,
            submitted=True,
            detail="verified and submitted",
        )
