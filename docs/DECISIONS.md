# Decisions

Every change to a locked choice, and every new dependency, gets an entry here with the date, the reason, and what it replaces. Format: `DEC-<n> <date> <title>`, then `Decision:`, `Reason:`, `Replaces:`, `Revisit if:`.

---

## DEC-001 2026-11-30 JARVIS is the host; PyGPT is a donor library

**Decision:** Dracula is a fork of JARVIS. All new code runs inside JARVIS's process model — one asyncio core, its FastAPI/WebSocket gateway, its orchestrator, its policy engine, its tool registry, its React HUD. PyGPT is read as a source of specific subsystems and those files are adapted or copied into `src/jarvis/` under their MIT headers. PyGPT is never a dependency, is never imported, and never runs alongside Dracula.

**Reason:** Two projects running side by side would mean two security boundaries, two settings stores, two credential stores, and a bridge between them. That bridge is exactly the seam that produces the injection and privilege-escalation defects the Task Contract exists to prevent. JARVIS already implements roughly 60 % of the specification's M1/M2/M5 — risk tiers, taint tracking, argument-based escalation, outcome verifiers, undo stack, fast-path matching, a two-stage wake word, speech engine fallback chains, memory, the kill hotkey, and `doctor`. Building the Task Contract on top of an existing policy engine is a thin layer; building it beside a second engine is a new engine.

**Evidence (read from source, not yet run):**

| Factor | Evidence |
|---|---|
| Safety design already matches the spec | `policy.py`: `Tier` T0–T3, `decide()` with taint, `is_sensitive_path`, `classify_shell` |
| Tool metadata is already typed | `tools/registry.py`: `Tool` carries `tier`, `taints`, `classify`, `sensitive`, pydantic `args_model` with `extra="forbid"` |
| Verifiers exist | `outcome_verify.py`, `tools/verification_tools.py` |
| Undo exists | `confirmation.py`: `UndoStack`, `ConfirmationGate` |
| Fast path exists | `fast_path.py`: 122 lines, English regex, returns `Match(tool, args, spoken)` |
| Wake word exists | `wake.py`: openWakeWord ONNX plus a faster-whisper second stage, listening window, calibration |
| Speech engines exist | `speech.py`: nine STT engines and eight TTS engines in fallback chains |
| Kill switch exists | `hotkeys.py` on its own thread, calling `Orchestrator.cancel()` |
| Size is workable | about 21 000 Python lines against PyGPT's about 656 000 |
| Where JARVIS is weak | no Linux host (`host._impl = None`), English-only wake and speech |
| Where PyGPT is weak for this job | no Task Contract, no orb, no always-on assistant shape, heavily chat-centred |

**Replaces:** the earlier "greenfield `src/dracula/`" layout implied by `docs/plan/SPEC.md`. The specification's modules are built as `src/jarvis/dracula/`, and the package keeps the name `jarvis` until T10.6.

**Revisit if:** T6.1's flip gate fails — if the Linux port of the host seam cannot start the core and run three tools, the host switches to PyGPT and JARVIS's `policy.py`, `outcome_verify.py` and `fast_path.py` are ported into a PyGPT plugin. Also revisit if upstream JARVIS never publishes a licence file and its author does not respond (see DEC-002).

**Not yet verified:** this decision rests on reading the code, not on running it. T0.2 runs the baseline on this machine and T0.4 runs PyGPT once per operating system; both results are recorded in `STATUS.md` and may amend this entry.

---

## DEC-002 2026-11-30 Dracula is not redistributed until the upstream licence exists

**Decision:** Dracula is used personally and is not published or distributed in any form while the JARVIS licence question is open.

**Reason:** JARVIS's README badge and text both claim MIT, but the repository contains no `LICENSE` file and therefore no copyright holder granting the grant. A badge is not a licence. Copying a work without a grant is personal use at best.

**Replaces:** nothing. This is the first licence position recorded.

**Revisit if:** the upstream author adds an MIT `LICENSE` file, or replies to the issue opened in T0.3 granting permission. Until then any JARVIS-derived module that has to be shared is reimplemented clean-room from `docs/plan/SPEC.md`.

**Action:** T0.3 creates `LICENSE` for the new work and `THIRD_PARTY_NOTICES.md` naming PyGPT's MIT text and every file copied from it, and opens an upstream issue asking for a `LICENSE` file. The issue link is recorded in `STATUS.md`.

---

## DEC-003 2026-11-30 Both source repositories are used; PyGPT is a subsystem donor, not a three-file reference

**Decision:** PyGPT supplies ten reusable subsystems to Dracula, not the three files named in the original work order. Each is read, and adapted or copied under its MIT header with an entry in `THIRD_PARTY_NOTICES.md`:

