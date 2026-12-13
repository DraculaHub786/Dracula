"""Part B: sheets, cards, icons, tray, mockups, logo, tokens."""
import json, math, random
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont, ImageFilter
import numpy as np
import orb_core as oc
from orb_core import *

ROOT = Path(__file__).resolve().parent.parent
ORB = ROOT / "orb"
FB = "/home/claude/Dracula/ui/node_modules/@fontsource"
def font(kind, size):
    p = {"display": f"{FB}/chakra-petch/files/chakra-petch-latin-600-normal.woff",
         "displayr": f"{FB}/chakra-petch/files/chakra-petch-latin-500-normal.woff",
         "mono": f"{FB}/jetbrains-mono/files/jetbrains-mono-latin-500-normal.woff",
         "sans": "/usr/share/fonts/opentype/inter/Inter-Regular.otf",
         "sansb": "/usr/share/fonts/opentype/inter/Inter-SemiBold.otf",
         "hindi": "/usr/share/fonts/truetype/freefont/FreeSans.ttf"}[kind]
    return ImageFont.truetype(p, size)
def sprite(state, size=224, flat=False):
    return Image.open(ORB / ("flat" if flat else "png") / f"{state}@{size}.png").convert("RGBA")
def text(d, xy, s, f, fill, anchor="la", spacing=0):
    if spacing:
        x, y = xy
        w = sum(f.getlength(c) + spacing for c in s) - spacing
        if anchor[0] == "m": x -= w / 2
        for c in s:
            d.text((x, y), c, font=f, fill=fill, anchor="l" + anchor[1]); x += f.getlength(c) + spacing
    else:
        d.text(xy, s, font=f, fill=fill, anchor=anchor)
def wrap(s, f, width):
    out, line = [], ""
    for w in s.split():
        t = (line + " " + w).strip()
        if f.getlength(t) <= width: line = t
        else: out.append(line); line = w
    return out + [line]
def rr(d, box, r, fill=None, outline=None, width=1): d.rounded_rectangle(box, r, fill=fill, outline=outline, width=width)
def hexs(c): return "#%02X%02X%02X" % tuple(c)
BG = (10, 10, 12)

META = {
 "idle": ("STANDING BY", "Solid rim · breathing glow · ember crescent", "Summoned and waiting. Leaves after 8 s of quiet."),
 "listening": ("LISTENING", "Double ring · grows 56 → 68 px", "Mic is open. Outer ring follows your voice level."),
 "thinking": ("THINKING", "Dashed rim · orbiting arc · typing dots", "Model is planning. Readable without colour."),
 "acting": ("EXECUTING", "Step dots · progress ring", "A tool is running. Filled dots = steps done."),
 "speaking": ("SPEAKING", "Waveform glyph · ripples", "Reading a reply aloud. Bars follow speech level."),
 "awaiting_approval": ("APPROVAL", "“!” glyph · four corner marks · static", "Needs your yes / no. Never auto-dismisses."),
 "handoff": ("YOUR TURN", "Open-hand glyph · dotted inner ring", "Password, OTP or CAPTCHA is yours. Dracula waits."),
 "success": ("DONE", "Check glyph · single ripple", "Outcome was verified. Fades after 8 s."),
 "error": ("FAULT", "Cross glyph · red-tinted body", "Failed, or could not be verified. Says so out loud."),
 "hidden": ("HIDDEN", "Fully transparent frame", "Window exists, draws nothing. Appearing is a repaint."),
}

def wallpaper(w, h, seed=3):
    rng = np.random.default_rng(seed)
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    a = np.stack([20 + 40 * x / w + 25 * y / h, 30 + 30 * x / w - 10 * y / h, 70 + 60 * (1 - x / w) + 20 * y / h], -1)
    for _ in range(7):
        cx, cy, r = rng.uniform(0, w), rng.uniform(0, h), rng.uniform(.15, .4) * w
        k = np.exp(-(((x - cx) ** 2 + (y - cy) ** 2) / (2 * (r / 2) ** 2)))[..., None]
        a += k * rng.uniform(-30, 70, 3)
    a += rng.normal(0, 2, a.shape)
    return Image.fromarray(np.clip(a, 0, 255).astype(np.uint8)).convert("RGBA")

