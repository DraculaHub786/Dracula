# Dracula — Completion Plan (for the implementing agent)

You are finishing **Dracula**: a voice-first, safety-bounded desktop assistant (Windows + Linux), English/Hindi/Hinglish, running on **API-based models now** and a **lightweight local model later**. Read `01_AUDIT_REPORT.md` first; every task below references its defect IDs (D-xx).

This plan has no calendar. Work is ordered by **dependency and gates**, not by time. Do not start a phase until the previous gate passes.

---

## 0. Operating rules (binding)

1. **`Dracula/AGENTS.md` still governs.** Its safety rules (Task Contract, no credentials, send-word, verify-then-report, kill switch ≤200 ms, no `chrome_run_js`/free shell, learning never edits `src/`) are not negotiable. Where this plan seems to conflict, AGENTS.md wins and you record the conflict in `STATUS.md`.
2. **Honesty ledger.** Report each result as exactly one of: `passed`, `failed`, `unavailable (why)`, `blocked`. Never convert "unavailable" into "passed". Items needing a human or real hardware stay `unit-tested only` until a person confirms.
3. **Ponytail ladder** for every change: needed at all → already in repo → stdlib → platform → installed dep → one line → minimal code. New dependencies need a `docs/DECISIONS.md` entry and a pin.
4. **Write the failing check first**, then the fix. Verify a new guard by temporarily removing the fix and watching it fail.
5. **No stubs that pretend.** Unfinished code raises `NotImplementedError("<task id>")`. Mocks live in tests only.
6. **Tests never touch the real machine** (temp dirs, fakes, no real network).
7. **Small commits**, `type(scope): summary` + task ID. Update `STATUS.md` after each task (state, evidence command + result, next action).
8. **Never edit** `policy.py`, `secrets.py`, `selfheal.py`, `config.py`, `tools/registry.py`, `__main__.py` *through the self-repair mechanism*; you may edit them by hand when a task here names them.
9. This plan uses new task IDs `C<phase>.<n>` to avoid clashing with the ledger's `T*` IDs. Where a `C` task closes a ledger task, say so.

### Global definition of done (the project is finished when all hold)

* `uv run pytest -q` → **0 failed, 0 errors** on **Windows and Linux** (skips only with an explicit, justified marker). HUD `npm test` and `npm run build` clean. `ruff check src tests` clean.
* `dracula --doctor` shows **0 FAIL** on a machine with a display, mic and network, on both OSes; every WARN has an actionable message.
* The **chaos suite** (phase C2) passes: killing any one component never loses the assistant for more than one restart cycle and never leaves a run in an unknown state.
* With only a Gemini key (or any one supported provider key) set, a fresh install completes the flagship scenario in text mode and in voice mode.
* The orb ships from the supplied designs on both OSes (or documents the degraded Wayland mode), and a human has watched it react (T4.5).
* No `jarvis` identifier remains except in an explicit migration shim and in `THIRD_PARTY_NOTICES.md`.
* `STATUS.md` shows every row `verified` or an explicit human-gated `unit-tested only` with the check a person must perform.

---

## Phase C0 — Make the floor solid (tests, dependencies, known bugs)

**Gate:** full suite green on both OSes; clean-venv install works from the lockfile; doctor runs.