| Subsystem | PyGPT path | Dracula task |
|---|---|---|
| Linux pointer and keyboard injection ladder (`ydotool` → `evdev`/uinput → `wtype` → `XTEST` → `pynput`), session-type detection, keysym and evdev tables, normalised-coordinate conversion | `plugin/cmd_mouse_control/worker.py` | T6.1, T6.4, T8.3 |
| Subprocess sandbox: isolated uv venv, native tool environment, checksum-verified downloads, Windows job-object limits | `core/sandbox/` | T10.1 |
| Shell command allowlist and read/write path confinement; prompt-injection guard wording | `core/security/security.py` | T1.2, T1.7, T6.2, T9.3 |
| PySide6 tray, DPI pre-initialisation, global shortcuts, distribution-type detection | `ui/tray.py`, `ui/main.py`, `core/platforms/platforms.py`, `core/access/shortcuts.py` | T4.2, T6.5, T10.5 |
| Three interchangeable microphone backends behind one interface | `core/audio/capture.py`, `core/audio/backend/` | T2.2, T7.1 |
| Whisper local provider with resident-memory accounting | `provider/audio_input/openai_whisper_local.py` | T2.1, T2.2, T10.2 |
| Voice-intent JSON contract for model-based recognition | `core/access/voice.py` | T9.1, T9.2 |
| Agent workflow event stream with a redacting serialiser | `core/agent_workflow/` | T4.1, T4.2 |
| Packaging: PyInstaller specs, Inno Setup, AppImage, snap, desktop file, checksum scripts | `windows.spec`, `linux.spec`, `AppImageBuilder.yml`, `snap/`, `bin/` | T10.5 |
| MCP OAuth and connector abstraction — reference only, JARVIS already has `mcp_oauth.py` | `plugin/mcp/`, `core/connectors/` | not scheduled |

**Reason:** the original work order named three donor files. Reading the repository shows that Linux input injection, subprocess sandboxing and end-user packaging — three areas where JARVIS has nothing at all — already exist there as working, MIT-licensed code. Adapting them is less code and fewer new dependencies than writing them, which is the first rung of the method.

**Explicitly not adopted from PyGPT:** its host role, its agent loop, its chat UI, its plugin registry, and the `llama-index` / `chromadb` / `litellm` / `openai-agents` stack. That is about 60 % of its lines and about 40 heavy transitive dependencies, against a release gate that requires a clean install and a first voice command within ten minutes.

**Replaces:** the assumption in the original work order that PyGPT is only a read-only reference for three files.

**Revisit if:** a copied subsystem's licence or API turns out to conflict with Dracula's requirements, or if a copy proves heavier than a short original implementation.

---

## DEC-004 2026-11-30 `scripts/` is tracked; the donor folders are not

**Decision:** Dracula's `.gitignore` no longer ignores `scripts/`. It additionally ignores `JARVIS-master/`, `py-gpt-master/`, `project_info__1.md` and `project_info__2.md`.

**Reason:** upstream JARVIS ignores `scripts/`, but the work order puts `scripts/eval_stt.py` there in T2.5, and later stages add other runnable checks. An ignored directory would silently drop those files from every commit. The two donor directories and the exploration notes are working material, not part of the product; keeping them out of the repository means `git status` stays honest about what Dracula actually is, and no PyGPT code can drift in without going through `THIRD_PARTY_NOTICES.md`.

**Replaces:** the inherited `.gitignore` from JARVIS, unchanged since the fork.

**Revisit if:** T10.5 packaging needs a `scripts/` entry that is genuinely a build artefact and belongs in the ignore list instead.

---

## DEC-005 2026-12-04 The orb is pywebview + a Pillow-rendered spec, not a PySide6 window

**Decision:** T4.2's orb is built in `src/jarvis/dracula/orb/` as three separable pieces, none of which needs a display:

| Piece | What it does | Why it is separate |
|---|---|---|
| `spec.py` | The look: 56 px, `#050505`, 1.5 px white border, per-state tint and non-colour cue | The numbers in the plan, in one place, testable |
| `motion.py` | Critically-damped springs and per-state motion profiles | Pure functions of time; a 60 fps animation costs a microsecond in a test |
| `render.py` | `render(state, t) -> PIL.Image`, plus reduced motion | Offscreen render is what T4.2's "Done when" actually asks for |
| `position.py` | Remembered position, clamped to the screen | Survives a resolution change; no Qt event loop |

The window itself is shown by the host that already exists (pywebview, DEC-001) as a second, small,
frameless, always-on-top, taskbar-hidden window pointed at the orb's own HUD route. It connects to the
same gateway with the same token, so the orb and the console are one client, not two.

