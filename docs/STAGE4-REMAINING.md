# Stage 4 — what is left, and exactly how to finish it

Written 2026-12-06, when Stage 5 was started. Everything in Stage 4 that can be done from a
keyboard is done. **What remains needs a person, a decision, or a gesture that was never built.**
This file exists so that work is not lost in `Status.md`'s prose, and so each item has a concrete
command rather than an intention.

Order matters: item 1 unblocks items 2 and 3.

---

## 1. Run the live check — this is T4.5, and nothing else can close it

**Why it cannot be automated.** T4.5's definition is *"Stage 4 end to end, watched by a person"*.
The pixels are already measured — captured from the real window with `PrintWindow`, corner pixel
exactly the key colour, orb centre `(12, 17, 20)`. What no capture can answer is whether it looks
right on *your* desktop, over *your* wallpaper, at *your* DPI.

**Do this:**

```
uv run python scripts/orb_live_check.py
```

**Before you press Enter**, click into Notepad and start typing. The orb must not steal your cursor
when it appears. If the cursor jumps, that is a finding — say so at the prompt.

It walks, in order, with 4 seconds each and a question after every one:

| Step | What you should see | What a failure means |
|---|---|---|
| idle | black circle, thin white border, **your wallpaper around it** | a green or black square = the colour key failed on this desktop |
| listening | orb grows, outer ring pulses with level | static ring = the level is not reaching the frame |
| thinking | bright arc orbits the border | |
| acting | arc slows, `1/3` counter inside | |
| speaking | concentric ripples from the centre | |
| handoff | slow pulse, "your turn" label | |
| success | **check mark** | a plain breathing circle = the success fix did not take |
| error | **shake and cross** | a plain circle = the error fix did not take |
| approval card | 320 px dark card, exact action, the path notes.txt | a small orb instead = the card is not reaching the window |
| card answered | orb returns at normal small size | a stretched card = the window was not resized back |
| dismissal | after ~8 s idle, shrinks away by itself | staying on screen = the dismissal timer is not armed |

**Known, not a bug:** the card's rounded corners show a thin **green fringe**. That is DEC-010's
measured cost — a colour key cannot antialias. Do not report it as new; it is already in
`docs/DECISIONS.md` and has a corner pixel (1, 255, 0) recorded as evidence.

**When it finishes**, it prints `REPORTED: ...` if you flagged anything and exits 1. Record the
outcome in `Status.md` T4.4 with the date and what you saw. If everything passed, T4.4 moves to
`verified` and Stage 4's only open item becomes item 2 below.

`--dry-run` lists the walkthrough without opening a window, if you want to see it before running it
for real. `--pause 1.5` multiplies every hold if 4 seconds is too fast to read and look.

---

## 2. Decide on click-through (DEC-005) — a decision, not code

**The state of it.** The orb window is a real rectangle (118 x 68 at minimum on Windows, measured).
The circle is drawn inside it and the rest is punched out with a colour key, so it *looks* like a
circle — but Windows still treats the whole rectangle as the window. Anything under that invisible
area cannot be clicked.

**Why it was not just done.** The fix is WS_EX_TRANSPARENT on the window, which makes the *entire*
window click-through — including the circle. That trades one problem for a worse one: the approval
card's Approve button would stop being clickable. Per-pixel hit-testing needs a custom
WM_NCHITTEST handler, which means owning the window's message loop rather than borrowing
pywebview's.

**The options, and what each costs:**

| Option | Effect | Cost |
|---|---|---|
| A. Leave it | the invisible corners of the orb swallow clicks; the card works | a 118x68 dead zone in the corner of the screen |
| B. WS_EX_TRANSPARENT on the orb only, off while a card is shown | orb never blocks a click; card stays clickable | ~15 lines, one state check; the orb itself becomes unclickable, which is fine because dragging is also missing |
| C. Custom WM_NCHITTEST over the punched-out region | fully correct | a ctypes subclass of the window proc; the riskiest thing in the orb and the least valuable |

**Recommendation: B.** It is small, it removes the only user-visible defect, and it composes with
item 3 (a click-through orb cannot be dragged anyway, so nothing is lost by making it click-through
until dragging exists). Record the choice in `DECISIONS.md` as DEC-007 either way, so the next person
knows it was decided and not overlooked.