| ID | Task | Files / steps | Done when |
|---|---|---|---|
| C0.1 | **Fix `httpx`/`httpx2` (D-01).** Replace `import httpx` with `import httpx2 as httpx` in `location.py`, `tools/weather_tools.py`, `tests/dracula/test_pairing_flow.py`. Add a test that imports every module under `src/` in a clean venv. | grep for bare `httpx`. | `weather_get` returns data against a fake transport; import-all test passes. |
| C0.2 | **Declare every dependency (D-02).** Add to `pyproject.toml`: required core `pyyaml`; extras `docs` (`pypdf`, `python-docx`, `python-pptx`, `openpyxl`, `fpdf2`), `media` (`yt-dlp`), `telephony` (`twilio`), `ocr` (`pytesseract` or `paddleocr` — pick one, record DEC), `tray` (`pystray` on Linux, core on Windows if used), `tts-local` (`piper-tts`). Lazy imports must raise a clear `ToolError("install extra X")`, never `ModuleNotFoundError`. Regenerate `requirements*.txt` **from** `pyproject.toml` (script, no hand edits). | `scripts/gen_requirements.py`. | A CI step fails if `requirements.txt` differs from generated output. |
| C0.3 | **Lockfile for Linux.** `uv.lock` excludes Linux because of `tflite-runtime`. Make `openwakeword` an optional extra with the ONNX backend only, or replace the wake engine (C5.1), then add Linux to `[tool.uv] environments` and re-lock. | `pyproject.toml`, `uv.lock` | `uv sync --locked` succeeds on ubuntu-latest and windows-latest. |
| C0.4 | **Triage the 21 failing tests** (table in audit §2.1). Windows-only tests get `@pytest.mark.skipif(sys.platform != "win32", reason=…)`; OS-assuming tests get per-OS parametrisation (use `sys.platform` branches like `test_capabilities.py` already does); `playwright` and `playwright install chromium` go into the Linux CI job; investigate `test_prompt_dictation.py` and `test_self_target.py::test_a_control_in_another_process_passes` as *real* failures first. | | Suite green on Linux. |
| C0.5 | **Root-cause D-04.** Find the module-level state shared across `Orchestrator` instances (start with `orchestrator.py`, `integrations/router.py`, `contract.py`, `caps.py`, `verifier`); make it per-instance. Add a regression test that runs the cancel test **after** the routing tests via a parametrised fixture, and a pytest plugin check (`pytest-randomly` or `-p no:randomly` toggled in CI) so ordering bugs surface. | | Passes alone, in file order, and in random order ×5. |
| C0.6 | **Hotkey classification on Linux (D-11).** Add `super+l`, `ctrl+alt+l`, `ctrl+alt+f1..f12`, `ctrl+alt+backspace` to a refused/T3 table for X11; keep `win+l` T1/T2 mapping consistent with the existing macOS/Windows choice; document in `docs/SECURITY_CHECKLIST.md`. | `tools/desktop.py` or wherever `ui_hotkey` lives. | Test per OS. |
| C0.7 | **Version single-source.** Make `__version__` derive from `importlib.metadata`; set one version in `pyproject.toml`; `package.json` mirrors it via a CI check (D-07). | | `dracula --version` equals `pyproject`. |
| C0.8 | **Valid JSON logs (D-08).** Use `json.dumps` in a `logging.Formatter` subclass; keep redaction; logger name → `dracula`. Add a test that parses every line of a sample log. | `__main__.py` (hand edit allowed). | `jq` can parse a real log. |
| C0.9 | **CI repair.** Matrix: `windows-latest` + `ubuntu-latest` as **gating**, macOS non-gating (DEC-009). Linux job runs the same pytest invocation as Windows with browsers installed, under `xvfb-run`. Update stale comments. Cache `uv` and `npm`. Add `ruff`, `tsc`, `pytest`, HUD tests, doctor, health-check boot, and `scripts/check_no_jarvis.py` (starts as warning). | `.github/workflows/ci.yml` | Both gating jobs green on a PR. |
| C0.10 | **Repo hygiene quick wins.** Delete `placefiles.py` (D-13) and its docs references; fix `.env.example` text about bundled ZIPs (D-12) — say "run `scripts/setup_local_specialists.py`, which downloads/extracts"; remove duplicate stub files `SPEC.md` and `initial task.md`; update `AGENTS.md` paths from `src/jarvis/` to `src/dracula/`. | | No dead references (link-check script). |

---

## Phase C1 — Rename and rebrand completely

**Gate:** `scripts/check_no_jarvis.py` passes in strict mode; an existing user's data migrates without loss.