**Reason:** This is rung 5 of the ladder — the dependency is already installed. The tree's UI is a
React HUD inside pywebview; adding PySide6 would mean a second GUI toolkit, a second event loop, a
second DPI story and roughly 200 MB of wheels, to draw a 56 px circle that Pillow and a browser
canvas both already draw. T4.2's own acceptance criteria are "offscreen render test for every state"
and "appear within 150 ms in a budget test with fake events" — both are properties of the spec, the
springs and the state machine, and both are *easier* to prove without a window toolkit in the way.

**Replaces:** the PySide6 choice in `docs/plan/Project plan.md` §2 and §9, and the PySide6 line in
DEC-003's donor table. PyGPT's `ui/tray.py` DPI pre-initialisation is no longer a donor for T4.2,
because there is no Qt DPI to pre-initialise. Its tray code remains a donor for T6.5/T10.5.

**Revisit if:** the orb cannot meet the 150 ms appear budget through the webview (a cold WebView2
window is slower than a Qt widget), or if click-through on Windows turns out to be impossible in
pywebview — the plan's orb is click-through except on itself. In that case the fallback is a small
Qt window that renders the *same* `spec`/`motion`/`render` modules, so the tests and the state
machine are unaffected by the swap.

---

## DEC-006 2026-12-09 Dependency stack recorded as built

**Decision:** SPEC §30 lists the stack actually used (pywebview, Pillow, uiautomation, edge-tts).

**Reason:** the spec named tools never adopted.

**Replaces:** PySide6, pywinauto, Piper, Silero, rapidfuzz rows.

**Revisit if:** T9.1 needs fuzzy matching.

---

## DEC-007 2026-12-09 Audit log is an HMAC chain with an anchored head

**Decision:** HMAC with a keyring key, plus a head anchor in the credential store.

**Reason:** a plain hash chain cannot detect truncation of the newest rows.

**Replaces:** "SHA-256 hash chain" in SPEC §6.4.

**Revisit if:** the credential store is unavailable.

---

## DEC-008 2026-12-09 Stage 2 gate split into text (2a) and spoken (2b)

**Decision:** 2a is met in text mode; 2b waits for recorded speech (T7.2).

**Reason:** the gate's wording is about text mode; Hindi speech is a separate, measured failure.

**Replaces:** the single Stage 2 gate.

**Revisit if:** real recordings change the picture.

---

## DEC-009 2026-12-09 macOS is inherited, non-gating code

**Decision:** keep it unless T10.2 removes it; its CI job does not gate releases.

**Reason:** macOS is a v1 non-goal (SPEC §1.4); the self-guard title rule broke its test.

**Replaces:** nothing.

**Revisit if:** a macOS port becomes a goal.

---

## DEC-010 2026-12-05 The orb window is made transparent by a colour key, not `transparent=True`

**Decision:** `OrbWindow` adds `WS_EX_LAYERED` to the window's extended style and calls
`SetLayeredWindowAttributes` with `LWA_COLORKEY` on `#00ff00`, and the page paints that same colour as
its background. pywebview's `transparent=True` stays passed but is not what produces the effect.

**Reason:** `transparent=True` does not make the window transparent on Windows, and that was measured
rather than assumed. pywebview's `platforms/winforms.py` only sets WebView2's
`DefaultBackgroundColor = Color.Transparent`; it never sets `WS_EX_LAYERED`, `TransparencyKey` or
`AllowTransparency` on the form. Reading the created window's extended style returned `0x8050008` —
NOACTIVATE, APPWINDOW, CONTROLPARENT and TOPMOST, with **no** layered bit — so Windows had no
per-pixel alpha to composite and the rectangle behind the orb was solid. DEC-005's own note that
"the page background is transparent" was therefore describing the page, not the window. A colour key
is the other documented way to get the same visual result on an ordinary window, and it needed no new
dependency: two Win32 calls through the `ctypes` already in use.

Three pixel probes were needed before the answer was trustworthy, and each failure is worth recording
because each looked like a reading: a desktop copy cannot see a layered window at all (the orb is
simply absent from it); `PrintWindow` returns the *window's* render, where transparent reads as a dark
grey that is indistinguishable from a dark box; and `PrintWindow`'s alpha byte comes back uniformly
255 because it composites onto the device context instead of preserving per-pixel opacity. Only
reading the window's own style bits answers the question.

**The cost, stated plainly.** A colour key is exact-match, so it cannot antialias. The orb is drawn on
a fully transparent canvas and keying is lossless for it, but the approval card in the same window is
a 12 px rounded rectangle whose corners and 1 px border are blends — those will pick up a green fringe
where they meet the key. That is a regression against T4.3's verified card rendering and it is
recorded in `STATUS.md` rather than hidden. It is still better than the alternative it replaced, which
was a solid rectangle behind the orb.

**The key colour was chosen by measurement, not by eye.** Magenta (`#ff00ff`) was the first choice and
would have punched a one-pixel hole in the `thinking` state, which draws exactly that colour
mid-animation. Sampling every state across four animation phases (2,291 distinct colours) found lime
(`#00ff00`) absent, and `tests/dracula/test_orb_transparency.py` re-runs that check so a new look
cannot quietly reintroduce the problem.

