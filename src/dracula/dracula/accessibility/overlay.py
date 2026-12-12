"""T8.3: numbered overlay over UIA/AT-SPI (`ui_snapshot`) and extension (`snapshot`) elements."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from ..text import normalise

_CLICK_RE = re.compile(r"(?i)^(?:click|tap|press|select|choose)\s+(?:number\s+)?(\d+)$")
_CLICK_HI_RE = re.compile(r"^(\d+)\s+(?:दबाओ|दाबा|क्लिक\s*करो|क्लिक\s*करा|दबाइये)$")
_SHOW_WORDS = frozenset({"show numbers", "numbers on", "नंबर दिखाओ", "संख्या दिखाओ"})
_HIDE_WORDS = frozenset({"hide numbers", "numbers off", "नंबर छुपाओ"})


@dataclass(frozen=True)
class OverlayItem:
    number: int
    ref: str | int
    name: str
    role: str
    source: str  # "ui" | "browser"


@dataclass(frozen=True)
class OverlayAction:
    kind: str  # "show" | "hide" | "click" | "none"
    number: int | None = None


class NumberedOverlay:
    """Assigns deterministic 1..N numbers to interactive controls for hands-free clicking."""

    def __init__(self) -> None:
        self.visible: bool = False
        self.items: list[OverlayItem] = []

    def build_from_ui(self, snapshot: dict[str, Any]) -> list[OverlayItem]:
        self.items = []
        for el in snapshot.get("elements") or []:
            if el.get("disabled") or el.get("password_field"):
                continue
            ref = el.get("ref")
            if not ref:
                continue
            self.items.append(OverlayItem(
                number=len(self.items) + 1,
                ref=str(ref),
                name=str(el.get("name") or el.get("type") or "").strip(),
                role=str(el.get("type") or "control"),
                source="ui",
            ))
        self.visible = True
        return list(self.items)

    def build_from_browser(self, snapshot: dict[str, Any]) -> list[OverlayItem]:
        self.items = []
        for node in snapshot.get("nodes") or []:
            if node.get("disabled") or node.get("forbidden"):
                continue
            ref = node.get("ref")
            if ref is None:
                continue
            self.items.append(OverlayItem(
                number=len(self.items) + 1,
                ref=int(ref),
                name=str(node.get("name") or node.get("role") or "").strip(),
                role=str(node.get("role") or "element"),
                source="browser",
            ))
        self.visible = True
        return list(self.items)

    def hide(self) -> None:
        self.visible = False
        self.items.clear()

    def resolve(self, number: int) -> OverlayItem:
        for item in self.items:
            if item.number == number:
                return item
        raise ValueError(f"No overlay element #{number} (available: 1-{len(self.items)}).")


def parse_overlay_command(utterance: str) -> OverlayAction:
    norm = normalise(utterance or "").strip().casefold().strip(".!?")
    if norm in _SHOW_WORDS:
        return OverlayAction("show")
    if norm in _HIDE_WORDS:
        return OverlayAction("hide")
    m = _CLICK_RE.match(norm) or _CLICK_HI_RE.match(norm)
    if m:
        return OverlayAction("click", int(m.group(1)))
    return OverlayAction("none")
