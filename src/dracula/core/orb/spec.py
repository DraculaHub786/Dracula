"""What the orb looks like, in one place (T4.2).

The plan gives hard numbers - 56 px, `#050505`, a 1.5 px white border - and a table of states with a
motion and a *non-colour* cue each. Those live here rather than in the drawing code for two reasons:
a test can assert the numbers without rendering anything, and the reduced-motion rule becomes a
table lookup instead of a scattered `if`.

The non-colour cue is the part worth being deliberate about. A 56 px circle that communicates only
by tint is unreadable to someone who cannot distinguish the tints, so every state names a shape that
is drawn regardless: a double border, a dashed border, a counter, a glyph. Colour is the second
channel, never the only one.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

OrbState = Literal[
    "hidden", "idle", "listening", "thinking", "acting",
    "speaking", "awaiting_approval", "handoff", "success", "error",
]

_TOKENS_PATH = Path(__file__).resolve().parents[4] / "design" / "orb" / "orb_tokens.json"


def _hex_rgb(code: str, fallback: tuple[int, int, int]) -> tuple[int, int, int]:
    clean = str(code or "").strip().lstrip("#")
    if len(clean) != 6:
        return fallback
    try:
        return (int(clean[0:2], 16), int(clean[2:4], 16), int(clean[4:6], 16))
    except ValueError:
        return fallback


@lru_cache(maxsize=1)
def load_tokens() -> dict[str, Any]:
    if _TOKENS_PATH.is_file():
        try:
            data = json.loads(_TOKENS_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except (OSError, ValueError):
            pass
    return {}


TOKENS = load_tokens()
_GEOM = TOKENS.get("geometry") or {}
_COLORS = TOKENS.get("colors") or {}
_ACCENT_HEX = _COLORS.get("accent") or {}
_STATE_META = TOKENS.get("states") or {}

# The plan's measurements, at 1x, loaded from design/orb/orb_tokens.json (fallback safe).
SIZE_PX = int(_GEOM.get("body_px") or 56)
_LISTENING_PX = int(_GEOM.get("listening_px") or 68)
# Listening grows the orb; "56 -> 68 px". Expressed as a factor so a different base size
# keeps the proportion instead of needing a second constant kept in sync by hand.
LISTEN_SCALE = _LISTENING_PX / SIZE_PX
BORDER_PX = float(_GEOM.get("rim_px") or 1.5)

BACKGROUND = _hex_rgb(_COLORS.get("void", "#050505"), (0x05, 0x05, 0x05))
BONE = _hex_rgb(_COLORS.get("bone", "#EDEDED"), (0xED, 0xED, 0xED))
EMBER = _hex_rgb(_COLORS.get("ember", "#D4142E"), (0xD4, 0x14, 0x2E))
EMBER_HI = _hex_rgb(_COLORS.get("ember_hi", "#FF465C"), (0xFF, 0x46, 0x5C))
BORDER = (0xFF, 0xFF, 0xFF)

# Accents, used as the second channel only (see module docstring).
ACCENT = {
    "idle": _hex_rgb(_ACCENT_HEX.get("idle", "#FFFFFF"), (0xFF, 0xFF, 0xFF)),
    "listening": _hex_rgb(_ACCENT_HEX.get("listening", "#7FD8FF"), (0x7F, 0xD8, 0xFF)),
    "thinking": _hex_rgb(_ACCENT_HEX.get("thinking", "#C9A8FF"), (0xC9, 0xA8, 0xFF)),
    "acting": _hex_rgb(_ACCENT_HEX.get("acting", "#9DFFC4"), (0x9D, 0xFF, 0xC4)),
    "speaking": _hex_rgb(_ACCENT_HEX.get("speaking", "#FFE29A"), (0xFF, 0xE2, 0x9A)),
    "awaiting_approval": _hex_rgb(_ACCENT_HEX.get("awaiting_approval", "#FFC24D"), (0xFF, 0xC2, 0x4D)),
    "handoff": _hex_rgb(_ACCENT_HEX.get("handoff", "#FFD97A"), (0xFF, 0xD9, 0x7A)),
    "success": _hex_rgb(_ACCENT_HEX.get("success", "#8FFFB0"), (0x8F, 0xFF, 0xB0)),
    "error": _hex_rgb(_ACCENT_HEX.get("error", "#FF7A7A"), (0xFF, 0x7A, 0x7A)),
    "hidden": _hex_rgb(_ACCENT_HEX.get("hidden", "#FFFFFF"), (0xFF, 0xFF, 0xFF)),
}

MOTION_MS: dict[str, int] = {
    "appear": int((TOKENS.get("motion_ms") or {}).get("appear", 220)),
    "idle_breathe": int((TOKENS.get("motion_ms") or {}).get("idle_breathe", 4000)),
    "thinking_turn": int((TOKENS.get("motion_ms") or {}).get("thinking_turn", 1600)),
    "success_ripple": int((TOKENS.get("motion_ms") or {}).get("success_ripple", 600)),
    "error_shake": int((TOKENS.get("motion_ms") or {}).get("error_shake", 400)),
    "idle_dismiss": int((TOKENS.get("motion_ms") or {}).get("idle_dismiss", 8000)),
}

CARD_TOKENS: dict[str, Any] = dict(TOKENS.get("card") or {
    "width_px": 320,
    "radius_px": 12,
    "bg": "#0B0B0B",
    "text": "#EDEDED",
    "dim": "#9A9A9A",
    "amber": "#FFC24D",
    "danger": "#FF7A7A",
})

STATE_MEANINGS: dict[str, str] = {
    s: str((_STATE_META.get(s) or {}).get("meaning") or "")
    for s in (
        "hidden", "idle", "listening", "thinking", "acting",
        "speaking", "awaiting_approval", "handoff", "success", "error",
    )
}

Cue = Literal["none", "solid", "double", "dashed", "counter", "glyph"]


@dataclass(frozen=True)
class Look:
    """One state's appearance. Frozen so a test can compare whole states, not fields."""

    border: Cue
    accent: tuple[int, int, int]
    glyph: str = ""
    # Some states have no animation at all (an approval waits still), and reduced motion turns every
    # animation off while keeping the border cue - which is why the cue is not derived from motion.
    animated: bool = True
    label: str = ""