**Replaces:** the implied claim in DEC-005 and in `orb/window.py`'s docstring that passing
`transparent=True` makes the region around the orb see-through on Windows.

**Revisit if:** pywebview gains real per-pixel transparency on WinForms (check for `WS_EX_LAYERED` or
`TransparencyKey` in `platforms/winforms.py`), in which case the key should be removed rather than
layered on top — the card fringe goes away with it. Also revisit if the card fringe is judged
unacceptable in use, in which case the card needs its own opaque-background window rather than sharing
the orb's.

---

## DEC-011 2026-12-09 The orb is click-through; the approval card is not

**Decision:** The orb window sets `WS_EX_TRANSPARENT` while it is drawing the orb and clears it
before the approval card is drawn. `OrbWindow.render` and `OrbWindow.render_card` are the two calls
that make the switch, because they are the two places that know which surface is about to be on
screen; there is no separate mode flag for a caller to forget to update.

**Reason:** The window is a 118x68 rectangle even though the orb is a circle, and the region around
the circle is transparent but still a window: Windows sends mouse clicks to it. `WS_EX_TRANSPARENT`
makes the whole rectangle transparent to the mouse, which removes that dead zone. It cannot be left
on unconditionally, because the approval card's Approve/Edit/Cancel buttons are in that same window
and would stop receiving clicks. The alternative was a per-pixel `WM_NCHITTEST` handler, which means
owning the window's message loop instead of borrowing pywebview's; that is the riskiest piece of
Win32 in the project for the least valuable result.

**The cost, stated plainly.** A click-through orb cannot be dragged, because the drag gesture starts
with a mouse-down on the orb. Dragging was built at the same time (DEC-011 records it in
`test_orb_position_roundtrip.py`) and works only while the window is not click-through - in practice,
while a card is shown. If that is a real problem in use, the next step is a small interactive drag
handle (a visible grip that is not click-through), not a window-procedure subclass.

**Also decided:** the drag gesture is hand-built rather than `easy_drag=True`. pywebview's easy-drag
moves a transparent frameless window in visible jumps on Windows; the page reports
`screenX/screenY` through a narrow `js_api` adapter and the window moves by the pointer's
screen-space delta from the drag origin, so its own motion is not fed back into the next delta.
`remember()` is called once on release, not on every move.

**Replaces:** the open DEC-005 / `STAGE4-REMAINING.md` item "decide click-through", and the
"dragging is not implemented" note in `orb/window.py`.

**Revisit if:** a user reports that click-through blocks a gesture they need, or if pywebview gains a
supported per-pixel hit-testing hook that does not require owning the message loop.

---

## DEC-012 2026-12-12 Reject Open Interpreter 01 integration (Integration Stage 4)

**Decision:** Do **not** embed or import Open Interpreter `01` (`0.0.14`, inspected in `01-main.zip`). Retain Dracula's existing wake-word, push-to-talk, `faster-whisper`, `edge-tts`, and orb feedback stack.

**Reason:** Evaluation against `AGENT_INTEGRATION_PLAN.md` §6.5:
1. Missing voice pattern vs Dracula: Dracula already implements continuous wake/STT listening, hold-to-talk (`ptt.py`), visible microphone/orb state (`OrbController`), barge-in/kill switch (`<200 ms`), and spoken reply routing.
2. Licence & runtime mismatch: `01-main/software/pyproject.toml` declares `license = "AGPL"` and `python = ">=3.10,<3.12"`, incompatible with Dracula's `>=3.12,<3.13` runtime and licensing policy.
3. Safety posture: `01`'s README explicitly warns that it is experimental and lacks basic safeguards.

**Replaces:** the open Stage 4 evaluation item in `AGENT_INTEGRATION_PLAN.md`.

**Revisit if:** a concrete voice latency or streaming-audio gap is measured on real human recordings (`T7.2`) that cannot be solved cleanly inside `wake.py` / `speech.py`.

---

## DEC-013 2026-12-12 Isolate Browser Use 1.0.12 in `.venv-browser-use` (Integration Stage 2)

**Decision:** Pin Browser Use at `1.0.12` (MIT, inspected in `browser-use-main.zip`) inside a separate `.venv-browser-use` subprocess worker (`BrowserUseAdapter` + `browser_use_worker.py`) instead of installing it into Dracula's main environment.

**Reason:** `browser-use==1.0.12` pins `pydantic==2.14.3`, `pydantic-ai-slim==2.66.0`, `google-genai==2.34.0`, `browser-harness==0.1.16`, and `mcp==2.3.0`. Isolating it keeps Dracula's core clean when optional specialists are not installed, enforces local `Browser('chromium', captcha_solver=False)` with `allowed_domains` and `web_search=False`, bounds execution via `timeout_seconds` + `host.kill_tree`, and redacts secrets.

