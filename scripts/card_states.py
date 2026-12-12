"""Write a screenshot of the approval card for the cases that matter (T4.3).

Same purpose as `scripts/orb_states.py`: the orb's clipping bug was invisible to a pixel count and
obvious in a PNG, so every visual state gets a picture that a person can look at.

Run: `uv run python scripts/card_states.py` - writes `screenshots/card-<name>.png`.
"""

from __future__ import annotations

from pathlib import Path

from dracula.dracula.orb.card import ApprovalCard
from dracula.dracula.orb.card_render import render_card

OUT = Path(__file__).resolve().parent.parent / "screenshots"

CASES: dict[str, ApprovalCard] = {
    # A yellow write, the ordinary case: a target and a short payload.
    "write": ApprovalCard(
        approval_id="a1",
        tool="files_write",
        summary="Write a note into the project folder",
        args={"path": "notes/today.md", "content": "# Today\n\n- ship T4.3\n"},
        tier=2,
        reason="Needs your approval (can allow for this session)",
        can_remember=True,
        editable="content",
    ),
    # A red action with a long command: the case that decides whether the card is honest. The whole
    # command must be visible, or the cut must be stated.
    "shell-red": ApprovalCard(
        approval_id="a2",
        tool="shell_run",
        summary="Run a shell command",
        args={
            "command": "rm -rf ./build && npm run build && cp -r dist ../backup/dist && echo done",
            "cwd": "C:/Users/afjal/Documents/Mini-Projects/Dracula",
        },
        tier=3,
        reason="Always needs your approval",
    ),
    # A password field handoff - a send word the user never said.
    "send": ApprovalCard(
        approval_id="a3",
        tool="email_send",
        summary="Send an email to two people",
        args={"to": "team@example.com", "subject": "Release notes",
              "body": "The build is green. Shipping today."},
        tier=3,
        reason="Sending to others always needs your approval",
    ),
    # A payload far too long to show: the card must say so rather than pretending.
    "overflow": ApprovalCard(
        approval_id="a4",
        tool="files_write",
        summary="Write a large file",
        args={"path": "logs/huge.log", "content": "x" * 3000},
        tier=2,
        editable="content",
    ),
    # A Hindi payload, to check the font actually draws Devanagari instead of tofu.
    "hindi": ApprovalCard(
        approval_id="a5",
        tool="files_write",
        summary="नमस्ते, यह एक परीक्षण है",
        args={"path": "नोट्स/आज.md", "content": "आज का काम: कार्ड बनाना"},
        tier=2,
        editable="content",
    ),
    # A card with no arguments at all: the shortest possible, to catch an empty block.
    "bare": ApprovalCard(approval_id="a6", tool="power_lock", summary="Lock the screen", tier=1),
}


def main() -> None:
    OUT.mkdir(exist_ok=True)
    for name, card in CASES.items():
        image = render_card(card)
        path = OUT / f"card-{name}.png"
        image.save(path)
        print(f"{path.name}: {image.width}x{image.height}")


if __name__ == "__main__":
    main()