| ID | Task | Detail |
|---|---|---|
| C1.1 | **Flatten the package.** `src/dracula/dracula/*` → `src/dracula/core/` (or promote modules to `src/dracula/`). One mechanical commit (moves only), one commit for import fixes. Keep `git mv` so history follows. Update `hatch` wheel config, tests, scripts, PyInstaller specs. |
| C1.2 | **Environment variables.** Introduce `DRACULA_*` equivalents for every `JARVIS_*` (`PORT`, `DATA_DIR`, `TOKEN`, `DEV`, `ROOT`, `KEY_*`, `WAKE_DEBUG`, `SOUND`, `SELFHEAL_CHECK`, `DOCTOR_WRITE`). Read new first, old second with a one-time deprecation warning. |
| C1.3 | **Data migration.** On first start: if `data/jarvis.db`/`jarvis.log` exist and `dracula.db` does not, copy (never move) to the new names after a `PRAGMA integrity_check`; keyring service `jarvis` → `dracula` (read old, write new, leave old). Test with a fixture DB. |
| C1.4 | **Strings, docs, UI.** Replace remaining `jarvis` text in `src/` (58 files), `ui/` (87 hits, `package.json` name), `README.md` (logo alt, title, tool counts), docs. Default assistant name stays user-configurable; default becomes "Dracula". Wake aliases updated. |
| C1.5 | **Apply the brand.** Replace `assets/logo.svg`, `assets/logo.ico` with the supplied `design/app_icon/*` and `design/brand/*`. Make the Dracula palette (`#050505`, `#EDEDED`, ember `#D4142E`) the HUD default theme in `ui/src/styles.css` tokens; keep the cyan "holographic" theme as an optional theme. Replace screenshot PNGs with fresh ones (remove 5 MB of JARVIS-era shots). |
| C1.6 | **Doc consolidation.** Keep: `README.md`, `AGENTS.md`, `STATUS.md` (trim: move per-task prose into `docs/ledger/T*.md`, keep the table + next action at top), `docs/DECISIONS.md`, `docs/INSTALL.md`, `docs/SECURITY_CHECKLIST.md`. Move `PRD.md`, `CONTEXT.md`, `Project plan.md`, `AGENT_INTEGRATION_PLAN.md`, `FEATURE_IDEAS.md` into `docs/archive/` with a one-line header each. |

---

## Phase C2 — Crash resistance and self-recovery (the core of "works without errors")

**Gate:** the chaos suite passes; a 60-minute soak with fault injection ends with no leaked threads/tasks/processes and a healthy `/api/health`.

### C2.A Architecture

```
dracula (launcher)  ──►  supervisor  (tiny, stdlib-only, never imports heavy deps)
                         ├── core      (FastAPI/uvicorn, orchestrator, providers, audit)   restart: backoff
                         ├── shell     (HUD window, pywebview)                              restart: backoff
                         ├── orb       (overlay process, reads state over loopback WS)      restart: immediate
                         └── voice     (wake/STT/TTS, mic)  – optional child, isolatable    restart: backoff + safe mode
```

Rationale: a native crash in audio/ONNX/WebView must not kill the core; the orb must keep showing *error* even when the core is down.

