<p align="center">
  <img src="assets/logo.svg" alt="Dracula Logo" width="200"/>
</p>

<h1 align="center">Dracula</h1>
<p align="center">
  <b>Voice-First Safety-Bounded Desktop Assistant for Windows &amp; Linux</b><br/>
<!-- BEGIN GENERATED:README_TAGLINE -->
  English &amp; Hindi (+ Marathi/Bhojpuri beta) · 68 allowlisted tools (239 Windows / 238 Linux &amp; macOS registered) · Task-Contract Gated
<!-- END GENERATED:README_TAGLINE -->
</p>

<p align="center">
  <img src="https://img.shields.io/badge/python-3.12-blue" alt="Python 3.12"/>
  <img src="https://img.shields.io/badge/react-19-61DAFB" alt="React 19"/>
<!-- BEGIN GENERATED:README_BADGE -->
  <img src="https://img.shields.io/badge/allowlisted_tools-68-green" alt="68 Allowlisted Tools"/>
<!-- END GENERATED:README_BADGE -->
</p>

---

Dracula is a voice-first desktop assistant built on a safety-hardened fork of JARVIS for **Windows 10/11** and **Linux (X11; degraded CLI triggers on Wayland)**. Every action is confined to a code-built **Task Contract** derived strictly from the user's own utterance, verified before claims of completion, and stoppable in under 200 ms via kill switch. It pairs deterministic bilingual English/Hindi/Hinglish NLU rules, local or cloud LLMs (including Gemini, LM Studio, Ollama, OpenAI, Anthropic, Groq), an always-on-top status orb, Chrome extension account handoff, and optional isolated specialist workers (`Browser Use` and Windows `UFO²`).

Say it cleanly, keep credentials in your own hands, stay in control.

## Dracula Work Order Progress

This fork tracks its implementation plan in [STATUS.md](STATUS.md). The table below is the short version of the sequence; a task is called **verified** only after its stated "Done when" check has actually run and passed.