# ================= 01 state sheet =================
def sheet_states():
    cw, ch, g, m = 464, 690, 24, 80
    W = m * 2 + 5 * cw + 4 * g; H = 230 + 2 * ch + g + 520
    im = Image.new("RGBA", (W, H), BG + (255,)); d = ImageDraw.Draw(im)
    text(d, (m, 70), "DRACULA  ·  ORB STATES", font("display", 64), (237, 237, 237), spacing=6)
    text(d, (m, 150), "56 px body · #050505 · 1.5 px white rim · every state has a non-colour cue (shape first, colour second)",
         font("sans", 28), (154, 154, 154))
    for i, s in enumerate(STATES):
        x = m + (i % 5) * (cw + g); y = 230 + (i // 5) * (ch + g)
        rr(d, (x, y, x + cw, y + ch), 28, fill=(14, 14, 17), outline=(30, 30, 36), width=2)
        if s == "hidden":
            rr(d, (x + 64, y + 64, x + 400, y + 400), 24, outline=(60, 60, 70), width=2)
            text(d, (x + cw // 2, y + 232), "no pixels", font("mono", 26), (90, 90, 100), "mm")
        else:
            im.alpha_composite(sprite(s, 448).resize((384, 384), Image.LANCZOS), (x + 40, y + 40))
        acc = ACCENT[s]; label, cue, mean = META[s]
        text(d, (x + 40, y + 440), s.replace("_", " ").upper(), font("mono", 22), (130, 130, 140))
        text(d, (x + 40, y + 472), label, font("display", 40), (237, 237, 237), spacing=3)
        d.ellipse((x + cw - 76, y + 482, x + cw - 40, y + 518), fill=acc)
        for k, ln in enumerate(wrap(cue, font("sansb", 22), cw - 80)):
            text(d, (x + 40, y + 530 + k * 28), ln, font("sansb", 22), acc if s != "idle" else EMBER_HI)
        for k, ln in enumerate(wrap(mean, font("sans", 21), cw - 80)):
            text(d, (x + 40, y + 590 + k * 26), ln, font("sans", 21), (150, 150, 158))
    # real-size strip on three backdrops
    y0 = 230 + 2 * ch + g + 50
    text(d, (m, y0), "ACTUAL SIZE (1×, 112 px frames) ON DARK, LIGHT AND BUSY BACKDROPS", font("mono", 24), (130, 130, 140))
    bw = W - 2 * m; bh = 120
    wp = wallpaper(bw, bh * 3)
    for r, kind in enumerate(["dark", "light", "busy"]):
        y = y0 + 50 + r * (bh + 20)
        if kind == "dark": strip = Image.new("RGBA", (bw, bh), (24, 26, 30, 255))
        elif kind == "light": strip = Image.new("RGBA", (bw, bh), (232, 232, 236, 255))
        else: strip = wp.crop((0, r * bh // 2, bw, r * bh // 2 + bh))
        for i, s in enumerate(STATES[:9]):
            strip.alpha_composite(sprite(s, 112), (40 + i * (bw // 9), 4))
        im.alpha_composite(strip, (m, y))
    im.convert("RGB").save(ROOT / "sheets" / "01_orb_state_sheet.png")

# ================= 02 anatomy + tokens =================
def sheet_spec():
    W, H = 2560, 1800
    im = Image.new("RGBA", (W, H), BG + (255,)); d = ImageDraw.Draw(im)
    text(d, (80, 70), "ORB ANATOMY, TOKENS & MOTION", font("display", 60), (237, 237, 237), spacing=6)
    big = Image.open(ORB / "master" / "hero_idle@1024.png").resize((800, 800), Image.LANCZOS)
    im.alpha_composite(big, (140, 220))
    cx, cy, S = 140 + 400, 220 + 400, 800 / 1024
    def call(px, py, tx, ty, title, sub, col=(237, 237, 237)):
        d.line((px, py, tx, ty), fill=col, width=2); d.ellipse((px - 6, py - 6, px + 6, py + 6), fill=col)
        text(d, (tx + (16 if tx > cx else -16), ty - 18), title, font("sansb", 26), col, "la" if tx > cx else "ra")
        text(d, (tx + (16 if tx > cx else -16), ty + 14), sub, font("sans", 21), (150, 150, 158), "la" if tx > cx else "ra")
    R = 256 * S
    call(cx + R * .98 * .707, cy - R * .98 * .707, cx + 560, cy - 300, "Rim", "1.5 px · #FFFFFF · α .97 (dashed = thinking)")
    call(cx - R * .5, cy - R * .5, cx - 560, cy - 300, "Glass body", "#050505 → #1E1F26 highlight, inner vignette")
    call(cx + R * .74, cy + R * .52, cx + 560, cy + 220, "Ember crescent", "#D4142E · ~130° · brand signature (full on idle, 30 % otherwise)", EMBER_HI)
    call(cx - R * 1.12, cy + R * .6, cx - 560, cy + 260, "Soft glow", "state accent, needs per-pixel alpha (no colour key)")
    call(cx - R * .55, cy - R * .62, cx - 560, cy - 20, "Specular", "decoration only, never carries meaning", (160, 160, 170))
    # tokens
    x0, y0 = 1560, 200
    text(d, (x0, y0), "COLOUR TOKENS", font("mono", 26), (130, 130, 140))
    toks = [("void / body", VOID), ("bone / text", BONE), ("ember", EMBER), ("ember-hi", EMBER_HI)] + \
           [(k, v) for k, v in ACCENT.items() if k not in ("hidden", "idle")]
    for i, (k, v) in enumerate(toks):
        x = x0 + (i % 3) * 300; y = y0 + 50 + (i // 3) * 100
        rr(d, (x, y, x + 64, y + 64), 14, fill=v, outline=(60, 60, 70), width=2)
        text(d, (x + 80, y + 4), k, font("sansb", 22), (225, 225, 230)); text(d, (x + 80, y + 34), hexs(v), font("mono", 20), (140, 140, 150))
    # sizes
    y = 760
    text(d, (x0, y), "SIZES (frame = 2 × body)", font("mono", 26), (130, 130, 140))
    for i, (n, px) in enumerate([("1×", 112), ("1.5×", 168), ("2×", 224), ("4×", 448)]):
        d.rectangle((x0, y + 50 + i * 44, x0 + 880, y + 50 + i * 44 + 1), fill=(30, 30, 36))
        text(d, (x0, y + 60 + i * 44), f"{n}  DPI", font("sansb", 22), (225, 225, 230))
        text(d, (x0 + 220, y + 60 + i * 44), f"{px} px frame · {px // 2} px body · {px*68//112} px listening", font("mono", 21), (150, 150, 160))
    # motion
    y = 1010
    text(d, (x0, y), "MOTION", font("mono", 26), (130, 130, 140))
    rows = [("idle", "breathe ±2.5 %, 4 s", "static"), ("listening", "ring radius follows mic level", "ring at level 0.3"),
            ("thinking", "comet 1.6 s / turn, dots 1 s", "dashes frozen"), ("acting", "current dot pulses 1.2 s", "no pulse"),
            ("speaking", "bars follow level, 2 ripples", "bars at 50 %"), ("success", "ripple 0.6 s once", "no ripple"),
            ("error", "shake ±16 px, 0.4 s once", "no shake"), ("appear", "scale .3→1.06→1, 220 ms", "instant")]
    text(d, (x0 + 220, y + 44), "NORMAL", font("mono", 18), (110, 110, 120)); text(d, (x0 + 620, y + 44), "REDUCED MOTION", font("mono", 18), (110, 110, 120))
    for i, (a, b, c) in enumerate(rows):
        yy = y + 76 + i * 44
        text(d, (x0, yy), a, font("sansb", 22), (225, 225, 230)); text(d, (x0 + 220, yy), b, font("sans", 21), (150, 150, 160)); text(d, (x0 + 620, yy), c, font("sans", 21), (150, 150, 160))
    text(d, (80, 1100), "Hit area: whole frame is click-through while an orb shows; the approval card is clickable (DEC-011).", font("sans", 24), (150, 150, 158))
    text(d, (80, 1140), "Default position: bottom-right, 16 px from the work-area edge, remembered after drag, double-click resets.", font("sans", 24), (150, 150, 158))
    # honest-design rules
    text(d, (80, 1260), "DESIGN RULES", font("mono", 26), (130, 130, 140))
    for i, r in enumerate(["Shape carries the meaning; colour only reinforces it (colour-blind safe).",
                           "Black body + thin white rim stays constant so the orb reads on any wallpaper (see sheet 01).",
                           "Ember crescent is brand, never a status. Red status is only ever the cross glyph + tint.",
                           "Mic / screen capture indicators are always shown: listening state may never be hidden.",
                           "Glow needs per-pixel alpha. With a colour-key window use the /flat sprites."]):
        text(d, (80, 1320 + i * 44), "•  " + r, font("sans", 24), (200, 200, 206))
    im.convert("RGB").save(ROOT / "sheets" / "02_orb_anatomy_tokens_motion.png")

# ================= 03 animation strips =================
def sheet_strips():
    rows = [("idle", 8, "breathing · 0.5 s steps"), ("appear", 8, "summon · scale .3 → 1.06 → 1 (220 ms)"),
            ("listening", 8, "mic level 0 → 100 %"), ("thinking", 8, "comet orbit · 0.2 s steps"),
            ("acting", 6, "steps 0/5 → 5/5"), ("speaking", 8, "speech level + ripples"),
            ("success", 6, "ripple 0 → 100 %"), ("error", 8, "shake, once")]
    fw = 220; W = 200 + 8 * fw + 80; H = 180 + len(rows) * (fw + 20)
    im = Image.new("RGBA", (W, H), BG + (255,)); d = ImageDraw.Draw(im)
    text(d, (60, 50), "ANIMATION FRAMES", font("display", 54), (237, 237, 237), spacing=6)
    for r, (n, c, note) in enumerate(rows):
        y = 150 + r * (fw + 20)
        text(d, (60, y + 70), n.upper(), font("display", 30), (237, 237, 237), spacing=2)
        text(d, (60, y + 112), note, font("sans", 17), (140, 140, 150))
        for i in range(c):
            f = Image.open(ORB / "frames" / f"{n}_{i}.png").convert("RGBA").resize((fw, fw), Image.LANCZOS)
            rr(d, (200 + i * fw, y, 200 + i * fw + fw - 6, y + fw - 6), 14, fill=(14, 14, 17))
            im.alpha_composite(f, (200 + i * fw - 3, y - 3))
    im.convert("RGB").save(ROOT / "sheets" / "03_orb_animation_frames.png")

# ================= 04 cards =================
def card(title, summary, target, payload, tier, buttons, hint, handoff=False, hindi=False, editable=False, secs=0.7):
    S = 2; w = 320 * S
    acc = {1: (154, 154, 154), 2: (255, 194, 77), 3: (255, 122, 122)}[tier]
    if handoff: acc = ACCENT["handoff"]
    fs = font("hindi", 26) if hindi else font("sansb", 26)
    lines = wrap(summary, font("hindi", 28) if hindi else font("display", 30), w - 64)
    pl = payload.split("\n") if payload else []
    h = 40 + 70 + (76 if len(buttons) > 3 else 0) + len(lines) * 40 + (46 if target else 0) + (len(pl) * 30 + 40 if pl else 0) + 40 + 76 + 70
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0)); d = ImageDraw.Draw(im)
    d.rounded_rectangle((20, 14, 20 + int((w - 40) * secs), 20), 3, fill=acc + (230,))
    state = "handoff" if handoff else "awaiting_approval"
    im.alpha_composite(sprite(state, 112).resize((96, 96), Image.LANCZOS), (10, 28))
    text(d, (112, 56), "your turn" .upper() if handoff else title, font("mono", 22), (154, 154, 154))
    chip = ("YOUR TURN" if handoff else f"T{tier}" + (" · ALWAYS ASKS" if tier == 3 else ""))
    cw = font("mono", 18).getlength(chip) + 24
    rr(d, (w - 28 - cw, 44, w - 28, 80), 18, outline=acc, width=2); text(d, (w - 28 - cw / 2, 62), chip, font("mono", 18), acc, "mm")
    y = 124
    for ln in lines:
        text(d, (32, y), ln, font("hindi", 28) if hindi else font("display", 30), (237, 237, 237)); y += 40
    if target:
        text(d, (32, y + 4), "→", font("sans", 24), (154, 154, 154))
        text(d, (66, y + 4), target, font("hindi", 24) if hindi else font("mono", 22), (154, 154, 154)); y += 46
    if pl:
        bh = len(pl) * 30 + 24
        rr(d, (28, y, w - 28, y + bh), 12, fill=(20, 20, 22), outline=(38, 38, 42), width=2)
        for i, ln in enumerate(pl): text(d, (44, y + 12 + i * 30), ln, font("mono", 20), acc if tier == 3 else (200, 200, 205))
        y += bh + 16
    y += 8
    def btn(x0, x1, yy, b, kind):
        if kind == "primary": rr(d, (x0, yy, x1, yy + 64), 16, fill=(237, 237, 237)); fc = (5, 5, 5)
        elif kind == "danger": rr(d, (x0, yy, x1, yy + 64), 16, outline=(255, 122, 122), width=2); fc = (255, 122, 122)
        else: rr(d, (x0, yy, x1, yy + 64), 16, outline=(70, 70, 78), width=2); fc = (210, 210, 215)
        text(d, ((x0 + x1) / 2, yy + 32), b, font("hindi", 24) if hindi else font("sansb", 22), fc, "mm")
    main_b = buttons[:3]; extra = buttons[3:]
    bw_ = (w - 56 - 12 * (len(main_b) - 1)) / len(main_b)
    for i, (b, kind) in enumerate(main_b): btn(28 + i * (bw_ + 12), 28 + i * (bw_ + 12) + bw_, y, b, kind)
    for b, kind in extra: y += 76; btn(28, w - 28, y, b, kind)
    text(d, (w // 2, y + 98), hint, font("hindi", 20) if hindi else font("sans", 19), (110, 110, 120), "mm")
    Hh = y + 128
    out = Image.new("RGBA", (w, Hh), (0, 0, 0, 0)); dd = ImageDraw.Draw(out)
    dd.rounded_rectangle((0, 0, w - 1, Hh - 1), 24, fill=(11, 11, 11, 255), outline=acc + (200,), width=2)
    out.alpha_composite(im.crop((0, 0, w, Hh)))
    return out

def sheet_cards():
    P, C_, N = "primary", "ghost", "danger"
    cards = [
        card("apps_open", "Open Google Chrome with your default profile", "Google Chrome", "", 1, [("Approve", P), ("Cancel", C_)], "Enter approves · Esc cancels · say “yes” / “no”", secs=.8),
        card("ui_type", "Type this into the Kimi prompt box", "kimi.com › prompt", '{\n  "text": "summarise this PDF",\n  "send": false\n}', 2,
             [("Approve", P), ("Edit", C_), ("Cancel", C_), ("Allow for session", C_)], "Edit changes only the text field · never the tool", secs=.55),
        card("shell_run", "Run a command in a shell", "./build", '{\n  "command": "rm -rf ./build",\n  "cwd": "~/projects/app"\n}', 3,
             [("Approve", N), ("Cancel", P)], "Red actions show the full payload · no session grant", secs=.35),
        card("login", "Kimi needs a password. I will not read or type it.", "kimi.com › sign in", "", 1, [("I’m done", P), ("Cancel", C_)], "Say “done” when you’ve finished signing in", handoff=True, secs=.9),
        card("apps_open", "क्रोम खोलें (डिफ़ॉल्ट प्रोफ़ाइल के साथ)", "Google Chrome", "", 1, [("मंज़ूर करें", P), ("रद्द करें", C_)], "Enter = मंज़ूर · Esc = रद्द · बोलें “हाँ” / “नहीं”", hindi=True, secs=.7),
    ]
    W = 80 * 2 + 3 * 700 + 2 * 40; 
    H = 220 + max(c.height for c in cards[:3]) + 60 + max(c.height for c in cards[3:]) + 120
    im = Image.new("RGBA", (W, H), (22, 24, 28, 255)); d = ImageDraw.Draw(im)
    text(d, (80, 60), "APPROVAL & HANDOFF CARDS  ·  320 px wide, 12 px radius (shown 2×)", font("display", 46), (237, 237, 237), spacing=3)
    text(d, (80, 130), "Button labels are the exact set card.py issues: Approve · Edit · Cancel · Allow for session (T2 only). T3 never offers a session grant.", font("sans", 24), (160, 160, 170))
    for i, c in enumerate(cards[:3]): im.alpha_composite(c, (80 + i * 740 + (700 - c.width) // 2 if False else 80 + i * 740, 220))
    y2 = 220 + max(c.height for c in cards[:3]) + 60
    for i, c in enumerate(cards[3:]): im.alpha_composite(c, (80 + i * 740, y2))
    im.convert("RGB").save(ROOT / "sheets" / "04_approval_and_handoff_cards.png")
    for n, c in zip(["t1_open_app", "t2_type_text", "t3_shell_red", "handoff_login", "t1_hindi"], cards):
        c.save(ROOT / "cards" / f"card_{n}@2x.png")
        c.resize((c.width // 2, c.height // 2), Image.LANCZOS).save(ROOT / "cards" / f"card_{n}@1x.png")

# ================= 05 desktop mockups =================
def mockup(kind):
    W, H = 1920, 1080
    im = wallpaper(W, H, 5 if kind == "windows" else 9)
    d = ImageDraw.Draw(im)
    # fake app window
    rr(d, (260, 120, 1360, 760), 14, fill=(245, 245, 247, 255)); d.rectangle((260, 120, 1360, 162), fill=(230, 230, 234, 255))
    for i, c in enumerate([(255, 95, 86), (255, 189, 46), (39, 201, 63)]): d.ellipse((282 + i * 28, 134, 298 + i * 28, 150), fill=c)
    for i in range(9): rr(d, (300, 200 + i * 56, 300 + 420 + (i % 3) * 80, 224 + i * 56), 8, fill=(222, 224, 230, 255))
    if kind == "windows":
        d.rectangle((0, H - 56, W, H), fill=(20, 22, 28, 235))
        for i in range(6): rr(d, (860 + i * 56, H - 46, 900 + i * 56, H - 10), 8, fill=(70 + i * 12, 80, 110, 255))
        text(d, (W - 24, H - 28), "10:42", font("sansb", 20), (230, 230, 235), "rm")
        work_b = H - 56
    else:
        d.rectangle((0, 0, W, 34), fill=(14, 14, 18, 240)); text(d, (W // 2, 17), "Sat 12 Dec  10:42", font("sansb", 17), (230, 230, 235), "mm")
        text(d, (18, 17), "Activities", font("sansb", 17), (230, 230, 235), "lm")
        rr(d, (8, 200, 74, 880), 16, fill=(18, 18, 22, 230))
        for i in range(8): rr(d, (20, 218 + i * 80, 62, 260 + i * 80), 10, fill=(70 + i * 12, 90, 120, 255))
        work_b = H - 8
    ox, oy = W - 16 - 112, work_b - 16 - 112
    card_img = Image.open(ROOT / "cards" / "card_t2_type_text@1x.png").convert("RGBA")
    im.alpha_composite(card_img, (W - 16 - card_img.width, oy - card_img.height - 6 + 20))
    # orb sits below the card: show awaiting_approval, like the real flow
    im.alpha_composite(sprite("awaiting_approval", 112), (ox, oy))
    # callouts
    cd = ImageDraw.Draw(im)
    text(cd, (W - 40, 70 if kind == "windows" else 80), "Dracula orb (bottom-right) + approval card", font("sansb", 26), (255, 255, 255), "ra")
    im.convert("RGB").save(ROOT / "sheets" / f"05_desktop_mockup_{kind}.png")

# ================= 06 app icon + tray =================
def squircle(size, n=5.0):
    y, x = np.mgrid[0:size, 0:size].astype(np.float32); c = size / 2
    v = (np.abs((x + .5 - c) / (c - 1)) ** n + np.abs((y + .5 - c) / (c - 1)) ** n)
    return Image.fromarray((np.clip((1 - v) * c * .18 / 1.0 + .5, 0, 1) * 255).astype(np.uint8), "L")
def app_icon(size=1024, bold=False):
    base = Image.new("RGBA", (F, F), (0, 0, 0, 0))
    bgc = Image.new("RGBA", (F, F), (11, 11, 14, 255))
    gl = Image.new("RGBA", (F, F), EMBER + (0,))
    g = np.exp(-np.hypot(XX - F * .78, YY - F * .86) / 260)
    gl.putalpha(Image.fromarray((g * 150).astype(np.uint8), "L")); bgc.alpha_composite(gl)
    base.paste(bgc, (0, 0), squircle(F))
    cv = Image.new("RGBA", (F, F), (0, 0, 0, 0))
    R = 330
    if not bold: oc.glow(cv, R, EMBER, .22, 50)
    oc.body(cv, R); oc.rim(cv, R, scale=2.2 if bold else 1.6); oc.ember(cv, R)
    base.alpha_composite(cv)
    return base.resize((size, size), Image.LANCZOS) if size != F else base
def tray_icon(state, mono=False):
    cv = Image.new("RGBA", (F, F), (0, 0, 0, 0)); R = 400; acc = (255, 255, 255) if mono else ACCENT.get(state, (255, 255, 255))
    if not mono: oc.body(cv, R)
    oc.rim(cv, R, scale=3.4)
    if state == "idle": oc.paint(cv, oc.disc(.14 * R), (255, 255, 255) if mono else EMBER_HI, 1)
    elif state == "listening": oc.paint(cv, oc.ring(R * 1.0 * .62, .16 * R), acc, 1)
    elif state == "thinking": oc.paint(cv, oc.g_dots_wave(R, 0.4) * 1.0, acc, 1)
    elif state == "acting": oc.paint(cv, oc.arc(R * .55, .2 * R, 0, 4.2), acc, 1)
    elif state == "speaking": oc.paint(cv, oc.g_wave(R, .8, .5), acc, 1)
    elif state == "attention": oc.paint(cv, oc.g_bang(R), acc, 1)
    elif state == "error": oc.paint(cv, oc.g_cross(R), acc, 1)
    elif state == "off":
        oc.paint(cv, oc.capsule((F / 2 - .5 * R, F / 2 + .5 * R), (F / 2 + .5 * R, F / 2 - .5 * R), .16 * R), acc, 1)
    return cv
def sheet_icons():
    out = ROOT / "app_icon"
    for s in [1024, 512, 256, 128, 64, 48, 32, 16]:
        app_icon(s, bold=s <= 48).save(out / f"dracula_icon_{s}.png")
    app_icon(1024).save(out / "dracula_icon_1024.png")
    ico = app_icon(256, True); ico.save(out / "dracula.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    mark = Image.open(ORB / "master" / "hero_idle@1024.png"); mark.crop((112, 112, 912, 912)).save(out / "dracula_mark_transparent_800.png")
    tstates = ["idle", "listening", "thinking", "acting", "speaking", "attention", "error", "off"]
    tdir = ROOT / "tray"
    W, H = 2200, 1250
    im = Image.new("RGBA", (W, H), BG + (255,)); d = ImageDraw.Draw(im)
    text(d, (80, 60), "APP ICON, TRAY ICONS & MARK", font("display", 54), (237, 237, 237), spacing=6)
    big = app_icon(480); im.alpha_composite(big, (80, 160))
    x = 620
    for s in [256, 128, 64, 32, 16]:
        ic = app_icon(s, bold=s <= 48); im.alpha_composite(ic, (x, 160 + (256 - s) // 2 + 100)); text(d, (x + s // 2, 160 + 400), f"{s}", font("mono", 20), (130, 130, 140), "mm"); x += s + 50
    text(d, (620, 610), "Small sizes use a bolder rim and no glow so the silhouette survives at 16 px.", font("sans", 22), (150, 150, 158))
    text(d, (80, 700), "TRAY / INDICATOR SET  (colour for Windows & KDE · white mono for GNOME / dark panels)", font("mono", 24), (130, 130, 140))
    for r, (mono, bgc) in enumerate([(False, (28, 30, 36)), (True, (28, 30, 36)), (True, None)]):
        pass
    for i, s in enumerate(tstates):
        col = 80 + i * 262
        for r, (mono, bgc) in enumerate([(False, (36, 38, 46)), (True, (36, 38, 46)), (False, (236, 236, 240))]):
            rr(d, (col, 760 + r * 140, col + 236, 760 + r * 140 + 124), 16, fill=bgc)
            big_t = tray_icon(s, mono)
            for k, sz in enumerate([48, 32, 24, 16]):
                ic = big_t.resize((sz, sz), Image.LANCZOS); im.alpha_composite(ic, (col + 18 + sum([48, 32, 24, 16][:k]) + k * 14, 760 + r * 140 + (124 - sz) // 2))
        text(d, (col + 118, 760 + 3 * 140 + 14), s, font("mono", 20), (170, 170, 180), "mm")
    im.convert("RGB").save(ROOT / "sheets" / "06_app_icon_and_tray.png")
    tdir.mkdir(exist_ok=True)
    for s in tstates:
        for mono in (False, True):
            t = tray_icon(s, mono)
            for sz in (16, 22, 24, 32, 48, 64):
                t.resize((sz, sz), Image.LANCZOS).save(tdir / f"tray_{s}{'_mono' if mono else ''}_{sz}.png")

# ================= 07 logo =================
def logo():
    for name, bgc, fg in [("dark", (5, 5, 5, 255), (237, 237, 237)), ("light", (245, 245, 247, 255), (12, 12, 14)), ("transparent", (0, 0, 0, 0), (237, 237, 237))]:
        W, H = 1800, 560
        im = Image.new("RGBA", (W, H), bgc); d = ImageDraw.Draw(im)
        mk = Image.open(ORB / "master" / "hero_idle@1024.png").convert("RGBA").crop((112, 112, 912, 912)).resize((440, 440), Image.LANCZOS)
        im.alpha_composite(mk, (60, 60))
        text(d, (580, 190), "DRACULA", font("display", 190), fg, spacing=14)
        text(d, (588, 400), "VOICE-FIRST DESKTOP ASSISTANT", font("mono", 34), (212, 20, 46) if name != "light" else (170, 10, 36), spacing=8)
        im.save(ROOT / "brand" / f"logo_horizontal_{name}.png")
    Image.open(ORB / "master" / "hero_idle@1024.png").save(ROOT / "brand" / "logo_mark_1024.png")
    W, H = 2000, 760
    im = Image.new("RGBA", (W, H), (5, 5, 5, 255)); d = ImageDraw.Draw(im)
    text(d, (80, 60), "BRAND", font("display", 54), (237, 237, 237), spacing=6)
    for i, (k, v) in enumerate([("Void", VOID), ("Bone", BONE), ("Ember", EMBER), ("Ember-hi", EMBER_HI)]):
        rr(d, (80 + i * 300, 170, 340 + i * 300, 330), 20, fill=v, outline=(70, 70, 80), width=2)
        text(d, (80 + i * 300, 350), k, font("sansb", 26), (225, 225, 230)); text(d, (80 + i * 300, 388), hexs(v), font("mono", 22), (140, 140, 150))
    text(d, (80, 480), "Type", font("sansb", 26), (225, 225, 230))
    text(d, (80, 530), "Chakra Petch 600  — headings, wordmark (already bundled in the HUD)", font("display", 34), (237, 237, 237))
    text(d, (80, 590), "JetBrains Mono 500  — payloads, tool names, labels (already bundled)", font("mono", 28), (200, 200, 206))
    text(d, (80, 640), "Inter / Segoe UI Variable  — body text.  FreeSans / Noto Sans Devanagari — Hindi.", font("sans", 28), (200, 200, 206))
    text(d, (80, 690), "Replaces the cyan JARVIS arc-reactor identity (assets/logo.svg, HUD “holographic” default theme).", font("sans", 24), (212, 20, 46))
    im.convert("RGB").save(ROOT / "sheets" / "07_brand.png")

def tokens():
    t = {"geometry": {"body_px": 56, "listening_px": 68, "rim_px": 1.5, "frame_px_1x": 112, "master_px": 1024},
         "colors": {"void": hexs(VOID), "bone": hexs(BONE), "ember": hexs(EMBER), "ember_hi": hexs(EMBER_HI),
                    "accent": {k: hexs(v) for k, v in ACCENT.items()}},
         "states": {k: {"label": v[0], "cue": v[1], "meaning": v[2]} for k, v in META.items()},
         "motion_ms": {"appear": 220, "idle_breathe": 4000, "thinking_turn": 1600, "success_ripple": 600, "error_shake": 400, "idle_dismiss": 8000},
         "card": {"width_px": 320, "radius_px": 12, "bg": "#0B0B0B", "text": "#EDEDED", "dim": "#9A9A9A", "amber": "#FFC24D", "danger": "#FF7A7A"}}
    (ROOT / "orb" / "orb_tokens.json").write_text(json.dumps(t, indent=2, ensure_ascii=False))

if __name__ == "__main__":
    for dname in ["sheets", "cards", "app_icon", "tray", "brand"]: (ROOT / dname).mkdir(exist_ok=True)
    tokens(); sheet_states(); sheet_spec(); sheet_strips(); sheet_cards(); mockup("windows"); mockup("linux"); sheet_icons(); logo()
    print("B ok")