| ID | Task | Detail / acceptance |
|---|---|---|
| C2.1 | **Supervisor process** `src/dracula/supervisor.py`. Spawns children with `subprocess`, monitors via exit code **and** heartbeat (`GET /api/health` every 2 s for core; JSON lines on a pipe for voice/orb). Restart with exponential backoff + jitter (0.5 s → 30 s). **Crash-loop breaker:** >5 crashes in 120 s → enter **safe mode** (start core only, optional subsystems off, orb red, notification with the reason, `doctor --bundle` written). Windows: launch via `pythonw`, job object so children die with the parent; Linux: `prctl(PR_SET_PDEATHSIG)`. `dracula` entry point starts the supervisor; `dracula core|shell|orb|voice` run a child directly. |
| C2.2 | **Single instance + free port.** Lock file with PID and start time (stale-lock detection); if `47821` is taken, pick the next free port and write it to `control.json`; HUD, orb, CLI triggers read it. Existing `tray.summon_running_copy()` keeps working. |
| C2.3 | **Process-wide error hooks** (`dracula/crash.py`, installed by every child): `sys.excepthook`, `threading.excepthook`, `loop.set_exception_handler`, `faulthandler.enable(file=data/crash/fault-<pid>.log)`, `signal` handlers for SIGTERM/SIGBREAK for graceful shutdown. All feed `FaultLog` with redaction. |
| C2.4 | **`TaskSupervisor`** replacing every bare `create_task`: `spawn(name, coro_factory, restart=Backoff(...), critical=bool)`. Keeps strong references, logs failures, restarts with backoff, exposes state to `/api/health`. Migrate: `_telemetry_loop`, `_probe_loop` (**fixes D-03**), `_heal_loop`, scheduler, bg_runner, telegram, mcp servers, ambient watch, timers (**fixes D-05**). A lint test greps for `asyncio.create_task(` outside the supervisor. |
| C2.5 | **Thread watchdogs.** Wake listener, hotkey thread, tray, clipboard monitor each publish a heartbeat; `Healer.recover` generalises beyond the wake word to *all* registered services (restart callable + `max_restarts` + backoff + give-up → fault + safe-mode flag). |
| C2.6 | **Run journal (write-ahead).** Table `run_journal(run_id, step, state, args_hash, ts)`: written *before* each tool call and updated after. On start, any run in `running` becomes `interrupted`, the orb/HUD says so, the user hears one sentence ("I was interrupted while doing X; I did not retry it"). **Never auto-retry** non-idempotent tools (anything with an effect in `{send, delete, spend, install}`); idempotent reads may resume if the user says so. |
| C2.7 | **Database robustness.** `PRAGMA user_version` migrations table replacing `_migrate`; `PRAGMA integrity_check` + `quick_check` on boot; automatic rotated backup (`VACUUM INTO`) daily and before every migration; on corruption: move aside, restore latest backup, tell the user. Atomic writes (`tmp` + `os.replace` + fsync) for every JSON state file (`faults.json`, `control.json`, settings kv). |
| C2.8 | **Provider resilience** (see C3) wired into the same supervisor health model. |
| C2.9 | **Per-tool and per-run guarantees.** Every tool call gets a hard timeout from its declaration (default 30 s) enforced by `asyncio.timeout` or, for blocking work, a killable subprocess (`sandbox.py` exists — extend). `RunBudget` (tokens/steps/wall time) already exists in `caps.py`: assert a test that a runaway loop is stopped and reported. Kill switch: assert **≤200 ms** from trigger to speech stop and tool cancel, including specialist subprocesses (extends D-04 test). |
| C2.10 | **Disable LLM self-repair by default, then remove.** Keep `FaultLog` and `Healer.recover`. Gate `propose/apply` behind `settings.advanced.self_repair=false`; plan its deletion once C2.1–C2.7 pass. Record `DEC-0xx`. |
| C2.11 | **Boot-time self-check and degraded modes.** `dracula --doctor` runs in-process at start (fast subset, <1 s); each failure maps to a named degraded mode (no mic → text only; no TTS → card only; no provider → local rules only; no display → CLI triggers). The HUD/orb show the mode; the assistant never silently pretends. |
| C2.12 | **Crash reports.** `dracula --doctor --bundle` writes a zip: redacted logs, `faults.json`, versions, doctor JSON, last 50 audit rows (no payloads), `faulthandler` logs. Never contains keys or audio. |
| C2.13 | **Chaos suite** `tests/chaos/` (marker `chaos`, run in CI nightly + before release): (a) SIGKILL the core mid-run → supervisor restarts, run marked interrupted, orb shows error then idle; (b) kill the voice child → text path unaffected, voice returns; (c) provider returns 429 / 500 / hangs / malformed JSON tool args / truncated stream; (d) disk full on DB write; (e) corrupt DB file; (f) port taken; (g) clock jump; (h) 1,000 rapid kill-switch presses; (i) websocket flood from a hostile origin; (j) tool that sleeps forever. Each asserts the invariant "no unhandled exception, no zombie process, `/api/health` recovers, audit chain still verifies". |