| Stage | Task | State | What was delivered |
|-------|------|-------|--------------------|
| 4 | T4.4 Orb window and approval card | Human checks remaining | Transparent orb, state faces, draggable position, click-through orb / clickable card, start at login |
| 5 | T5.1–T5.4 Chrome extension bridge | Verified | Manifest/background/content scripts, pairing, native messaging, scoped commands |
| 5 | T5.5 Profile choice onboarding | Unit-tested only | Browser setup UI and profile selection; manual Chrome check still open |
| 5 | T5.6 Site packs as YAML with fixtures | **Verified** | Kimi, Google account chooser, generic login and generic search packs; all selectors exercised in a real Chromium DOM against saved HTML |
| 5 | T5.7 Login handoff state machine | **Verified** (mock site) | `LoginHandoff` state machine (`OPENED -> ASK_METHOD -> CLICK_METHOD -> ACCOUNT_CHOOSER -> CONSENT -> HANDOFF -> READY`), password/OTP/CAPTCHA/passkey handoffs, privacy email masking, mock-site Chromium E2E |
| 5 | T5.8 Prompt dictation | **Verified** (mock site) | `PromptDictation` verbatim dictation in spoken language, edit commands (`change X to Y`, `again`, `cancel`), `read_field` verification, submit only with explicit send word |
| 5 | T5.9 Live Kimi/Google verification | **Manual check open** | Needs a real Chrome session and a person entering credentials |
| 6 | T6.1–T6.6 Linux adapter, AT-SPI & Wayland CLI | **Unit-tested** (Windows host) | `host/_linux.py` (X11/Wayland session detection, `.desktop` apps, `wpctl`/`playerctl`/`wmctrl`/`brightnessctl`/`grim`), AT-SPI `ui_*` backend (password skip), X11 hotkeys, Wayland CLI triggers (`dracula push-to-talk start|stop`, `dracula kill`); live Linux verification pending |
| 7 | T7.1–T7.4 PTT, corpus, wake gate, STT sweep | **Tooling verified** | Hold-to-talk `ptt.py`, encrypted `eval/` corpus + consent gate, `wake_model.py` `<1/2h` false-trigger gate (`eval_wake_gate.py`), `en`/`hi` model sweep; real human/2h recordings open |
| 8 | T8.1–T8.5 Learning, macros & accessibility | **Verified** | `learning.py` (approval states + `src/` hash guard), `macros.py` (max inherited risk), `overlay.py`, `dictation_read.py` (Devanagari clipboard restore + password-safe `read_aloud`), `draft_skills.py` |
| 9 | T9.1–T9.4 LLM path hardening | **Verified** | Code-built `TaskContract` isolation, `caps.py` constitution & token/step/wall-time caps (`RunBudget`), extension DOM snapshot injection scanning (`scan_extension_snapshot`), LLM-off rule-command parity across English & Hindi golden packs |
| 10 | T10.1–T10.8 Hardening, trim, rename & release | **Verified** (installer VM manual) | `sandbox.py` subprocess timeout/kill + env isolation, optional dep trim (`~689 MB` optional + Linux core compile clean), Fernet-encrypted `LearnedStore`, 300-case fuzz suite, `packaging/*` + `scripts/uninstall.py` + `docs/INSTALL.md`, `jarvis` -> `dracula` package rename (`T10.6`), `docs/SECURITY_CHECKLIST.md` + licence audit (`T10.7`), §7.2 `skills/*` expansion with EN/HI phrases & verifiers (`T10.8`) |
| Int-0 | Integration plan baseline & audit | **Verified** | `AGENT_INTEGRATION_PLAN.md` Stage 0 audit in `STATUS.md`: capability matrix for ULTRON, Browser Use `1.0.12`, UFO², and 01 `0.0.14` |
| Int-1 | Deterministic tool routing & contracts | **Verified** | `dracula/integrations/{models,router}.py`, `contract_id` + `engine` on tool dispatch, ULTRON schema metadata stripping & URL cleanup |
| Int-2–7 | Specialist Orchestrator/UI/Audit & 01 eval | **Verified** (isolated venvs optional/unit-tested) | End-to-end `Orchestrator` routing + kill-switch `cancel()`, `OutcomeVerifier` `specialist:*`, Audit DB `engine`/`contract_id` columns, HUD Activity/Audit/Settings sync, `DEC-012`..`DEC-015`, `docs/INSTALL.md` setup guide; core runs cleanly without `.venv-browser-use`/`.venv-ufo2` |
| C0 | Stabilization & Hygiene Baseline | **Verified** | Completion docs (`docs/plan/completion/`), `pyproject.toml` extras + `uv.lock`, `scripts/gen_requirements.py --check`, version `0.8.0`, JSON logging, X11 hotkey validation, specialist PID isolation, removed `placefiles.py` |
| C1 | Rebrand, Package Flatten & Data Migration | **Verified** (Windows local) | Flattened `src/dracula/core/`, `DRACULA_*` env vars & `dracula.db`/keyring migration shims, Obsidian/Crimson HUD theme + Dracula SVG/ICO/PNG assets, `check_no_jarvis.py --strict` clean (`0` non-shim hits), legacy docs archived (`docs/archive/`), full ledger kept in `STATUS.md` |
| C2 | Crash Resistance, Supervisor & Chaos Suite | **Verified** (Windows local; 60m soak open) | Stdlib `supervisor.py` + Job Object/`prctl` + safe-mode breaker, `core/instance.py` lock/free-port, `crash.py` hooks + `faulthandler`, `TaskSupervisor` (all 15 background tasks supervised), `run_journal` write-ahead + SQLite `user_version=2` + `VACUUM INTO` backups/corruption restore, atomic JSON writes, `speech.stop()` <=200ms kill switch, `DEC-017`, `doctor --bundle`, chaos suite (a–j) |
| C3 | Native Gemini, Router Resilience & Local Contract | **Verified** (Windows + live Gemini) | Runtime model discovery + `providers/models.yaml` (`scripts/check_models.py`), native `GeminiNativeProvider` (v1beta REST/SSE + live tool call check), 12-case provider contract suite, `CircuitBreaker` + `Retry-After` + hedged fallback + `allow_fallback` idempotency guard + daily token cap, single-turn tool-arg repair net, task-class `ModelLadder`, `dracula-local` (`LocalModelProvider`) + `docs/LOCAL_MODEL.md`, `privacy_mode="local"` Edge TTS/cloud speech block, Fernet `vault.enc` fallback |
| C4 | Orb, Per-Pixel Alpha, Cards & Brand Tray Icons | **Verified** (automated; `T4.5` human open) | Supplied `design/` pack + `orb_tokens.json`, `DEC-018` 4× Pillow analytic orb renderer with `#D4142E` ember crescent, `layered.py` Win32 `UpdateLayeredWindow` premultiplied BGRA / 6 px+`Alt` drag handle / OS reduced-motion / live-region accessibility, isolated `dracula orb` child (`/ws`), `tray.py` colour & GNOME-mono PNG state icons (mic-honest), `packaging/icons/`, `dracula.desktop` & AppStream metadata |
| C5 | Two-Stage VAD/Wake & API-First Speech | **Verified** (automated + live Gemini STT; `T7.2`/`T7.3`/`T2.6` open) | `DEC-019`, `core/vad.py` (`VoiceActivityDetector`), `wake_model.py` SHA-256 verification + bounded 2 s `verify_wake_window` (`wake.py`), <=200 ms `trigger_barge_in()`, `SpeechToText`/`TextToSpeech` (`GeminiSpeechToText` verified live + `OpenAIWhisperSTT` Hinglish code-switch prompt + `DeepgramSTT` + `LocalWhisperSTT`), `TTS_FALLBACK_ORDER` putting official API/local voices ahead of `edge_tts` (`doctor` warning), `scripts/model_sweep.py --backend api` |
| C6 | Linux Parity, Systemd Unit & AppImage (`DEC-020`) | **Verified** (automated + CI config; real X11/Wayland human open) | Non-mutating `scripts/linux_setup.sh`, `scripts/install_linux.py` (`dracula.service` systemd user unit + XDG autostart + hicolor icons), `shell.py` browser HUD fallback on Linux, `doctor._clipboard()` Xvfb WARN fix, `.github/workflows/ci.yml` 24-bit Xvfb + Linux apt deps, `docs/LINUX.md`, `DEC-020` (AppImage) |
| C7 | Safe Capabilities, Unified Timers (`D-06`), Verifier Stop & Tool Audit | **Verified** (Windows) | SSRF-guarded `web_search`/`web_fetch`, unified SQLite `TimerManager` (`D-06`) across restarts, confirm-gated `calendar_create`, local `email_draft` vs send-word-gated `email_send`, multi-step `acting n/N` + verifier-failure stop, complete 237-tool safety audit (`docs/TOOLS.md`; 50 offered, 3 restricted) |
| **C8** | Security Re-Audit, Licence/Secret Scans & Expanded Fuzzing | **Verified** (Windows) | Dynamic `pyproject.toml` `licence_audit.py --check`, `scripts/security_scan.py` (0 secrets, clean `.gitignore`/history, `DEC-017`), `pnpm audit --prod` / `npm audit --omit=dev` (0 vulns), CI security gate, updated `SECURITY_CHECKLIST.md` (C2–C7 boundaries), dead-code trim (`scheduler.py`), 320-case Args/SSRF/Gemini-SSE fuzz suite |
| C9 | Final Polish, Onboarding Flow, `DEC-021` & Release Ledger | **Verified** (Windows) | Guided 8-step HUD onboarding (including language/`Test Microphone`/orb state preview), `build_linux.sh` optional `appimagetool` AppImage step, verified `scripts/uninstall.py`, `DEC-021` (signed manual releases only), final `README.md` & `STATUS.md` truthfulness sweep |