**Done 2026-12-09 as DEC-011.** Option B was implemented, with the trade-off that now matters
recorded: dragging was built at the same time, so a click-through orb cannot be dragged while the
style is active. If that is a problem in use, the next step is a small interactive drag handle, not
a window-procedure subclass.

---

## 3. Build dragging — the half of "position remembered" that is missing

**The honest state.** The *saving* half is built and tested: `OrbWindow.on_move` is injected,
`remember()` uses `position.moved` to ignore clicks and one-pixel wobbles, `reset_position()` is the
escape hatch, and `_orb_position_writer` is wired in the entry point. Fifteen tests in
`tests/dracula/test_orb_position_roundtrip.py` close the store -> reader -> placement loop.

**Nothing calls `remember()`, because there is no drag.** `easy_drag=False` in `page()` with the
reason already written down: pywebview's easy-drag moves a transparent frameless window in visible
jumps on Windows. So the feature is half-alive — a remembered position is honoured on start, but no
gesture can produce one.

**Steps, in order:**

1. Add a mousedown/mousemove/mouseup handler to `page()`'s script that reports the pointer delta to
   Python through a `js_api` bridge — not `easy_drag`. The page already has a `js_api`-shaped seam
   for `setFrame`/`ready`.
2. In `OrbWindow`, add `begin_drag()` / `drag_by(dx, dy)` / `end_drag()`; `end_drag` calls
   `remember()`. Move the window with `window.move(x, y)` on each delta, which is what
   `reposition` already does.
3. The delta must be computed in *screen* coordinates, not page coordinates — a window that moves
   under the pointer must not feed its own movement back into the next delta, or the drag
   accelerates. Compute from GetCursorPos, not from the event's clientX.
4. Add double-click -> `reset_position(primary_screen())`, which the plan asks for and
   `reset_position` already supports.
5. Tests: a fake window records the moves; assert `remember()` fires once at `end_drag` and not
   during the drag, that a 1 px wobble saves nothing, and that a double-click calls `reset_position`.
   Extend `test_orb_position_roundtrip.py` rather than adding a file — the loop is already there.

**Do not** enable `easy_drag` as a shortcut. The jumps are measured and visible; that is why it is
off.

---

## 4. Get a person to click one approval card

**Why it is listed separately.** T4.3's card is drawn and its pixels are checked — 1,523 distinct
colours in the real window, body (11,11,11), accent (255,194,77). Every key and every voice word
in four languages is tested. **But a rendered card is not a card somebody used.** The difference
that matters is whether the buttons are where your finger goes, and no test can tell you that.

**Do this:** run `uv run python scripts/card_states.py` to see the six rendered cards and compare
them to what you expect, then trigger a real approval in the app (say something that needs
confirmation) and click Approve, then Edit, then Cancel, once each. Record the result on T4.3.

---

## 5. Hear the audio level (T4.1)

`dracula/levels.py` computes a real per-window RMS envelope from the WAV that is actually playing,
and `speech.play` reports it. The number is measured, not invented. Nobody has heard the orb's ring
pulse *with* a voice and judged whether it tracks what they hear. That is a two-minute check during
item 1 — the `listening` step prints "outer ring pulses with the level".

---

## What is **not** remaining, so nobody re-opens it

- The transparency key. Measured, decided (DEC-010), and the cost is stated.
- Start at login. Seven tests, pythonw.exe, --background, HKCU only, no HKLM.
- The eight unreachable-face defects. Guarded by `test_orb_states_reachable.py`, which was itself
  verified by removing the fix and watching it fail.
- The dismissal. Implemented, and the dismissable set is deliberately narrow.
- The position round trip. Built; only the drag *gesture* is missing (item 3).
- The live check's own correctness. Four stimulus defects were found and fixed; six tests replay the
  step list through the real controller so they cannot come back.

---

## Definition of done for Stage 4

1. `scripts/orb_live_check.py` run by a person, all steps confirmed, result in `Status.md` -> T4.4
   `verified`.
2. DEC-007 recorded — click-through chosen or deferred, with the reason.
3. Dragging built and tested, or explicitly deferred in `Status.md` with the reason.
4. One card clicked by a person -> T4.3 `verified`.

Items 1 and 4 need you. Items 2 and 3 are engineering and can be done without you.