**Replaces:** any proposal to add `browser-use` directly to `pyproject.toml`.

**Revisit if:** a user opts in to installing `.venv-browser-use` and requires live multi-page web research.

---

## DEC-014 2026-12-12 Isolate Microsoft UFO² in `.venv-ufo2` on Windows only (Integration Stage 3)

**Decision:** Run Microsoft UFO² (`UFO-main.zip`, MIT, Python `3.10 | 3.11`) only inside an isolated Windows worker environment `.venv-ufo2` (`UFO2Adapter` + `ufo2_worker.py`), never inside Dracula's Python `3.12` environment and never on Linux/macOS.

**Reason:** UFO²'s `ufo/README.md` specifies Python `3.10 | 3.11` and Windows UIA/Win32/WinCOM APIs. Process isolation preserves Dracula's `>=3.12,<3.13` runtime, enforces `self_target` refusal on Dracula's HUD/approval UI, requires explicit `approval_grant_id` for `delete`/`install`/`spend`/`auth_grant`/`send_external`, and ensures a worker crash or timeout cannot crash Dracula.

**Replaces:** any proposal to import `ufo` directly into `src/jarvis/`.

**Revisit if:** UFO² ships official Python 3.12 support and a documented narrow IPC API.

---

## DEC-015 2026-12-12 Deterministic routing (`classify_route`) & ULTRON reference-only disposition (Integration Stages 1 & 7)

**Decision:** Route user commands deterministically between `dracula_tools`, `browser_use`, and `ufo2` in `src/dracula/dracula/integrations/router.py` before fast-path `open`/`copy` templates swallow complex multi-step requests, and keep `ULTRON-main` as a **design reference only** (never imported or embedded).

**Reason:** Simple single-app or URL commands stay on `dracula_tools` fast path / LLM tools with zero external overhead, while multi-page browser or multi-app Windows tasks are bounded by `SpecialistRequest` contracts (`contract_id`, `allowed_domains`, `allowed_apps`, `allowed_effects`, `run_bounded`, and `OutcomeVerifier`). From ULTRON, only schema hygiene (`strip_declaration_meta`) and trailing-punctuation URL normalization (`normalise_web_url`) were adapted cleanly.

**Replaces:** any proposal to merge ULTRON's action loader or let an LLM pick execution engines directly.

**Revisit if:** deterministic rules prove insufficient for a measured benchmark category.

---

## DEC-016 2026-12-13 Canonical optional extras, Linux lockfile, and unified 0.8.0 version (Phases C0.2, C0.3, C0.7)

**Decision:** Keep `easyocr` as the canonical optional dependency for the `ocr` extra (leaving `pytesseract`/`paddleocr` as fallback imports if user-installed), gate `openwakeword` in `[project.optional-dependencies]` off `sys_platform == 'linux'` for Python 3.12 (`tflite-runtime` lacks cp312 Linux wheels) so Linux `x86_64` is included in `[tool.uv] environments`, generate `requirements.txt` from `pyproject.toml` via `scripts/gen_requirements.py`, and align `pyproject.toml`, `ui/package.json`, and `dracula.__version__` (`importlib.metadata`) on `0.8.0`.

**Reason:** Previously `uv.lock` excluded Linux completely (`C0.3`), `pyyaml` and several optional packages were undeclared (`C0.2`), and `pyproject.toml`/`package.json` (`0.1.0`) disagreed with `dracula.__version__` (`0.8.0`, `C0.7`).

**Replaces:** Manual edits to `requirements.txt`, excluding Linux from `[tool.uv] environments`, and hardcoded `__version__`.

**Revisit if:** Phase `C5.1` replaces `openwakeword` with a cross-platform Python 3.12 wake engine or PyPI publishes `cp312` `tflite-runtime` wheels.

---

## DEC-017 2026-12-13 Disable LLM source-code self-repair by default (Phase C2.10)

**Decision:** Keep `FaultLog`, `FaultHandler`, and `Healer.recover` / `recover_all` service watchdogs active, and gate `selfheal.propose` / `selfheal.apply` behind `settings.advanced.self_repair = false` (`config.DEFAULT_SETTINGS`) ahead of eventual removal once supervisor + chaos resilience stabilizes.

**Reason:** Having an LLM generate patches against the running application's own Python source is an unnecessary self-modification surface and is not a substitute for process supervision, `TaskSupervisor`, and bounded recovery.

**Replaces:** Unconditional `selfheal.propose` / `apply` dispatch on `gateway.py` HUD requests.

**Revisit if:** Never re-enabled automatically; `selfheal` LLM patching will be deleted once C2.1–C2.7 chaos soak metrics are confirmed.


---

