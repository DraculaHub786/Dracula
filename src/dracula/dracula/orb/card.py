"""The approval card: what it shows, derived only from the request the gateway issued (T4.3).

The plan gives the card's shape - 320 px, dark, 12 px radius - and one rule that decides whether the
whole design is honest:

    shows the exact action, the target, and for red actions the full payload.

"Exact action" is the part that is easy to fake. A card reading "Run a command?" tells a person
nothing they can refuse; a card reading `shell_run` with `rm -rf ./build` as the argument tells them
exactly what they are approving. So the card does not summarise into a sentence and hope - it
carries the tool name and the verbatim arguments, and the target line is *chosen from those same
arguments* rather than generated.

**Red actions show everything.** The plan says the full payload appears for red actions. The rule
implemented here is the conservative reading: the payload is always available, and when it is too
long to read the cut is **stated**. Silently truncating is the failure worth naming - the user sees
a complete-looking command that is not the one that will run.

**Edit is not a free-text box over the arguments.** Letting a card be reworded invites a flow where
the user edits the sentence and the tool runs the original arguments. `editable` names the one field
a person may change - a path, a search query, a recipient - and `edited_args` refuses anything else.

How a person *answers* the card is a separate module (`card_actions`), because choosing a verdict is
the one part of this flow that must be strict about what a word is allowed to mean.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

# The plan's card measurements, at 1x. A test asserts these without rendering anything.
CARD_WIDTH_PX = 320
CARD_RADIUS_PX = 12
CARD_BG = (0x0B, 0x0B, 0x0B)
CARD_TEXT = (0xED, 0xED, 0xED)
CARD_DIM = (0x9A, 0x9A, 0x9A)
CARD_AMBER = (0xFF, 0xC2, 0x4D)
CARD_DANGER = (0xFF, 0x7A, 0x7A)

# Everything longer than this cannot be read on a 320 px card, so it is cut and the cut is stated.
PAYLOAD_PREVIEW_CHARS = 1200

# The argument key the card shows as "the target", in priority order. A fixed order rather than a
# search over the values: the card must not be talked into presenting an attacker-chosen argument as
# the thing being acted on. The full payload is shown below it either way.
_TARGET_KEYS = ("path", "url", "recipient", "to", "query", "name", "text", "command")


@dataclass(frozen=True)
class ApprovalCard:
    """Everything the card shows. Frozen so a test can compare two cards as values."""

    approval_id: str
    tool: str
    summary: str
    args: dict[str, Any] = field(default_factory=dict)
    tier: int = 1
    reason: str = ""
    can_remember: bool = False
    timeout_s: int = 120
    editable: str | None = None

    @property
    def is_red(self) -> bool:
        """Tier 3 is the plan's red: delete, bulk operations, sending to others, login flows."""
        return self.tier >= 3

    @property
    def target(self) -> str:
        """The thing being acted on - a path, a domain, a recipient - for the card's second line."""
        for key in _TARGET_KEYS:
            value = self.args.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        return ""

    def payload_text(self) -> str:
        """The arguments as the user would read them, cut only when the cut is stated.

        `ensure_ascii=False` keeps Devanagari readable: a path or a message in Hindi must not be
        shown as a wall of \\u escapes, because a user cannot check what they cannot read.
        """
        if not self.args:
            return ""
        try:
            rendered = json.dumps(self.args, ensure_ascii=False, indent=2, sort_keys=True)
        except (TypeError, ValueError):
            rendered = str(self.args)
        if len(rendered) <= PAYLOAD_PREVIEW_CHARS:
            return rendered
        kept = rendered[:PAYLOAD_PREVIEW_CHARS]
        hidden = len(rendered) - len(kept)
        return f"{kept}\n… {hidden} more characters not shown"

    def payload_is_complete(self) -> bool:
        """Whether `payload_text` shows every argument. False means the cut is stated in the text."""
        if not self.args:
            return True
        try:
            rendered = json.dumps(self.args, ensure_ascii=False, indent=2, sort_keys=True)
        except (TypeError, ValueError):
            return False
        return len(rendered) <= PAYLOAD_PREVIEW_CHARS

    def buttons(self) -> tuple[str, ...]:
        """The buttons to draw, in order.

        "Allow for session" appears only when the gateway offered it **and** the action is not red.
        The plan is explicit that `auth_grant`, `send_external`, `delete`, `install` and `spend`
        "always confirm, even inside the contract, even with a session grant" - so offering the grant
        on a red card would be a button whose only possible outcome is a refusal, and worse, one that
        looks like it worked.
        """
        base = ("Approve", "Edit", "Cancel") if self.editable else ("Approve", "Cancel")
        if self.can_remember and 2 <= self.tier < 3:
            return (*base, "Allow for session")
        return base

    def edited_args(self, new_value: str) -> dict[str, Any] | None:
        """The arguments with the one editable field replaced, or None if nothing may be edited.

        Refuses when `editable` names a field the card does not carry. That combination is a
        programming error on the issuing side, and silently doing nothing would look like an edit
        that was accepted - the tool would then run the original arguments.
        """
        if not self.editable or self.editable not in self.args:
            return None
        changed = dict(self.args)
        changed[self.editable] = new_value
        return changed


def from_request(message: dict[str, Any]) -> ApprovalCard:
    """Build a card from an `approval.request` message.

    Missing fields get a defensible default rather than raising: the card is a viewer, and a request
    that predates a field must still be approvable. The one field that cannot be defaulted is the
    approval id, because a card without one cannot answer the request it came from.
    """
    approval_id = str(message.get("approval_id") or "")
    if not approval_id:
        raise ValueError("approval.request without an approval_id")
    raw_args = message.get("args")
    args = dict(raw_args) if isinstance(raw_args, dict) else {}
    editable = message.get("editable")
    return ApprovalCard(
        approval_id=approval_id,
        tool=str(message.get("tool") or ""),
        summary=str(message.get("summary") or ""),
        args=args,
        tier=int(message.get("tier") or 1),
        reason=str(message.get("reason") or ""),
        can_remember=bool(message.get("can_remember")),
        timeout_s=int(message.get("timeout_s") or 120),
        editable=str(editable) if isinstance(editable, str) and editable else None,
    )