**Latest verification:** tracked in [STATUS.md](STATUS.md) — full randomized `pytest`, React/Vite HUD tests & build, Ruff, `check_no_jarvis.py --strict`, `gen_requirements.py --check`, `gen_readme_counts.py --check`, `licence_audit.py --check`, `security_scan.py`, live Gemini `gemini-flash-lite-latest` model discovery + tool calls + EN/HI voice sweep (`docs/eval_voice.md`), and `dracula --doctor`. Human-gated and clean-VM/Linux checks remain explicitly labeled `human-gated` / `unavailable` in [STATUS.md](STATUS.md).

## Branding & Surface

Dracula uses an Obsidian & Crimson HUD theme (`#050505` obsidian void, `#EDEDED` primary text, `#D4142E` crimson accent) with status orb states driven by live runtime precedence (`assets/logo.svg`, `assets/brand/*`).

## Key Features

### First-Run Onboarding

New installs launch a guided onboarding wizard in the HUD without terminal setup: welcome screen, name your assistant (default Dracula), choose a privacy mode (`Local only`, `Hybrid`, or `Cloud`), connect a provider (paste a single API key such as Gemini or select a local server), choose speech language (`Auto`/`English`/`Hindi`), test microphone/orb state previews, optionally pair Chrome, pick a theme, and launch.

### Configurable Assistant Name