## DEC-018 2026-12-13 Pillow-only 4x analytic orb renderer driven by orb_tokens.json (Phase C4.1)

**Decision:** Port the visual design in `design/tools/orb_core.py` (obsidian body, top-left glass specular sheen, lower-right `#D4142E` ember crescent at 100% idle / 30% non-error active / 0% error, dashed rim + typing dots for thinking, 4-corner approval arcs, 5-bar speaking waveform, dotted inner ring for handoff, step progress arc for acting) directly into `src/dracula/core/orb/render.py` using Pillow at 4× supersample, loading colours, rim ratio, labels, and timings from `design/orb/orb_tokens.json` inside `spec.py`.

**Reason:** Avoids adding `numpy` as a required core runtime dependency while reproducing the exact design tokens, subpixel edge antialiasing, reduced-motion static fallbacks, and continuous float audio-level responsiveness inside the 16 ms frame budget.

**Replaces:** Unbranded basic circle/3-bar orb renderer (`T4.2` v1) that lacked `orb_tokens.json` loading and the Dracula ember crescent device.

**Revisit if:** frame timing profiles show Pillow 4× exceeds the 16 ms budget on low-power Linux hardware, in which case pre-rendered `design/orb/png/` sprites can be cached per state at startup.


---

## DEC-019 2026-12-13 Two-stage VAD + wake verification and API-first STT/TTS (Phase C5.1–C5.4)

**Decision:** Replace continuous Whisper transcription of every microphone utterance with a **two-stage wake pipeline**: (1) `core/vad.py` (`VoiceActivityDetector`) + lightweight acoustic/openWakeWord/voiceprint spotter gates silence and non-wake speech, and (2) ONLY when a candidate fires does `wake.py` send a capped 1–2 s audio window to `SpeechToText` verification (`GeminiSpeechToText`, `OpenAIWhisperSTT` with Hinglish code-switch prompts, `DeepgramSTT`, or `LocalWhisperSTT` fallback). Elevate official API TTS (`OpenAI`/`ElevenLabs`/`Deepgram`/`Groq`) and local `piper`/`system` voices ahead of unofficial `edge_tts` in `TTS_FALLBACK_ORDER` and warn in `doctor.py` when `edge_tts` is active.

**Reason:** Eliminates idle Whisper CPU burn, works cleanly on Linux Python 3.12 without `tflite-runtime`, gives accurate bilingual EN/HI/Hinglish recognition using a single `GEMINI_API_KEY` (or Groq/OpenAI/Deepgram keys), respects `privacy_mode="local"`, and enforces <=200 ms barge-in via `speech.stop()`.

**Replaces:** Unconditional `edge_tts` first priority in `TTS_FALLBACK_ORDER` and continuous Whisper transcription on unverified utterances.

**Revisit if:** Native-speaker audio recordings (`T7.2`) and 2h false-wake benchmarks (`T7.3`) justify shipping a compiled `dracula.onnx` default model in `packs/wake/`.


---

## DEC-020 2026-12-13 Use AppImage (not Flatpak) for Linux binary distribution (Phase C6.5)

**Decision:** Package standalone Linux builds using PyInstaller (`packaging/linux.spec`), `packaging/dracula.desktop`, `packaging/io.dracula.assistant.metainfo.xml`, and `packaging/icons/` wrapped as an **AppImage**, instead of shipping a Flatpak bundle.

**Reason:** Dracula requires direct host access to X11 `wmctrl`/`xclip`/`python-xlib`, AT-SPI2 (`pyatspi`), PulseAudio/PipeWire (`wpctl`/`pactl`), `playerctl`, `brightnessctl`, `xdg-open`, systemd user units, and user-selected project directories — all of which Flatpak sandboxing restricts or forces behind runtime portal prompts. Maintainers build the AppImage with `packaging/build_linux.sh`.

**Replaces:** Open packaging format choice in `02_IMPLEMENTATION_PLAN.md` C6.5.

**Revisit if:** Linux desktop portals expose full AT-SPI2 accessibility trees and background shortcut bindings uniformly across GNOME, KDE, and wlroots.


---

## DEC-021 2026-12-13 Manual verified releases only; no silent background auto-updater (Phase C9.3)

**Decision:** Dracula distributes desktop builds strictly as explicit user-triggered archives (`packaging/build_windows.ps1` -> signed zip, `packaging/build_linux.sh` -> `.tar.gz` / `AppImage` + optional GPG `.asc` signature) and clean local removal (`scripts/uninstall.py`), without an unverified background self-updating downloader or `pip`/shell auto-exec loop.

**Reason:** Automatically downloading and replacing executables at runtime widens the attack surface, violates Dracula's `ALWAYS_CONFIRM` (`install`) safety boundary, and would redistribute upstream JARVIS code while `T0.3` / `DEC-002` (upstream `LICENSE`) remains open. Signed releases + deterministic installers ensure every update requires explicit user consent and verification.

