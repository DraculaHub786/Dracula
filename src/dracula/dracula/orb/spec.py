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

from dataclasses import dataclass
from typing import Literal

OrbState = Literal[
    "hidden", "idle", "listening", "thinking", "acting",
    "speaking", "awaiting_approval", "handoff", "success", "error",
]

# The plan's measurements, at 1x. Everything is multiplied by the DPI scale at render time.
SIZE_PX = 56
# Listening grows the orb; the plan's "56 -> 68 px". Expressed as a factor so a different base size
# keeps the proportion instead of needing a second constant kept in sync by hand.
LISTEN_SCALE = 68 / 56
BORDER_PX = 1.5

BACKGROUND = (0x05, 0x05, 0x05)
BORDER = (0xFF, 0xFF, 0xFF)

# Accents, used as the second channel only (see module docstring). Kept muted: the orb is a 56 px
# dot, and a saturated colour at this size reads as an alert rather than a state.
ACCENT = {
    "idle": (0xFF, 0xFF, 0xFF),
    "listening": (0x7F, 0xD8, 0xFF),
    "thinking": (0xC9, 0xA8, 0xFF),
    "acting": (0x9D, 0xFF, 0xC4),
    "speaking": (0xFF, 0xE2, 0x9A),
    "awaiting_approval": (0xFF, 0xC2, 0x4D),
    "handoff": (0xFF, 0xD9, 0x7A),
    "success": (0x8F, 0xFF, 0xB0),
    "error": (0xFF, 0x7A, 0x7A),
    "hidden": (0xFF, 0xFF, 0xFF),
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


LOOKS: dict[OrbState, Look] = {
    # Hidden is a real state, not the absence of one: T4.4's "orb hidden until summoned" needs the
    # window to exist and draw nothing, or the first appearance costs a window creation (150 ms).
    "hidden": Look("none", ACCENT["hidden"], animated=False),
    "idle": Look("solid", ACCENT["idle"], label="STANDING BY"),
    "listening": Look("double", ACCENT["listening"], label="LISTENING"),
    "thinking": Look("dashed", ACCENT["thinking"], label="THINKING"),
    "acting": Look("counter", ACCENT["acting"], label="EXECUTING"),
    "speaking": Look("glyph", ACCENT["speaking"], glyph="wave", label="SPEAKING"),
    "awaiting_approval": Look("glyph", ACCENT["awaiting_approval"], glyph="!", animated=False,
                              label="APPROVAL"),
    "handoff": Look("glyph", ACCENT["handoff"], glyph="hand", animated=False, label="YOUR TURN"),
    "success": Look("glyph", ACCENT["success"], glyph="check", animated=False, label="DONE"),
    "error": Look("glyph", ACCENT["error"], glyph="cross", label="FAULT"),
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