Rename the assistant to anything you want from Settings or during onboarding. The name propagates everywhere: title bar, taskbar, wake word, console messages, voice prompts, and the LLM system prompt. The wake word system auto-registers the custom name alongside the built-in wake names (`Dracula` and legacy compatibility).

### AI and Language Models
- **9 LLM provider profiles** out of the box: Google Gemini (native v1beta REST/SSE), LM Studio, Ollama, `dracula-local` (capability-declaring OpenAI-compat local contract), NVIDIA NIM, Anthropic, OpenAI, OpenRouter, and Groq
- **Runtime model discovery** from each provider's model list backed by `providers/models.yaml` fallback catalog, with nothing pinned
- **Resilient routing**: per-provider circuit breaker (`closed`/`open`/`half_open`), `Retry-After` backoff with jitter, hedged fallback on first-token timeout, side-effect idempotency guard (`allow_fallback=False`), and configurable daily token cap
- **Privacy modes & encrypted secrets**: Local Only (blocks all cloud LLMs, STT/TTS including Edge TTS, and vision), Hybrid, or Cloud; OS keyring primary store with `vault.enc` Fernet encrypted-file fallback
- **Task-Class Model Ladder**: routes `command`, `chat`, `plan`, `vision`, and `speech` tiers (`fast_local`, `fast_cloud`, `smart`, `premium`) and escalates strictly on measured validation or verifier failures
- **Streaming responses** with token-by-token output and model attribution

<!-- BEGIN GENERATED:README_TOOLS_HEADER -->
### Computer Control (68 Allowlisted / 239 Windows, 238 Linux Registered Tools across 70 modules)
<!-- END GENERATED:README_TOOLS_HEADER -->

**Desktop and Windows**
- Search and launch installed applications
- List, focus, minimize, maximize, and close windows
- UI Automation: snapshot any window's controls, click, type, press hotkeys
- Lock, sleep, restart, shut down (with 30s cancellation window)

**Files and Documents**
- List, search, read, write, move, copy, and delete files
- Create directories with nested paths
- Extract text from PDF, DOCX, XLSX, CSV, PPTX, JSON, ZIP
- Convert between formats (text to PDF, DOCX to TXT, XLSX to CSV)
- Open files with their default application

**Web and Browser**
- Built-in browser powered by Playwright (Edge/Chrome)
- Open pages, snapshot content, read text, click elements, fill forms
- Tab management, navigation (back/forward/reload)
- Chrome DevTools integration: list tabs, navigate, screenshot, run JS, click, type
- Open URLs in the default browser

**Communication**
- Email: list, read, and send via IMAP/SMTP (Gmail, Outlook, Yahoo, iCloud presets)
- Phone calls via Windows Phone Link
- Voice calls via Twilio with TTS: Dracula speaks a message and gathers DTMF approval (press 1/2)
- Telegram bot integration for remote messaging
- Buffer integration for social media posting, scheduling, and analytics