---

## Phase C3 — API-model readiness and the local-model contract

**Gate:** the same scenario suite passes against each configured provider using recorded fixtures, and against a live key where one is set; a stub local provider plugs in without touching the orchestrator.

| ID | Task | Detail |
|---|---|---|
| C3.1 | **No pinned model IDs.** Remove `gemini-2.5-flash` defaults (D-04/§4.1). Discover models at runtime (router already probes), rank by capability metadata (tool-calling, context window, modalities, latency measured by `bench`), persist the choice, and show it in Settings. Keep a *fallback list* in one data file (`providers/models.yaml`) that CI checks monthly against each vendor's models endpoint (`scripts/check_models.py`, non-gating warning). |
| C3.2 | **Native Gemini adapter** (`providers/gemini_native.py`) behind `Provider`. Keep the OpenAI-compat path as fallback. Normalise: tool-call schema, parallel tool calls, streaming deltas, safety-block responses, usage metadata. |
| C3.3 | **Provider contract tests.** One parametrised suite (`tests/providers/contract/`) every provider must pass using recorded HTTP fixtures (`respx`/`httpx2` mock transport): plain text, streamed text, one tool call, two parallel tool calls, tool error round-trip, refusal, truncated stream, 429 with `Retry-After`, 5xx, timeout, invalid JSON arguments, oversize context. |
| C3.4 | **Resilience layer in `Router`:** per-provider **circuit breaker** (closed/open/half-open), retry with exponential backoff + jitter honouring `Retry-After`, **hedged fallback** to the next provider on first-token timeout, idempotency guard (never replay a request after a tool with side effects has begun), token/cost ledger per day with a user-set cap and an audible stop. |
| C3.5 | **Tool-argument safety net.** Provider output is untrusted: validate against the pydantic arg model; on failure send **one** repair turn containing only the validation error; then give up with a spoken explanation. Add fuzz tests with garbage, huge, nested and Unicode-trick arguments. |
| C3.6 | **Replace the regex `model_ladder`** with routing by task class: `command` (rule engine, no LLM), `chat/short` (fast tier), `plan/multi-step` (smart tier), `vision`, `speech`. Escalate on *measured* failure (tool-arg validation failure, verifier fail, user "no/wrong") not on reply wording. Keep tier names so the HUD still maps. |
| C3.7 | **Prompt-injection regression pack.** Extend `injection.py` tests with a corpus (web text, filenames, window titles, clipboard, email bodies, DOM snapshots) proving none widens a Task Contract. Run against each provider fixture. |
| C3.8 | **Local model contract** — implement now, fill later. Add `providers/local.py` with id `dracula-local`, speaking the OpenAI-compatible HTTP API (llama.cpp server / Ollama / LM Studio all do) **and** declaring capabilities in a small struct: `{tool_calling: bool, json_mode: bool, ctx: int, modalities: [...], tasks: ["intent","stt","wake_verify","summarise","chat"]}`. The router uses capabilities to decide *which tasks* the local model owns; default `tasks=[]` so nothing changes until the model is added. Document in `docs/LOCAL_MODEL.md`: how to add, how to benchmark with `scripts/model_sweep.py`, the acceptance bar (intent accuracy ≥ the API baseline on `eval/` golden packs, latency budget, memory budget). The `fast_local` tier already exists; wire it to this provider. |
| C3.9 | **Privacy modes verified.** `local` blocks every cloud call (STT/TTS/vision included); add a test that any attempted outbound host in `local` mode fails. |
| C3.10 | **Secrets.** Add an encrypted-file fallback when no OS keyring exists (D-09): `cryptography` Fernet, key derived from a machine-bound secret plus optional passphrase; clearly flagged weaker in `doctor`. Keep keyring first. `.env` stays a development convenience only. |

---

## Phase C4 — Orb and brand implementation (designs are supplied)

**Gate:** each state renders from the supplied tokens on Windows and X11 with per-pixel alpha, click-through works, and a human confirms (T4.5).

