"""Draw the approval card: 320 px, dark, 12 px radius (T4.3).

This is the one place in the orb that draws *words*, and it is drawn for a person deciding whether to
let something happen. Three consequences shape the code:

**The payload must be readable, or its absence must be stated.** A command wrapped into an unbroken
1200-character line is not shown, it is hidden in plain sight. Text is wrapped by *measuring* the
rendered width, and when the payload is longer than the card can hold, the card says how much it
left out. The model layer states its own cut in `payload_text`; this layer never silently drops lines.

**Red actions are marked by shape as well as colour.** T4.2's accessibility rule applies here: red
cards get a doubled border and a red reason line, so severity survives a colour-blind reader and a
grayscale screenshot.

**Units are the bug that already happened once.** Every measurement below is in *supersampled* pixels
because that is the space the fonts and draw calls use; `width`/`height` in final pixels are computed
from them in exactly one place (`_final`). The first version computed the height supersampled and then
scaled it a second time, producing a 320x607 card that was two times too tall and visibly squashed. If
you change a constant here, ask which of the two spaces it is in.

What is *not* here: deciding anything. The card is drawn from an `ApprovalCard` and changes no state.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .card import (
    CARD_AMBER,
    CARD_BG,
    CARD_DANGER,
    CARD_DIM,
    CARD_RADIUS_PX,
    CARD_TEXT,
    CARD_WIDTH_PX,
    ApprovalCard,
)

# The card's metrics, at 1x. Multiplied by SUPERSAMPLE * dpi when drawn.
PADDING = 14
LINE_GAP = 4
BUTTON_H = 26
BUTTON_GAP = 6
LINE_H = 16

# Text is antialiased by the font itself; 2 is enough for the border, the rounded corner and the rule.
SUPERSAMPLE = 2

# How many payload lines the card will show before it stops. The remainder is stated in the card, so
# this is a display limit and never a silent one.
PAYLOAD_LINES = 9

# Candidate fonts, most specific first. The Devanagari faces come before the Latin-only ones so a
# Hindi payload is drawn with real glyphs rather than falling back to boxes; Windows ships Nirmala.
_DEVANAGARI_FONTS = ("Nirmala.ttf", "mangal.ttf", "NotoSansDevanagari-Regular.ttf")
_LATIN_FONTS = ("segoeui.ttf", "arial.ttf", "DejaVuSans.ttf", "LiberationSans-Regular.ttf")
_MONO_FONTS = ("consola.ttf", "cour.ttf", "DejaVuSansMono.ttf")


def _has_devanagari(text: str) -> bool:
    return any(0x0900 <= ord(char) < 0x0980 for char in text)


def _load_font(size_px: int, *, mono: bool = False, text: str = "") -> ImageFont.ImageFont:
    """A font that can draw `text`, or Pillow's bitmap fallback.

    Never raises. A card in the bitmap font is ugly but readable, and raising would leave an approval
    that cannot be displayed even though answering it from the console still works.
    """
    names: list[str] = list(_MONO_FONTS) if mono else []
    if _has_devanagari(text):
        names = [*_DEVANAGARI_FONTS, *names, *_LATIN_FONTS]
    else:
        names = [*names, *_LATIN_FONTS]
    for name in names:
        try:
            return ImageFont.truetype(name, size_px)
        except OSError:
            continue
    bundled = Path(__file__).with_name("fonts")  # a packaged font, if one is ever added
    if bundled.is_dir():
        for candidate in sorted(bundled.glob("*.ttf")):
            try:
                return ImageFont.truetype(str(candidate), size_px)
            except OSError:
                continue
    return ImageFont.load_default()


def _wrap(text: str, width_px: int, font: ImageFont.ImageFont) -> list[str]:
    """Greedy word wrap that measures each candidate line, preserving the author's own newlines.

    Measuring beats counting characters: a proportional font, and especially Devanagari where the
    matras are narrow, makes any character-count estimate wrong in both directions. A single word
    longer than the line is split by character as a last resort, so a long path cannot overflow.
    """
    if not text:
        return []
    probe = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    lines: list[str] = []
    for paragraph in text.split("\n"):
        if not paragraph:
            lines.append("")
            continue
        current = ""
        for word in paragraph.split(" "):
            candidate = word if not current else f"{current} {word}"
            if probe.textlength(candidate, font=font) <= width_px:
                current = candidate
                continue
            if current:
                lines.append(current)
                current = ""
            # A word that cannot fit on its own line is broken by character.
            while probe.textlength(word, font=font) > width_px and len(word) > 1:
                cut = len(word)
                while cut > 1 and probe.textlength(word[:cut], font=font) > width_px:
                    cut -= 1
                lines.append(word[:cut])
                word = word[cut:]
            current = word
        if current:
            lines.append(current)
    return lines


def _measure(card: ApprovalCard, dpi: float) -> tuple[int, int, dict[str, object]]:
    """The supersampled card size and everything needed to draw it. The single source of layout.

    Kept apart from drawing so `height_for` and a test can ask for a size without producing a PNG.
    """
    s = SUPERSAMPLE
    big_w = round(CARD_WIDTH_PX * dpi) * s
    pad = round(PADDING * dpi * s)
    line_h = round(LINE_H * dpi * s)
    gap = round(LINE_GAP * dpi * s)
    inner = big_w - pad * 2

    fonts = {
        "title": _load_font(round(14 * dpi * s), text=card.tool),
        "body": _load_font(round(12 * dpi * s), text=card.summary),
        "small": _load_font(round(10 * dpi * s), text=card.reason),
        "mono": _load_font(round(11 * dpi * s), mono=True, text=card.payload_text()),
    }
    payload_lines = _wrap(card.payload_text(), inner - round(8 * dpi * s), fonts["mono"])
    shown = payload_lines[:PAYLOAD_LINES]
    layout = {
        "pad": pad,
        "line_h": line_h,
        "gap": gap,
        "inner": inner,
        "fonts": fonts,
        "tool": _wrap(card.tool, inner, fonts["title"]),
        "summary": _wrap(card.summary, inner, fonts["body"]),
        "target": _wrap(card.target, inner, fonts["body"]),
        "reason": _wrap(card.reason, inner, fonts["small"]),
        "payload": shown,
        # Stated, never silent: how many payload lines the card could not show.
        "payload_clipped": len(payload_lines) - len(shown),
    }

    height = pad
    for key in ("tool", "summary", "target", "payload", "reason"):
        group = layout[key]
        assert isinstance(group, list)
        if group:
            height += len(group) * line_h + gap
    if layout["payload_clipped"]:
        height += line_h  # the "… N more lines" note has its own line

    buttons = card.buttons()
    rows = (len(buttons) + 1) // 2
    height += rows * round(BUTTON_H * dpi * s) + rows * round(BUTTON_GAP * dpi * s)
    height += pad
    return big_w, height, layout


def render_card(card: ApprovalCard, *, dpi: float = 1.0) -> Image.Image:
    """One card frame as an RGBA image, at the plan's 320 px width.

    Height follows the content: a fixed height either clips a long command or floats with dead space
    under a short one, and both make the card harder to read at the moment it matters.
    """
    s = SUPERSAMPLE
    big_w, big_h, layout = _measure(card, dpi)
    pad = int(layout["pad"])          # type: ignore[arg-type]
    gap = int(layout["gap"])          # type: ignore[arg-type]
    line_h = int(layout["line_h"])    # type: ignore[arg-type]
    inner = int(layout["inner"])      # type: ignore[arg-type]
    fonts: dict[str, ImageFont.ImageFont] = layout["fonts"]  # type: ignore[assignment]

    canvas = Image.new("RGBA", (big_w, big_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    radius = CARD_RADIUS_PX * s
    box = (0, 0, big_w - 1, big_h - 1)
    accent = CARD_DANGER if card.is_red else CARD_AMBER

    draw.rounded_rectangle(box, radius=radius, fill=(*CARD_BG, 255))
    border = max(1, round(1.5 * s))
    # Red doubles the border: severity is a shape, not only a tint (T4.2's rule).
    draw.rounded_rectangle(box, radius=radius, outline=accent, width=border * 2 if card.is_red else border)

    x = pad
    y = pad

    def block(lines: list[str], font: ImageFont.ImageFont, fill: tuple[int, ...],
              indent: int = 0) -> None:
        nonlocal y
        for line in lines:
            draw.text((x + indent, y), line, font=font, fill=fill)
            y += line_h
        if lines:
            y += gap

    block(layout["tool"], fonts["title"], (*CARD_TEXT, 255))          # type: ignore[arg-type]
    block(layout["summary"], fonts["body"], (*CARD_TEXT, 255))        # type: ignore[arg-type]

    target = layout["target"]
    assert isinstance(target, list)
    if target:
        # A rule above the target, so it reads as "the thing being acted on" rather than as one more
        # sentence - a distinction that matters most on the card for a delete.
        draw.line((x, y - gap // 2, big_w - x, y - gap // 2), fill=(*CARD_DIM, 90), width=max(1, s))
        block(target, fonts["body"], (*accent, 255))

    payload = layout["payload"]
    assert isinstance(payload, list)
    if payload:
        block(payload, fonts["mono"], (*CARD_DIM, 255), indent=round(4 * dpi * s))
    clipped = int(layout["payload_clipped"])  # type: ignore[arg-type]
    if clipped:
        draw.text((x + round(4 * dpi * s), y), f"… {clipped} more lines not shown",
                  font=fonts["small"], fill=(*CARD_DANGER, 255))
        y += line_h + gap

    block(layout["reason"], fonts["small"], (*CARD_DIM, 255))         # type: ignore[arg-type]

    # -- buttons ---------------------------------------------------------------------------------
    # Two per row, drawn from the bottom up so the last row sits against the padding. The first
    # button is filled because it is the default reach; Cancel is never filled, since a filled Cancel
    # invites dismissing the card without reading it.
    buttons = card.buttons()
    bw = (inner - round(BUTTON_GAP * dpi * s)) // 2
    bh = round(BUTTON_H * dpi * s)
    step = bh + round(BUTTON_GAP * dpi * s)
    rows = (len(buttons) + 1) // 2
    first_row_y = big_h - pad - rows * step + round(BUTTON_GAP * dpi * s)

    for index, label in enumerate(buttons):
        row, column = divmod(index, 2)
        bx = x + column * (bw + round(BUTTON_GAP * dpi * s))
        by = first_row_y + row * step
        primary = index == 0
        is_cancel = label == "Cancel"
        draw.rounded_rectangle(
            (bx, by, bx + bw, by + bh), radius=round(6 * s),
            fill=(*accent, 255) if primary else None,
            outline=None if primary else (*CARD_DIM, 255), width=max(1, s),
        )
        label_font = _load_font(round(11 * dpi * s), text=label)
        colour = (*CARD_BG, 255) if primary else (*(CARD_DANGER if is_cancel else CARD_TEXT), 255)
        tw = draw.textlength(label, font=label_font)
        draw.text((bx + (bw - tw) / 2, by + (bh - line_h) / 2), label, font=label_font, fill=colour)

    # One conversion between the supersampled space and the size the caller asked for.
    return canvas.resize((round(big_w / s), round(big_h / s)), Image.Resampling.LANCZOS)


def height_for(card: ApprovalCard, *, dpi: float = 1.0) -> int:
    """The card's height in final pixels, so a window can size itself before a frame is drawn."""
    _, big_h, _ = _measure(card, dpi)
    return round(big_h / SUPERSAMPLE)