**Voice and Speech**
- Global hotkey (Ctrl+Alt+J) summons and focuses the command bar
- Windows: closing the window keeps Dracula running in the notification area, so the wake word and hotkey still bring it back; right-click the icon to quit. Optional start at sign-in
- Wispr Flow dictation integration with auto-send after quiet period
- Text-to-speech for spoken replies (toggle on/off)
- Wake word detection ("Dracula")
- Built-in STT fallback via faster-whisper
- NVIDIA Parakeet speech-to-text over gRPC (uses your saved NVIDIA key)
- VoiceStudio integration: fully local STT and TTS in 646 languages (install [VoiceStudio](https://github.com/debpalash/VoiceStudio) separately)
- Voice training and voiceprint recognition

**Media and Entertainment**
- System volume control (set, adjust, mute)
- Media playback control (play/pause, next, previous, stop)
- YouTube search, play, and transcript extraction
- Music search, play, and lyrics (YouTube Music + lyrics.ovh)
- Screen capture with vision model analysis
- Local image generation via Stable Diffusion WebUI (AUTOMATIC1111 / ComfyUI)

**Developer Tools**
- Git status, log, and diff inspection
- Code review copilot: git diff, blame, stats for change analysis
- Incident commander: system state capture, process detail, network audit, service status
- Error explanation with fix suggestions
- Project scaffolding (Python, Node, React, FastAPI, Flask, Next.js, HTML)
- Project analysis (language detection, dependencies, entry points)
- Shell command execution (PowerShell on Windows, zsh on macOS; with timeout and output cap)

**Smart Home**
- Home Assistant integration: list devices, control lights/switches/climate
- Get device states and trigger automations

**Weather and Travel**
- Current weather and 3-day forecast with auto-detected location
- Flight tracking and status lookup

**Timers and Stopwatch**
- Set countdown timers with sound notification
- Stopwatch with start, stop, lap, and reset
- List and cancel active timers

**Quick Notes**
- Create, search, and manage ephemeral notes with tags
- Daily notes with structured sections (tasks, notes, events)
- Append to daily notes under specific sections

**Clipboard History and Manager**
- Automatic capture of clipboard text with secret detection (skips passwords, API keys)
- Full-text search across clipboard history via FTS5
- Source app tracking for each entry
- Clipboard manager: history browsing, pin snippets for quick recall, paste from history

**Conversation Search**
- Full-text search across all past conversations
- Filter by role (user or assistant messages)
- List and browse conversation history

**Response Customization**
- Response style presets: brief, detailed, witty, formal, casual
- Custom response instructions
- Standing instructions (persona) that persist across conversations
- Fast-path intents: common commands (mute, weather, open app, screenshot) run instantly without LLM

**Memory and Knowledge**
- Long-term memory: remember facts and preferences, recall by semantic search
- Memory review and management
- Content digests and summarization

**AI Agents and Planning**
- Create background sub-agents for parallel work
- Multi-step plan creation with user review and approval
- Agent handoff and status tracking
- Deep research pipeline with 5-stage verification
- Background task engine with SQLite checkpointing and crash recovery

**Scheduling and Routines**
- Create, list, and manage scheduled tasks
- Built-in routines: morning briefing, end-of-day recap, health checks
- Condition monitors with custom prompts
- Proactive notifications (opt-in)

**Action Transparency and Dry-Run Mode**
- Action history: query the full execution log by tool name, status, or time to see what happened ("did that email send?")
- Action detail: inspect any audit entry with full arguments and error messages
- Action summary: quick status check showing success/failure/denial counts across recent operations
- Dry-run preview: see exactly what a tool would do (tier, approval needed, side effects, argument validation) without executing it
- Tool inspector: browse all available tools with their tiers, parameters, and approval requirements

**Security, Privacy, and Credentials**
- Security audit log with full action history
- Taint tracking for untrusted content
- Sensitive data redaction in logs
- Credential management via Windows Credential Manager or the macOS Keychain
- Privacy guardian: network connection audit, listening ports scan, startup programs audit, DNS lookup logger
- Credential health check: password strength analysis, HIBP Pwned Passwords k-anonymity check, secure password generator

**Geospatial Intelligence (God's Eye View)**
- 3D globe with live data: flights, ships, satellites, earthquakes, fires, weather, CCTV, traffic
- Military awareness and situation briefs
- One-command setup: clone, install, and launch via `gods_eye_setup` and `gods_eye_start`
- ~30 tools auto-registered through the MCP protocol
- Powered by [God's Eye View](https://github.com/bilawalsidhu/gods-eye-view) (MIT, CesiumJS)

**Mobile Device Control (Mobile MCP)**
- Drive iOS and Android devices: simulators, emulators, and real devices
- Screenshot, tap, swipe, type, launch/install apps, read device logs
- Screen recording, clipboard access, GPS spoofing, orientation control
- 35 tools auto-registered via MCP, works with Android SDK and Xcode

**Productivity and Focus**
- Ambient context radar: enumerate and monitor active windows, track app focus history
- Sentinel watchers: condition monitors for CPU, memory, disk, processes, files, and URLs
- Focus forge: deep work sessions with distraction tracking and session history
- Fitness companion: health reminders (hydration, posture, eye breaks), activity logging, daily summaries
- Universal scratchpad: quick notes with tags, full-text search, JSON-backed persistence
- Workflow recorder: record tool sequences as named macros, list and replay workflows

**Screenshot Organization (Clip Curator)**
- Full-screen and active-window capture with metadata
- Tag, search, and browse saved screenshots
- JSON-indexed collection at DATA_DIR/clips

**Extensibility**
- MCP (Model Context Protocol) server support
- Browse and install MCP servers from a catalogue (22 pre-configured servers)
- Configuration presets for quick setup
- Custom skills and macros

### Fast-Path Intent Matching

Simple voice commands like "mute", "open Chrome", "weather", "timer for 5 minutes", and "volume 50" skip the LLM entirely and execute instantly through pattern matching. If the fast-path fails, it falls back to the full LLM pipeline transparently.

### Heads-Up Display

The HUD is built with React 19, TypeScript, and Zustand, rendered in a pywebview/WebView2 frameless window.

- **System Vitals**: real-time CPU, RAM, GPU, VRAM, disk, network, and battery with 60-sample history graphs
- **Core Visual**: animated particle radar that reflects agent state (idle, listening, thinking, acting, awaiting approval, error)
- **Process Radar**: live scanning of running processes
- **Event Stream**: real-time feed of system events and tool actions
- **Transcript**: full conversation with streaming output and model tags
- **Activity Panel**: every tool call with tier badge, arguments, duration, and outcome
- **Approval Cards**: exact action details with Allow/Deny controls, keyboard operable
- **3 Themes**: Ion (cyan), Holographic OS, Sovereign Executive
- **Onboarding Wizard**: guided first-run setup for new installs
- **Navigation**: Console, Audit, Repair, and Settings views

### Android Companion App

A Kotlin + Jetpack Compose mobile app that connects to your Dracula instance over WebSocket.

- Auto-reconnect with exponential backoff
- Send commands and receive responses
- Real-time status updates
- Material 3 design

### Safety Model

Every tool has a risk tier:

| Tier | Level | Behavior |
|------|-------|----------|
| T0 | Observe | Runs automatically, logged silently |
| T1 | Reversible | Runs automatically, logged visibly |
| T2 | Modify | Requires your approval before execution |
| T3 | Destructive | Requires explicit click every time |

Once a run reads untrusted content (a file, the clipboard, command output), every further action in that run needs approval regardless of tier. Dracula never elevates privileges, never reads credential stores, and listens on loopback only.

**Kill switch**: Ctrl+Alt+Backspace cancels every run and denies all pending approvals instantly.

### Outcome Verification

After tool execution, built-in verifiers confirm the action succeeded:
- File write: checks the file exists and has the expected size
- File delete: confirms the file is gone
- Directory create: verifies the directory exists
- Shell run: checks exit code
- App launch: confirms the process is running
- Browser open: verifies the page loaded

### Undo Stack

Destructive actions get auto-inferred reverse operations. The undo stack holds the last 50 reversible actions so you can roll back file writes, moves, copies, and clipboard changes.

## Architecture

```
Dracula
|
|-- Python 3.12 Backend (FastAPI + uvicorn)
|   |-- WebSocket Gateway (loopback only, port 47821)
|   |-- Orchestrator (agent loop, tool dispatch)
<!-- BEGIN GENERATED:README_ARCH_COUNTS -->
|   |-- Provider Router (9 providers, health tracking, fallback)
|   |-- Policy Engine (tier enforcement, taint tracking)
|   |-- Fast-Path Intent Matcher (instant commands)
|   |-- Tool Registry (68 allowlisted / 239 Windows, 238 Linux registered across 70 modules, pydantic validation)
<!-- END GENERATED:README_ARCH_COUNTS -->
|   |-- Background Task Engine (SQLite, checkpointing)
|   |-- Deep Research Pipeline (5-stage with verification)
|   |-- Routine Engine (scheduled proactive tasks)
|   |-- Model Ladder (complexity-based auto-escalation)
|   |-- Outcome Verifier (post-action confirmation)
|   |-- Memory Store (SQLite with WAL mode)
|   |-- Scheduler (cron-like task scheduling)
|   +-- Self-Heal (automatic service recovery)
|
|-- React 19 HUD (TypeScript + Zustand)
|   |-- pywebview / WebView2 frameless window
|   |-- Real-time WebSocket connection
|   |-- 3 cinematic themes
|   +-- Responsive layout
|
+-- Android App (Kotlin + Jetpack Compose)
    |-- WebSocket client with auto-reconnect
    +-- Material 3 UI
```

## Quick Start

### 1. Install Prerequisites

| Requirement | How to get it |
|-------------|---------------|
| Windows 10/11 or macOS 13+ (Apple Silicon, beta) | — |
| Python 3.12+ | Install **uv** (the Python manager): `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 \| iex"` on Windows, or `curl -LsSf https://astral.sh/uv/install.sh \| sh` on macOS/Linux. uv handles Python for you. |
| Node.js 18+ | [nodejs.org](https://nodejs.org/) — download the LTS installer |
| An LLM provider | **Local (free):** install [LM Studio](https://lmstudio.ai/) or [Ollama](https://ollama.com/) and load a model. **Cloud:** grab an API key from OpenAI, Anthropic, Google Gemini, OpenRouter, Groq, or NVIDIA NIM. |

### 2. Clone, Build, Run

**Windows (PowerShell)**
```powershell
uv sync --locked
pnpm --dir ui install
pnpm --dir ui run build
uv run dracula
```

**Linux (Ubuntu X11 / Wayland)** — see [docs/INSTALL.md](docs/INSTALL.md) for system helper packages, optional specialist workers (`.venv-browser-use`, `.venv-ufo2`), and clean uninstall (`scripts/uninstall.py`):
```bash
uv pip install -e .
pnpm --dir ui install && pnpm --dir ui run build
uv run dracula --doctor
uv run dracula
```

A window opens with the **onboarding wizard**: name your assistant, choose a privacy mode, connect an LLM, and pick a theme — about 30 seconds. You can change all of these later in Settings.

### 3. Using Dracula

- **Type** a message in the command bar and press Enter.
- **Voice**: say your configured wake word, or press **Ctrl+Alt+J** to focus the command bar.
- **Background mode (Windows)**: closing the window keeps Dracula running in the notification area. The wake word and hotkey still bring it back. Right-click the tray icon to quit.
- **Kill switch**: **Ctrl+Alt+Backspace** cancels every running action (including any specialist worker) and denies all pending approvals.

### Self-Check

```powershell
uv run dracula --doctor
```

Checks every platform feature (key store, shell, clipboard, windows, audio, screen capture, hotkeys…) and prints a pass / warn / fail report. Include this when you report a problem.

### Troubleshooting

| Symptom | Fix |
|---------|-----|
| `uv: command not found` | Install uv first (see step 1). |
| `pnpm: command not found` | Install Node.js first (see step 1), then enable pnpm (`corepack enable` or `npm i -g pnpm`). |
| "All providers failed" | Open Settings → ensure your LLM is running and the model is loaded. Run `uv run dracula --doctor` for details. |
| LM Studio connected but chat fails | Upgrade LM Studio to the latest version. If the problem persists, pin your model name in Settings. |
| Window closed and Dracula is gone | On Windows it minimizes to the tray — look for the icon near the clock. |

### Hotkeys

| Windows | macOS | Action |
|---------|-------|--------|
| Ctrl+Alt+J | Ctrl+Option+J | Summon Dracula and focus the command bar |
| Ctrl+Alt+Backspace | Ctrl+Option+Delete | Kill switch: cancel all runs, deny pending approvals |

### Run Center and document review

Open **Runs** (Ctrl+5) to compare extracts. Enter the CSV or XLSX paths and one or more business-key columns.
Select **Build Excel report** to download every break after the run finishes. Optionally enter a shared numeric
column such as RWA to include the variance waterfall. Saved workflows can be revised and scheduled from Runs.
Excel input and output use openpyxl (`uv pip install openpyxl` if missing).

In the Console, ask Dracula to compare two local numbered document revisions or trace requirements to UAT
evidence. The regulation comparison accepts Markdown, text, DOCX and text-based PDF, with an optional
`clause,control,owner,policy` CSV. The UAT workflow accepts CSV or XLSX registers with
`requirement_id,requirement` and `test_id,requirement_id,result,evidence` columns. Results are
`pass`, `fail`, `blocked`, or `not run`. Provide a prior requirements register to identify tests for revised requirements.
Ask Dracula to create or list a case file to track deadlines, evidence references, correspondence drafts, and next actions.

## Development

```powershell
# Run tests
uv run pytest

# Lint
uv run ruff check src tests

# Build HUD (type-check + bundle)
pnpm --dir ui run build

# Run HUD in dev mode
pnpm --dir ui run dev

# Run HUD tests
pnpm --dir ui test
```

## Android Build

```powershell
cd android
./gradlew assembleDebug
# APK at android/app/build/outputs/apk/debug/app-debug.apk
```

## Tech Stack

| Layer | Technology |
|-------|-----------|
| Backend | Python 3.12, FastAPI, uvicorn, SQLite (WAL mode) |
| Frontend | React 19, TypeScript, Zustand, Vite |
| Desktop Shell | pywebview with WebView2 (Windows) or WKWebView (macOS) |
| Android | Kotlin, Jetpack Compose, OkHttp WebSocket |
| Browser Automation | Playwright (Edge/Chrome) |
| Speech | Wispr Flow, faster-whisper, NVIDIA Parakeet (gRPC), VoiceStudio, pyttsx3, Edge TTS |
| Native Accel | Rust `cdylib` (`native/dracula_accel`) for 60 fps border shader, premultiplication, and int16 VAD scanning (optional with Python fallback) |
| Package Manager | uv (Python), pnpm (Node), Cargo (Rust) |
| Secrets | Windows Credential Manager / macOS Keychain via keyring |
| Platform layer | `dracula.host`: Win32 on Windows; X11/Wayland/AT-SPI helpers on Linux; osascript/Quartz on macOS |

## Project Structure

```
Dracula/
|-- src/dracula/          # Python backend
|   |-- core/             # Task Contract, NLU, Orb, Browser Bridge, Integrations, Sandbox
|   |-- gateway.py        # Hub class, WebSocket server, lifecycle
|   |-- orchestrator.py   # Agent loop, specialist routing, contract gate, kill switch
|   |-- providers/        # LLM provider implementations
<!-- BEGIN GENERATED:README_STRUCT_COUNTS -->
|   |-- tools/            # 68 allowlisted tools (239 Windows / 238 Linux registered across 70 modules)
<!-- END GENERATED:README_STRUCT_COUNTS -->
|   |-- host/             # Operating-system layer (Windows, Linux, macOS)
|   |-- doctor.py         # `dracula --doctor` self-check
|   |-- policy.py         # Tier enforcement, taint tracking
|   |-- memory.py         # Long-term memory store
|   |-- scheduler.py      # Task scheduling engine
|   |-- background_tasks.py   # Background task engine
|   |-- deep_research.py  # Research pipeline
|   |-- routines.py       # Proactive routine engine
|   |-- model_ladder.py   # Auto-escalation
|   |-- outcome_verify.py # Post-action verification (including specialist:*)
|   |-- confirmation.py   # Undo stack and confirmation gate
|   +-- ...
|-- ui/                   # React HUD
|   |-- src/
|   |   |-- App.tsx       # Main application
|   |   |-- Onboarding.tsx # First-run onboarding wizard
|   |   |-- Hud.tsx       # HUD layout and core visual
|   |   |-- Console.tsx   # Console view
|   |   |-- store.ts      # Zustand state management
|   |   +-- ...
|   +-- vite.config.ts
|-- extension/            # Chrome MV3 extension + field guard + site scope
|-- packs/ & skills/      # Multilingual YAML NLU packs & §7.2 skill manifests
|-- packaging/            # Windows & Linux PyInstaller specs + signing helpers
|-- assets/               # Dracula SVG/ICO/PNG logos and brand marks
|-- android/              # Companion app
+-- tests/                # Test suite
```

## Contributing

This is a personal project, but contributions are welcome. Please open an issue first to discuss what you would like to change.

## Honest Limits & Open Gates

- **Hindi & regional languages:** English commands meet the Stage 2 accuracy gate; Hindi end-to-end real-room STT accuracy (`T7.2`) remains open pending real human kitchen/room recordings, and Marathi/Bhojpuri packs carry `status: beta` awaiting native speaker review (`T2.6`).
- **Linux Wayland:** Linux X11 is supported; Wayland runs in degraded mode (no global hotkeys, no synthetic input injection, no always-on-top guarantee — use CLI triggers `dracula push-to-talk` / `dracula kill` instead).
- **Windows UAC / Secure Desktop:** Dracula cannot read or click elevated UAC prompts or secure-desktop screens and never attempts to bypass them.
- **Updates (`DEC-021`):** Builds distribute strictly via manual signed/checksummed release archives (`packaging/build_windows.ps1`, `packaging/build_linux.sh`, clean removal via `scripts/uninstall.py`) with no silent background auto-updater.
- **Human/VM checks open:** `T4.5` live orb visual inspection, `T5.5`/`T5.9` live Chrome Google/Kimi login handoff, `T7.1`–`T7.3` physical PTT/2h audio corpus, live Linux X11/Wayland desktop walkthrough, 60-minute chaos soak, and `T10.5` fresh VM install.

## License

Personal use only while upstream `ankitjha67/JARVIS` has no committed `LICENSE` file (`T0.3`, `DEC-002`; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)). Runtime dependencies audited clean via `scripts/licence_audit.py --check`.

MIT
