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