**Replaces:** Undecided updater choice in `02_IMPLEMENTATION_PLAN.md` C9.3.

**Revisit if:** Upstream publishes an explicit MIT `LICENSE` file and release artifacts have an authenticated signing channel (Sparkle / MSIX / PGP-signed AppImageUpdate).


---

## DEC-022 2026-12-14 Add `pytest-randomly` to dev dependencies (R1.5)

**Decision:** Add `pytest-randomly>=3.16` to `[dependency-groups] dev` in `pyproject.toml` (dev/CI only; not shipped in runtime `dependencies`).

**Reason:** Fixed-order test execution hid leaked global `tools.context` settings (`test_email_tools_explain_missing_setup` failed under `--randomly-seed=1` and `=3`). Randomizing test order in CI surfaces state leaks immediately.

**Replaces:** Unseeded fixed-order-only pytest runs in `ci.yml`.

**Revisit if:** Never; keeping tests order-independent is permanent hygiene.


---

## DEC-023 2026-12-14 Remove default `hey_jarvis` ONNX wake download; default to two-stage VAD + "Dracula" verification (R3.1)

**Decision:** Remove automatic loading and downloading of `hey_jarvis*.onnx` from `wake._model_files()`, `wake.ensure_models()`, and `wake.load_model()` (`include_jarvis_alias=False` by default). Keep `Dracula`'s two-stage `VoiceActivityDetector` (`core/vad.py`) + bounded <= 2 s `SpeechToText` verification for `"Dracula"` / `"ड्रेकुला"` as the default wake pipeline, and load `dracula*.onnx` from `DATA_DIR / "wake"` or `packs/wake/` once a real 2-hour false-trigger gate (`wake_gate.yaml`, `T7.3`) is passed.

**Reason:** Default `openwakeword` training dependencies (`openwakeword`, `torch`, `onnx`) are optional/uninstalled in standard runtime builds (`DEC-019`) and shipping an unmeasured synthetic `.onnx` placeholder without 2 hours of real background audio (`T7.2` / `T7.3`) would violate the `<1 false wake per 2 hours` gate and `AGENTS.md` §5 honesty rules. Meanwhile, silently downloading/running `hey_jarvis` as the default trigger broke Dracula's brand contract.

**Replaces:** Implicit `hey_jarvis` ONNX model download/load fallback in `src/dracula/wake.py`.

**Revisit if:** Real 2-hour room recordings (`T7.2`) and synthetic + real training data produce a verified `packs/wake/dracula.onnx` passing `core/wake_model.py` (`T7.3`).


---

## DEC-024 2026-12-23 Switch HUD to `pnpm` and add optional Rust `cdylib` native accelerator (`native/dracula_accel`)

**Decision:** Migrate `ui/` from `npm` to **`pnpm@9.6.0`** (`ui/pnpm-lock.yaml`) and add a zero-external-dependency Rust `cdylib` crate at `native/dracula_accel/` (built cleanly with `cargo build --release` via `scripts/build_native.py` into `src/dracula/core/_native/`) loaded transparently via `dracula.core.accel` with pure-Python/NumPy fallbacks, plus static body/ember layer caching in `core/orb/render.py`.

**Reason:** Keep Dracula's verified Python safety core (`ContractGate`, taint tracking, 68 tools, Win32/UIA, voice, 2,200+ tests) intact while fixing measured CPU bottlenecks: 1080p 60 fps border rendering (`16.74 ms/frame` in NumPy), 4× Pillow orb rendering (`22.74 ms/frame`), RGBA->BGRA premultiplication, and continuous `int16` PCM VAD window scanning (`struct.unpack` list allocations), while accelerating HUD installs with `pnpm`.

**Replaces:** `npm`/`package-lock.json` for `ui/` and pure-NumPy/Python inner loops in `border.py`, `layered.py`, and `vad.py`.

**Revisit if:** Cloud/offline workflows later require shipping a separate native wheel via `maturin` or GPU shader composition.


---

## DEC-025 2026-12-23 Full pure-Rust + Tauri v2 + React (`pnpm`) backend migration (retaining Python as legacy)

**Decision:** Migrate Dracula's backend (`44,543` lines across `211` Python files) to a **100% pure-Rust** Cargo workspace under `rust/` paired with a **Tauri v2** desktop shell (`rust/src-tauri/`) hosting the existing **Node.js (`pnpm`) + React 19 + TypeScript** HUD (`ui/`). Retain `src/dracula/` intact as legacy reference code until every subsystem reaches verified Rust parity. Go may be introduced only where a specific protocol/tool genuinely needs it. Language packs (`packs/*.yaml`) and the Chrome MV3 extension (`extension/`) are reused verbatim.