def _label(state: str, default: str) -> str:
    return str((_STATE_META.get(state) or {}).get("label") or default)


LOOKS: dict[OrbState, Look] = {
    # Hidden is a real state, not the absence of one: T4.4's "orb hidden until summoned" needs the
    # window to exist and draw nothing, or the first appearance costs a window creation (150 ms).
    "hidden": Look("none", ACCENT["hidden"], animated=False, label=_label("hidden", "HIDDEN")),
    "idle": Look("solid", ACCENT["idle"], label=_label("idle", "STANDING BY")),
    "listening": Look("double", ACCENT["listening"], label=_label("listening", "LISTENING")),
    "thinking": Look("dashed", ACCENT["thinking"], label=_label("thinking", "THINKING")),
    "acting": Look("counter", ACCENT["acting"], label=_label("acting", "EXECUTING")),
    "speaking": Look("glyph", ACCENT["speaking"], glyph="wave", label=_label("speaking", "SPEAKING")),
    "awaiting_approval": Look(
        "glyph", ACCENT["awaiting_approval"], glyph="!", animated=False, label=_label("awaiting_approval", "APPROVAL")
    ),
    "handoff": Look("glyph", ACCENT["handoff"], glyph="hand", animated=False, label=_label("handoff", "YOUR TURN")),
    "success": Look("glyph", ACCENT["success"], glyph="check", animated=False, label=_label("success", "DONE")),
    "error": Look("glyph", ACCENT["error"], glyph="cross", label=_label("error", "FAULT")),
}


def look(state: OrbState) -> Look:
    """The look for a state. An unknown state is a programming error, not a silent idle."""
    try:
        return LOOKS[state]
    except KeyError as exc:
        raise ValueError(f"unknown orb state: {state!r}") from exc


def border_radius(px: int, scale: float = 1.0) -> float:
    """Half the diameter: the orb is a circle, so the radius follows from the size, not a constant."""
    return (px / 2) * scale


def scaled_size(dpi_scale: float = 1.0, state: OrbState = "idle") -> int:
    """The pixel size to render at, including the listening growth and the DPI factor.

    Rounded rather than truncated: 56 * 1.25 = 70 exactly, but 68 * 1.25 = 85 and a truncated 84
    would clip the outer ring by one pixel.
    """
    grow = LISTEN_SCALE if state == "listening" else 1.0
    return max(1, round(SIZE_PX * grow * dpi_scale))