Design assets: `design/orb/png/*`, `design/orb/flat/*`, `design/orb/frames/*`, `design/orb/orb_tokens.json`, sheets 01–03. Read `03_ORB_DESIGN_GUIDE.md`.

| ID | Task | Detail |
|---|---|---|
| C4.1 | **Port the design into `orb/render.py` + `spec.py`.** The supplied generator (`design/tools/orb_core.py`, numpy + Pillow, analytic anti-aliasing) is the reference. Either vendor its logic (preferred, keep Pillow-only to avoid new deps: replace numpy fields with `ImageDraw` at 4× supersample, as the current renderer does) or pre-render a sprite atlas from `design/orb/png/` at build time and animate by frame index + audio-level buckets. Pick one in a DEC entry. `spec.py` takes colours, rim ratio, ember crescent and timings from `orb_tokens.json`. |
| C4.2 | **Per-pixel-alpha windows** (replaces the colour key, closes DEC-010's fringe): Windows → layered window with `UpdateLayeredWindow` (premultiplied BGRA from the Pillow frame), toggling `WS_EX_TRANSPARENT` for click-through (DEC-011 stays); X11 → GTK3 (PyGObject) or Qt window with an RGBA visual and an input-shape region; Wayland → `gtk-layer-shell` where the compositor supports it, otherwise tray/indicator + approval **notification actions** (document degraded mode, `doctor` says so). Put this in a separate **orb child process** (C2.1) that reads state events from the core over the loopback WebSocket, so a WebView crash cannot take the orb down and pywebview is no longer required on Linux. |
| C4.3 | **Drag handle.** Because the click-through orb cannot be dragged, add a 6 px edge-hover affordance: holding `Alt` (configurable) makes the orb interactive for dragging; double-click still resets. |
| C4.4 | **Reduced motion and accessibility.** Table in `design/sheets/02`: every animation has a static fallback; honour OS reduce-motion (Windows `SPI_GETCLIENTAREAANIMATION`, GNOME `enable-animations`). Screen-reader text: state changes are announced via UIA / AT-SPI live-region equivalent and by the earcons already in `ack.py`. |
| C4.5 | **State reachability guard stays.** Extend `test_orb_states_reachable.py` so every state in `orb_tokens.json` is reachable from a real controller event and every sprite has a golden-image test (tolerance ≤2 %). Add the `appear` and `error-shake` motion curves from `design/orb/frames`. |
| C4.6 | **Approval/handoff card** per `design/sheets/04`: 320 px, 12 px radius, countdown bar, tier chip, mono payload box, button set exactly as `card.buttons()` returns (T3 never shows "Allow for session"), "your turn" handoff card, Hindi labels from the pack, keyboard (`Enter`/`Esc`) and voice answers unchanged. A test renders each card and compares to the supplied PNGs. |
| C4.7 | **Tray/indicator** from `design/tray/*`: states idle, listening, thinking, acting, speaking, attention, error, off; colour for Windows/KDE, white-mono for GNOME/dark panels (SNI/AppIndicator). Declare and use `pystray` (C0.2) on Linux. The mic indicator must reflect *real* mic state. |
| C4.8 | **App icon & installers.** `dracula.ico` + PNG set into `packaging/` (PyInstaller specs, `.desktop` file, AppStream metadata); Windows installer uses the 256 px icon. |
| C4.9 | **Human check T4.5.** A person says the wake word and watches every state, drags, clicks a card, confirms the desktop below is clickable. Record as `verified (human)` with date and OS in `STATUS.md`. If the agent cannot do this, leave it `unit-tested only` and say what to check. |

---

## Phase C5 — Voice that works (API-first)

**Gate:** corpus run shows English intent ≥ 95 % and Hindi intent ≥ 85 % *through the API path*, and false wake rate < 1 per 2 h on a real recording (T7.3).

| ID | Task | Detail |
|---|---|---|
| C5.1 | **Wake word "Dracula".** Train a custom openWakeWord model (or choose a maintained alternative; record DEC) using synthetic + real positives and the hard-negative list in `eval/`. Drop the Whisper-on-every-utterance fallback: after the wake model fires, a *verification* pass transcribes only the 1–2 s window. Ship the model in `packs/` or download on first run with a checksum. Closes T7.3. |
| C5.2 | **STT providers, API first.** Add a `SpeechToText` interface with implementations: Gemini audio, OpenAI/Groq Whisper-style endpoints, Deepgram (already present in `speech.py`), local `faster-whisper` (fallback). Language hint from `languages.py`; send Hinglish as `hi` with a code-switch prompt. Benchmark with `scripts/model_sweep.py` per language and write the results to `docs/eval_*.md`; the default per language is the *measured* best, not assumed. |
| C5.3 | **TTS providers.** Default to an official API voice when a key exists (Gemini/OpenAI/ElevenLabs), `piper` local fallback, `edge-tts` last resort (unofficial; flagged in `doctor`). Speech is short; detail goes on the card. |
| C5.4 | **VAD and barge-in.** Silero/WebRTC VAD gate before any STT; speaking is interruptible by the wake word or the kill switch (≤200 ms). |
| C5.5 | **Real recordings** (T7.2): follow `docs/T7.2-recording.md`. This needs a person; until done, quote Hindi numbers as `edge-tts` synthetic only. |
| C5.6 | **Language packs.** Native-speaker review for Marathi/Bhojpuri (T2.6) stays human-gated; `status: beta` remains until then. |

---

## Phase C6 — Linux as a first-class target

**Gate:** flagship scenario passes on Ubuntu 24.04 X11 in CI under `xvfb` + a human run on real X11 and GNOME-Wayland (degraded mode honestly reported).

| ID | Task | Detail |
|---|---|---|
| C6.1 | Make `pystray`, `PyGObject`/`gtk-layer-shell` (orb), `pyatspi` (system package), `wmctrl`, `xclip`/`wl-clipboard`, `pactl`/`wpctl`, `playerctl`, `brightnessctl`, `grim` explicit in `docs/INSTALL.md` with an apt line and a `scripts/linux_setup.sh` that checks and reports (never silently installs). |
| C6.2 | Remove the Windows/pywebview assumption for Linux: HUD runs in the browser (`--no-window`) or Qt/GTK WebView; orb is the separate process from C4.2. |
| C6.3 | systemd **user unit** (`dracula.service`, `Restart=on-failure`, `WatchdogSec`) generated by `scripts/install_linux.py`; XDG autostart as the alternative. |
| C6.4 | Close T6.1–T6.6 by running them on a real X11 session; record per-check evidence. Wayland: document exactly what is unavailable (global hotkeys, injection, always-on-top guarantee) and verify the CLI triggers (`dracula push-to-talk start|stop`, `dracula kill`). |
| C6.5 | Flatpak/AppImage decision (DEC). Do not build both. |

---

## Phase C7 — Assistant capability, safely

The tool allowlist (38 offered / 232 registered) is safe but too small for an "automated assistant". Expand **only** through the existing contract machinery: each new tool needs a pydantic arg model, tier, `effects`, verifier, per-OS test, and an entry in `OFFERED` or a contract grant.

| ID | Candidate | Tier / rule |
|---|---|---|
| C7.1 | `web_search`, `web_fetch` (read-only, results are **data**, run through `injection.scan`) | T0/T1 |
| C7.2 | Reminders and recurring tasks persisted in SQLite (merge the two timer systems, D-06; survive restart; missed-reminder policy on boot) | T1 |
| C7.3 | Calendar read (OAuth, local token store), create-event with confirm | read T1, write T2 |
| C7.4 | Email read + **draft**; send only with the send word **and** a T3 card | T1 / T3 |
| C7.5 | `files_write` inside user-granted folders under a Task Contract | T2 |
| C7.6 | Allow-listed shell commands per `policy.py` (already designed) | T2/T3 |
| C7.7 | Multi-step plans: planner emits steps; each step is gated and verified; the orb shows `acting n/N`; any failed verification stops and says so. |
| C7.8 | Decide the fate of the other ~190 registered tools: **remove, move behind a plugin extra, or promote with the full checklist.** Record the list in `docs/TOOLS.md`. No unexplained dead tools. |
| C7.9 | Flagship e2e T5.9 (real Chrome, Kimi, Google) and T5.5 pairing — human-gated; record evidence. |

---

## Phase C8 — Security re-audit and hygiene

| ID | Task |
|---|---|
| C8.1 | Re-run `scripts/licence_audit.py`; file the upstream licence issue (T0.3, needs the owner's GitHub account); confirm `THIRD_PARTY_NOTICES.md` covers every copied file. |
| C8.2 | `pip-audit` / `npm audit` / `osv-scanner` in CI (non-gating warn, gating on high). Pin and hash dependencies in the lock. |
| C8.3 | Secret scanning (`gitleaks`) and a pre-commit hook; confirm no `.env`, keys, recordings or DB files in history (`git log --all -- .env`). |
| C8.4 | Threat-model pass on the new surfaces: supervisor IPC, orb WebSocket, crash bundle contents, encrypted key fallback, model discovery endpoints. Update `docs/SECURITY_CHECKLIST.md`. |
| C8.5 | Fuzz suite (T10.4) extended to the new tool arguments and the provider adapters; keep 300+ cases and add a Hypothesis profile. |
| C8.6 | Remove or isolate dead code found by `vulture` + coverage after C7.8. |

---

## Phase C9 — Release

| ID | Task |
|---|---|
| C9.1 | Installers: Windows (PyInstaller + MSIX or Inno, signed if a cert exists — otherwise state "unsigned"), Linux (deb/AppImage). Clean-VM install + uninstall (`scripts/uninstall.py`) — T10.5 is human/VM-gated. |
| C9.2 | First-run onboarding: name, privacy mode, **one API key** (Gemini or any), language, mic test, orb preview, optional Chrome extension pairing. Must complete with no terminal. |
| C9.3 | Update mechanism decision (manual vs. auto) recorded; if auto, signed manifests only. |
| C9.4 | `README.md` rewritten from verified facts only: real test counts per OS, the real tool count, known limits (Hindi accuracy, Wayland, UAC desktop). |
| C9.5 | Final ledger sweep: every row `verified` or human-gated with the exact check to perform. Tag `v1.0.0` only when the Definition of Done at the top holds. |

---

## Appendix A — Order of work inside a session

1. Read `STATUS.md` "Next action", `AGENTS.md`, this plan's current phase.
2. Run `git status` and the quick suite to confirm the baseline.
3. Pick the next unblocked `C*` task; write the check; make the change; run check + related tests + lint.
4. Update `STATUS.md` (state, evidence, next action). Commit.
5. At a phase gate, stop and write the report for the owner.

## Appendix B — Mapping from the ledger's open items

| Ledger item | Plan task |
|---|---|
| T0.2 baseline both OS | C0.4, C0.9 |
| T0.3 upstream licence | C8.1 (owner action) |
| T0.4 host decision | C6.2 |
| T0.6 CI both OS | C0.9 |
| T2.1–T2.4 wake/speech/NLU/language | C5.1–C5.2 |
| T2.6 Marathi/Bhojpuri | C5.6 (human) |
| T4.4 start at login / orb | C4.2, C4.9 |
| T5.5 / T5.9 | C7.9 (human) |
| T6.1–T6.6 Linux | C6.1–C6.4 |
| T7.1–T7.4 voice | C5.1–C5.5 |
| T10.5 installers | C9.1 (VM, human) |

## Appendix C — What not to do

* Do not rewrite the safety architecture; extend it.
* Do not add an LLM that can edit `src/` or widen a contract.
* Do not make the orb the only status channel — the HUD, tray and audio cues must agree with it.
* Do not enlarge `OFFERED` without the full tool checklist.
* Do not mark anything `verified` that only ran against a fake.
* Do not pin a model ID in code.
* Do not hand-edit generated requirement files.