**Reason:** Eliminate Python runtime/GIL overhead, PyInstaller bundling weight, and dual-language maintenance across desktop overlays, audio math, security gates, and HTTP/WebSocket serving, targeting a single native binary with native `windows-rs`/X11 overlays and zero Python dependency at runtime.

**Replaces:** Python/FastAPI/uvicorn/pywebview runtime as the target production backend (retained as legacy code under `src/dracula/` during migration). `native/dracula_accel` remains available for the legacy Python runtime and its pure-Rust kernels are reused inside `rust/`.

**Revisit if:** A specific ML/OS capability (e.g. offline local wake-word training) has no viable Rust crate or cloud equivalent.


---

## DEC-026 2026-12-26 Add NVIDIA NOCA as an opt-in third specialist adapter (`core/integrations/noca.py`)

**Decision:** Add `NocaAdapter` as an optional Windows-only third specialist engine alongside `browser_use` and `ufo2`, invoked strictly via `wsl.exe -d Ubuntu --exec noca` (never through a shell), disabled by default, blocked under `privacy_mode="local"`, and always gated on explicit Dracula approval (`Tier.T3`, cloud-screenshot warning). Never pass `--approve-tools`, relay pending feedback requests to Dracula's approval UI, call `task stop` on timeout/cancel, and fail closed on unknown statuses. Fix `router.py` runner dispatch to use an engine-keyed dict and add `"specialists"` boolean validation in `gateway.py`.

**Reason:** NOCA enables long multi-app desktop chains when WSL2 Ubuntu + Docker Desktop + OpenSSH controllers are installed, but it sends screenshots to cloud providers and runs PowerShell outside Dracula's tool allowlist. Keeping it opt-in and approval-gated preserves Dracula's security boundary. Meanwhile, Dracula's built-in multi-step tool loop already uses `NVIDIA_API_KEY` directly via `https://integrate.api.nvidia.com/v1` with zero heavy downloads.

**Note on enforcement limits:** Dracula's domain, app, and step limits are **not** enforced inside NOCA's sandbox. Corrected guide fixes (valid `cosign` v3.1.3 URL, `https://integrate.api.nvidia.com`, `--os windows`, `noca router start`, firewall `RemoteAddress 172.16.0.0/12`, per-session API key) are documented in `docs/INSTALL.md`.

**Revisit if:** NOCA adds native Windows hosting without WSL2/Docker or a verified JSON schema fixture from a live WSL2 run.

---

## DEC-027 2026-12-26 Prefer built-in multi-step orchestration, sandbox playbook training, and bridge TTS over mandatory NOCA downloads

**Decision:** Keep `NocaAdapter` (`DEC-026`) opt-in and off by default, and deliver long-task reliability, safe multi-step learning, and spoken replies directly inside Dracula:
1. Add a deterministic, in-memory `SandboxDesktopEnv` + data-only `PlaybookStore` (`src/dracula/core/playbook_trainer.py`, CLI `scripts/train_playbooks.py`) storing verified multi-step tool-chain playbooks in `data/playbooks.json` (strictly outside `src/` via `assert_learning_path_safe`, secrets redacted, `protected_file_hashes` verified unchanged per `AGENTS.md` §3.10).
2. Expose `speak`, `stop_speech`, `playbook_hints`, and `playbook_record` in `src/dracula/rust_bridge.py` (reusing existing `speech.say()` + `ack.speak()` fallback and `speech.stop()` for kill switch / barge-in).
3. Wire `PyBridge` client methods into `dracula-server`: default `max_steps` raised `12 -> 25` (clamped `1..=100`), consecutive identical-failure stuck-loop guard (`2` fails -> abort cleanly), `bg_task.step` progress events, periodic milestone speech on long runs, spoken answers / approval questions / completion / failure updates (respecting `settings.voice.speak` and `barge_in`), immediate async `stop_speech` on cancel, playbook hint injection (guidance only; never bypasses `ContractGate`), and automatic recording of verified `>= 2`-step traces.

**Reason:** Running NOCA live on this PC requires ~3.3–3.8 GB of downloads (Docker Desktop reinstall, Ubuntu WSL2, `cosign`, `noca`, ~2.4 GB sandbox image) plus Admin PowerShell OpenSSH setup and 20–40 GB recommended disk, and sends screenshots to cloud outside Dracula's allowlist. Reusing Dracula's existing 70-tool bridge and `speech.py` adds zero new dependencies and works immediately with the verified `GEMINI_API_KEY` and `NVIDIA_API_KEY`.

**Replaces:** Silent Rust desktop turns, the `max_steps` ceiling of `20`, and relying on NOCA downloads as the sole path for multi-step desktop chains.

**Revisit if:** Live multi-app GUI tasks consistently fail with Dracula's 70 tools and the user opts into installing Docker Desktop + WSL2 Ubuntu + OpenSSH for NOCA.
