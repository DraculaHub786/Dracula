# Dracula — Audit Report

Repository: `github.com/DraculaHub786/Dracula`, branch `dracula`, HEAD `15d84c8` (74 commits).
Audited on Linux (Python 3.12.3, Node 22) by cloning, installing `requirements-ci-linux.txt`, running the suites, booting the core headless, running `--doctor`, building the HUD, and scanning the source with `ast`/`grep`.

**Evidence labels.** *[VERIFIED]* = I ran it and saw the result. *[STATIC]* = found by reading or scanning code, not reproduced at runtime. *[LEDGER]* = taken from the project's own `STATUS.md`. *[UNVERIFIED]* = could not be checked here.

---

## 1. Snapshot

| Item | Finding |
|---|---|
| Size | ~35k lines Python in 188 files under `src/`, React 19 HUD, 1,877 tests (author's count), 64 ledger tasks |
| Lint | `ruff check src tests` clean *[VERIFIED]* |
| HUD | `npm ci`, `tsc`, `vite build` clean; 24 vitest tests pass *[VERIFIED]* |
| Core boot (Linux, headless) | Starts, `/api/health` returns `{"ok":true}` *[VERIFIED]* |
| Full Python suite on Linux | **1844 passed, 36 skipped, 19 failed, 2 errors** *[VERIFIED]* — README claims "1877 passed" (Windows) |
| `--doctor` on Linux | 6 pass, 10 warn, **3 fail** (key store, screen capture, microphone) — partly because no display/audio exists in my sandbox *[VERIFIED]* |
| Ledger | 64 task rows: **41 verified/built, 13 unit-tested only, 8 in progress, 1 not started, 1 blocked** → **23 open (36 %)** *[LEDGER]* |

Plainly: the safety architecture (Task Contract, gate, audit chain, kill switch design) is thoughtful and well tested. The project is **not** yet a dependable assistant, because process-level resilience, Linux support, the orb's real-world rendering, voice accuracy and packaging are unfinished, and there are several concrete bugs.

---

## 2. Concrete defects (fix first)

| ID | Severity | Defect | Evidence |
|---|---|---|---|
| D-01 | **High** | `weather_get` (an *offered* tool) raises `ModuleNotFoundError: httpx` on a clean install. `tools/weather_tools.py:34` and `location.py:17` import `httpx`; the project depends on `httpx2` (module name `httpx2`). Auto-location is broken the same way. | [VERIFIED] ran the tool |
| D-02 | **High** | Undeclared third-party imports (not in `pyproject.toml` or `uv.lock`): `pystray` (Linux tray), `pypdf`, `python-docx`, `python-pptx`, `openpyxl`, `fpdf2`, `yt-dlp`, `twilio`, `pytesseract`, `paddleocr`, `piper`, `httpx`. `pyyaml` (used by the pack engine) is only present transitively; `requirements.txt` has it, `pyproject.toml` does not. | [VERIFIED] AST sweep + lock grep |
| D-03 | **High** | `_probe_loop` in `gateway.py` has no `try/except`. One exception from `router.probe` or `broadcast` kills provider health checking permanently and silently. Other loops (`scheduler`, `bg_runner`, `_heal_loop`) are guarded. | [VERIFIED] read |
| D-04 | **High** | Kill-switch regression test `test_orchestrator_cancel_kills_active_specialist_worker` passes alone but fails after the orchestrator routing tests in the same file: shared mutable state leaks between `Orchestrator` instances. Reproduced 3/3. | [VERIFIED] |
| D-05 | Medium | Fire-and-forget `asyncio.create_task` with no reference kept: `tools/timer_tools.py:75`, `gateway.py:544` (Telegram start), `gateway.py:1293` (propose). Python may garbage-collect such tasks; exceptions are never observed. | [STATIC] |
| D-06 | Medium | Two timer systems: `tools/timer_tools.py` (in-memory dict, lost on restart) and `timers.py` (`TimerManager`, started by the hub). The *offered* `timer_set` uses the lossy one. | [STATIC] |
| D-07 | Medium | Version drift: `__version__ = "0.8.0"`, `pyproject.toml` version `0.1.0`, `package.json` `jarvis-hud 0.1.0`. | [VERIFIED] |
| D-08 | Medium | Log lines are labelled JSON but use `%(message)r`, producing Python-repr strings (single quotes). Not machine-parseable. Root logger is named `jarvis`. | [VERIFIED] in `core.log` |
| D-09 | Medium | No keyring fallback: on headless/minimal Linux the key store fails (`NoKeyringError`) and API keys cannot be saved. Only `.env` works. | [VERIFIED] doctor |
| D-10 | Medium | Linux has no window shell or orb in practice: `pywebview` is absent from the Linux requirements, `doctor` reports "pywebview unavailable". | [VERIFIED] |
| D-11 | Medium | `ui_hotkey` classifies `win+l`, `super+l`, `ctrl+alt+f1`, `ctrl+alt+delete` all as plain T2 on Linux; the lock/session-switch cases are not special-cased. | [VERIFIED] probe |
| D-12 | Low | `.env.example` says specialist paths are "populated from the bundled ZIPs in this repo"; no ZIPs or `external/` are tracked. | [VERIFIED] `git ls-files` |
| D-13 | Low | `placefiles.py` at repo root is a workaround for a broken editor tool, committed as product code. | [VERIFIED] |

### 2.1 The 19 Linux test failures + 2 errors, triaged

| Tests | Cause | Class |
|---|---|---|
| `test_login_handoff.py` ×6 | `playwright` not installed; absent from `requirements-ci-linux.txt`. Need `playwright install chromium` too. | CI env gap |
| `test_prompt_dictation.py` ×3 | Not diagnosed (likely the same browser dependency). | [UNVERIFIED] |
| `test_orb_transparency.py` ×2 failed + ×2 errors, `test_orb_window.py` ×1, `test_start_at_login.py` ×1 | Windows-only behaviour (`WS_EX_*`, `winreg`) with no `skipif(sys.platform != "win32")`. | Missing skip markers |
| `test_stage10_hardening.py` fuzz ×1 | Asserts a Windows path (`C:\Users\me\.ssh\id_rsa`) is sensitive on Linux. | Test assumes OS |
| `test_capabilities.py` ×2 | Expects macOS paths (`/Users`, `/System`, `/Volumes`) and `win+l` ⇒ T1 on non-Windows. Linux guard itself works (I probed `/`, `/etc`, `~/.ssh`, `/root`… all refused). | Test assumes OS |
| `test_self_target.py` ×1 | Passing a control with no pid/title is refused on Linux; test expects pass. | Needs real fix or test fix |
| `test_pairing_flow.py` ×1 | Test imports `httpx` (same root cause as D-01). | Dependency |
| orchestrator kill-switch ×1 | D-04 | Real bug |

CI note: the `linux-portable` job runs `pytest -q -rs` unfiltered, so it would be red for these reasons. Its comment still says "the Linux host layer arrives in T6.1", which is stale.

---

## 3. Crash resistance — current state vs. needed

Currently *absent* *[VERIFIED by grep]*: `sys.excepthook`, `threading.excepthook`, `faulthandler`, `loop.set_exception_handler`, any watchdog, any process supervisor.

| Gap | Detail |
|---|---|
| No supervisor process | `__main__.py` runs uvicorn in a **daemon thread** in the GUI process. If that thread dies, the window stays up with a dead core; only the `--no-window` path notices. |
| Single point of failure | Hotkeys, tray, wake listener, orb and core all share one process; a native crash (ONNX, audio, WebView2) kills everything. |
| Fixed port | `47821` default; a conflict exits with a message that assumes "another Jarvis". No auto-select, no stale-lock recovery. |
| Unsupervised loops | D-03, D-05; `hub._tasks` have no done-callbacks. |
| Recovery coverage | `Healer.recover` restarts **only** the wake listener. |
| LLM self-repair | `selfheal.propose/apply` has an LLM patch the app's own source. User-gated and tested on a copy, but it is an attack surface and is not crash resistance. Recommend off by default, then removal. |
| No run journal | A crash mid-run leaves no record to resume or to report "interrupted". |
| DB | SQLite in WAL with ad-hoc `_migrate` (checks one table's columns); no `user_version`, no integrity check on boot, no backup. |
| Provider calls | Router has fallback and first-event timeouts (good) but no circuit breaker, jittered retry or per-tool timeout guarantee was verified. |

---

## 4. Outdated or fragile methods

1. **Pinned Gemini default.** `.env.example` and `DRACULA_GEMINI_MODEL` default to `gemini-2.5-flash`. Google's deprecation table lists 2.5-Flash with an Oct 16 2026 shutdown and 3.x replacements; page snapshots disagree, so treat it as *probably retired*. Fix by runtime model discovery plus a documented fallback list — never a pinned ID.
2. **Gemini through the OpenAI-compatibility endpoint** (`.../v1beta/openai/`). A shim; tool-calling and audio features lag the native API. Add a native adapter behind the same `Provider` interface.
3. **Regex model ladder** (`model_ladder.py`): complexity and "quality" judged by regexes on the prompt and reply (`_REFUSAL_RE`, `_GENERIC_RE`), with hard-coded provider sets. Replace with capability-based routing plus measured outcomes.
4. **`edge-tts`** is an unofficial client of a Microsoft endpoint — free but can break without notice. Keep as a fallback, not the default; add an official API voice.
5. **Whisper-in-the-loop wake word.** `wake.py` uses an openWakeWord "hey Jarvis" model plus a Whisper pass on utterances containing the name. It is CPU-heavy, the product word is "Dracula", and the custom model (T7.3) is not trained.
6. **Hindi accuracy** *[LEDGER]*: best local model scores 71.4 % word error, 33 % intent. With API models available, use cloud speech-to-text for Hindi.
7. **Heavy optional stack** in the default install: `nvidia-ml-py`, `easyocr`, `faster-whisper`, `onnxruntime` for every user.
8. **Seven bundled font families** in the HUD for a local app (bundle size only).
9. **`uv.lock` excludes Linux** (`tflite-runtime` has no cp312 wheel) although Linux is a declared target.
10. **Python pinned `>=3.12,<3.13`** — one minor version only.
11. Deprecated FastAPI pattern: one `on_event` use noted by scan *[STATIC]*.

---

## 5. Product gaps for "a proper automated assistant"

* Only **38 of 232** registered tools are offered to the model. Missing for an automation assistant: web search/fetch (read-only), calendar and reminders (persistent), email read/draft (send stays confirm-only), file write within user folders under a contract, an allow-listed shell. 194 registered tools are unreachable dead weight until decided.
* No persistent task/goal memory surfaced to the user beyond `background_tasks`/`scheduler`; verify they survive restarts (`background_tasks` claims checkpointing).
* Marathi/Bhojpuri packs await native-speaker review *[LEDGER]*.
* Flagship e2e (T5.9, real Kimi + Google sign-in) has never run *[LEDGER]*.

## 6. The orb *[VERIFIED + LEDGER]*

* Current: a code-drawn wireframe (black disc, white outline, ring/glyph per state) in `dracula/orb/render.py` using Pillow; no designed assets, no icon set, no brand.
* Windows transparency uses `WS_EX_LAYERED` + a **colour key**, which cannot antialias: the author measured a lime fringe at corners and the card edges (DEC-010). No soft glow is possible with it.
* Click-through orb cannot be dragged (DEC-011 trade-off).
* No Linux (X11/Wayland) overlay path, and `pywebview` is not installed there.
* Nobody has watched it react to speech (T4.5) *[LEDGER]*.
* Branding still JARVIS: cyan arc-reactor `assets/logo.svg`, HUD "holographic" default theme, README logo alt "JARVIS Logo".

## 7. Hygiene and naming

* **236** `jarvis` mentions in 58 files under `src/`, **87** in `ui/`, `JARVIS_*` env vars, `jarvis.db`, `jarvis.log`, keyring service `"jarvis"`, logger `"jarvis"`. Nested package `src/dracula/dracula/`.
* Documentation sprawl: `STATUS.md` 144 KB, `PRD.md` 80 KB, `CONTEXT.md` 51 KB, `Project plan.md` 52 KB, `AGENT_INTEGRATION_PLAN.md`, `FEATURE_IDEAS.md`, plus two stub files (`SPEC.md`, `initial task.md`) and duplicates in `docs/plan/`. `AGENTS.md` still points to `src/jarvis/` paths.
* `screenshots/` carries 5.2 MB of PNGs, 4 of them JARVIS-era HUD shots.
* Unpinned/unclear: `requirements*.txt` mirrors drift from `pyproject.toml`.

## 8. What is already good — keep it

Task Contract and gate design, `HMAC`-chained audit log, constant-time token + Origin + Host checks on the loopback gateway, the verifier-before-claim rule, Hindi/English pack engine with golden tests, provider router with custom endpoints (this is the hook for the future local model), the "every drawable orb state must be reachable" guard test, and the honesty ledger discipline.

## 9. Remaining work, in numbers

* **23 / 64 ledger tasks open (36 %)** — 13 unit-tested only, 8 in progress, 1 blocked, 1 not started.
* **13 defects** above (D-01..D-13) and **21 failing/erroring tests** on Linux.
* **~9 workstreams** in the plan: stabilise, supervise, harden API providers, voice, orb/branding, Linux, capabilities, hygiene, release.
* Items that **need a human or hardware** and cannot be automated: T4.5 (watch the orb), T5.5/T5.9 (real Chrome + Kimi/Google), T6.6 (live Linux X11), T7.2 (record real speech), T10.5 (clean VM install), T0.3 (file upstream licence issue), native-speaker pack reviews.
