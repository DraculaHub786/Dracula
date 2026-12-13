# Dracula Orb — Design Guide

Everything here is reproducible: `design/tools/orb_core.py` (renderer), `build_a.py` (sprites + frames), `build_b.py` (sheets, cards, icons). Run `python build_a.py && python build_b.py` (needs `numpy`, `pillow`; fonts are read from the HUD's `node_modules/@fontsource`, Inter and FreeSans — adjust paths at the top of `build_b.py`).

## Concept
A **dark glass sphere with a thin white rim** — exactly the repo's spec (56 px body, `#050505`, 1.5 px rim, 56→68 px when listening) — plus one brand device: the **ember crescent**, a thin crimson eclipse on the lower-right. It is the "Dracula" in the dot and is *never* a status colour. State is carried by **shape first, colour second** (colour-blind safe, as `spec.py` already demands).

## States
| State | Shape cue | Accent | Meaning |
|---|---|---|---|
| idle | solid rim, full ember crescent, slow breathing | ember glow | summoned, waiting; leaves after 8 s quiet |
| listening | double ring, body grows 56→68 px, outer ring tracks mic level | `#7FD8FF` | mic open |
| thinking | **dashed rim**, orbiting comet arc, three typing dots | `#C9A8FF` | planning |
| acting | step dots (filled/current/pending) + progress ring | `#9DFFC4` | tool running n/N |
| speaking | 5-bar waveform + ripples | `#FFE29A` | reading a reply |
| awaiting_approval | "!" + four corner marks, static | `#FFC24D` | needs yes/no, never auto-dismisses |
| handoff | open-hand glyph + dotted inner ring | `#FFD97A` | password/OTP/CAPTCHA is yours |
| success | check + one ripple | `#8FFFB0` | verified outcome |
| error | cross + red-tinted body | `#FF7A7A` | failed / could not verify |
| hidden | transparent frame | — | window exists, draws nothing |

## Files
| Path | Use |
|---|---|
| `design/orb/png/<state>@{112,168,224,448}.png` | transparent sprites **with glow** (needs per-pixel alpha windows) |
| `design/orb/flat/<state>@{112,224}.png` | **no glow** — for colour-key/legacy windows |
| `design/orb/master/*@1024.png` | masters, hero for onboarding/HUD |
| `design/orb/frames/<state>_<n>.png` | 256 px animation frames (idle×8, appear×8, listening×8, thinking×8, acting×6, speaking×8, success×6, error×8) |
| `design/orb/orb_tokens.json` | geometry, colours, labels, motion timings — load this instead of hard-coding |
| `design/cards/card_*@{1x,2x}.png` | approval (T1/T2/T3), handoff, Hindi cards |
| `design/app_icon/` | `dracula.ico`, PNG 16–1024, transparent mark |
| `design/tray/tray_<state>[_mono]_<16..64>.png` | indicator set (colour + white mono) |
| `design/brand/` | horizontal logos (dark/light/transparent), 1024 mark |
| `design/sheets/01..07*.png` | review sheets: states, anatomy+tokens+motion, frames, cards, desktop mockups (Windows/Linux), icons+tray, brand |

Frame = 2 × body (112 px frame for the 56 px orb). Listening needs the larger of the two; keep the window at the listening size or resize it when the state changes.

## Rules
1. Never rely on colour alone. Never remove the rim.
2. The mic/screen-capture indicator (listening) is mandatory and must not be hideable.
3. Glow requires per-pixel alpha; with a colour-key window use `/flat`.
4. Reduced motion: use the static fallback column in sheet 02; honour the OS setting.
5. Small sizes (≤48 px) use the bold-rim variants, no glow.
6. The ember crescent is brand only: 100 % on idle, 30 % on other states, never used for errors.

## Known limits of this design pass
* Designed and rendered offscreen; **not yet seen on a real Windows/X11 desktop** (that is task C4.9 / T4.5).
* The hand glyph is a simple vector; a designer may want to refine it.
* The app icon's squircle is a superellipse approximation; Windows and Linux icon shapes differ — adjust per platform guidelines if needed.
