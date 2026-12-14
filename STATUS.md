# Status

Next action: `R4.5` Audit superseded docs in `docs/` (keeping test-referenced files) and trim `STATUS.md` into concise one-glance status + ledger.

## Remaining Work Progress (`docs/archive/REMAINING_WORK.md`)

| Task | Scope | State | Evidence | Windows | Linux |
|---|---|---|---|---|---|
| R0.1 | `web_fetch` & URL SSRF guard (`core/net_guard.py`: DNS validation, non-canonical IPv4/NAT64/IPv6, IP pinning, hop-by-hop redirects) | **passed** | `uv run --no-sync pytest -q tests/dracula/test_ssrf_r01.py tests/dracula/test_phase_c7.py tests/dracula/test_phase_c8.py` against local `ThreadingHTTPServer` (`hits == []`) + fake DNS/redirect/rebind mocks; updated `docs/TOOLS.md` & `docs/SECURITY_CHECKLIST.md` | passed | unit-tested (CI pending) |
| R1.1 | Supervisor default launch path (`__main__.py`, `supervisor.py`, `--direct` debug, docs) | **passed** | `uv run --no-sync pytest -q tests/dracula/test_r1_supervision.py tests/dracula/test_phase_c2.py` (`11 passed`: real `python -m dracula --no-window --port ...` spawns `supervisor -> core` + `/api/health` 200; fixed `startup_grace_s` clock bug) | passed | unit-tested (CI pending) |
| R1.2 | Exit policies (`always`/`on-failure`/`never`), `EXIT_UNAVAILABLE=78`, recoverable safe mode & `/api/health` | **passed** | `uv run --no-sync pytest -q tests/dracula/test_r1_supervision.py tests/dracula/test_phase_c2.py` (`12 passed`: exit 0 on-failure & `EXIT_UNAVAILABLE` leave breaker clean; core kill leaves `safe_mode=False`; auto-recovery timer + `/api/control/exit-safe-mode` flag exit safe mode; Ruff clean) | passed | unit-tested (CI pending) |
| R1.3 | Supervised `orb` (error when core down) & real `core/voice_child.py` (`DRACULA_VOICE_EXTERNAL`) | **passed** | `uv run --no-sync pytest -q tests/dracula/test_r1_supervision.py tests/dracula/test_phase_c4.py` (`28 passed`) & `tests/chaos/test_chaos_suite.py` (`test_chaos_b` kills real `dracula voice` child while real `dracula core` stays healthy; Ruff clean) | passed | unit-tested (CI pending) |
| R1.4 | All `create_task` & `ensure_future` routed through `core/task_supervisor.py` | **passed** | `uv run --no-sync pytest -q tests/dracula/test_phase_c2.py tests/dracula/test_taint_and_kill.py` (`23 passed`; extended `test_c24_no_bare_create_task_outside_supervisor` to forbid `ensure_future(`; Ruff clean) | passed | unit-tested (CI pending) |
| R1.5 | `pytest-randomly` dev dep (`DEC-022`), `Hub.stop()` + `conftest.py` isolation & 5-seed CI | **passed** | `uv run --locked pytest -q -rs --deselect tests/test_macos_desktop.py --randomly-seed=1` (`2037 passed, 15 skipped, 12 deselected`); 5-seed loop (`1, 3, 7, 42, 99`: `93 passed` each); `gen_requirements.py --check` & Ruff clean | passed | unit-tested (CI on push) |
| R1.6 | Keyringless `vault.enc` fallback for audit MAC key/head & `doctor` `_audit_chain` warning | **passed** | `uv run --no-sync pytest -q tests/dracula/test_r1_supervision.py tests/dracula/test_audit_chain.py tests/dracula/test_phase_c1.py tests/test_host.py` (`84 passed, 3 skipped`; verifies `vault.enc` seals & verifies rows when keyring raises `KeyringError` and `doctor` WARNs on unsealed rows) | passed | unit-tested (CI on push) |
| R1.7 | 60-min soak & fault-injection runner (`scripts/soak.py`, human-gated `H6`) | **human-gated (script ready)** | `scripts/soak.py --duration-s 5 --kill-interval-s 2` (`ok: true`, `rss_growth_pct: 0.0`, `voice_kills: 2`, `voice_restarts: 2`, `audit_intact: true`, Ruff clean); full 60m `--duration-s 3600` (`H6`) awaits human run | 5s smoke passed (60m H6 open) | not run (H6 open) |
| R2.1 | Real Linux GTK3 ARGB + input-shape / LayerShell overlay (`core/orb/linux_overlay.py`, `window.py`, `child.py`, `doctor.py`) | **passed (Win32 mocked; real GTK on Linux Xvfb)** | `uv run --no-sync pytest -q tests/dracula/test_r2_orb.py tests/dracula/test_orb_window.py tests/dracula/test_orb_transparency.py tests/dracula/test_orb_position_roundtrip.py tests/dracula/test_orb_states_reachable.py tests/dracula/test_phase_c4.py tests/dracula/test_linux_stage6.py tests/test_host.py` (`204 passed, 4 skipped`: X11 ARGB visual + Cairo `FORMAT_ARGB32` + `input_shape_combine_region`, Wayland `GtkLayerShell`, GNOME `tray_fallback`, Linux `OrbWindow` without `pywebview`, headless `EXIT_UNAVAILABLE`); Ruff clean | unit-tested (mocked GTK) | CI GTK3/Xvfb test + H2 real Wayland |
| R2.2 | Orb design fidelity (`render.py`: glow, specular, open-palm `g_hand`, tapering comet, reactive pulse), `voice_child` -> `/ws/voice` level forwarding & golden sprite/sequence tests | **passed** | `uv run --no-sync pytest -q tests/dracula/test_r2_orb.py tests/dracula/test_orb.py tests/dracula/test_orb_transparency.py tests/dracula/test_orb_window.py tests/dracula/test_orb_position_roundtrip.py tests/dracula/test_orb_states_reachable.py tests/dracula/test_phase_c4.py tests/dracula/test_r1_supervision.py tests/test_core.py` (`270 passed, 1 skipped`: all 9 `design/orb/png/*@112.png` sprites and `appear_0..7` / `error_0..7` frames `<= 2%` premultiplied RGBA error — `0.0000`–`0.0192`, `0` `#00ff00` colour-key pixels, `/ws/voice` live `voice.level` forwarded to `/ws` orb); Ruff clean | passed | CI on push |
| R2.3 | Visual orb selftest CLI (`--orb-selftest`, `core/orb/selftest.py`): 9 state PNGs + card + real Win32 `UpdateLayeredWindow` / Linux GTK probe | **passed (script + Win32 UpdateLayeredWindow; human H1 open)** | `uv run --no-sync dracula --orb-selftest` & `uv run --no-sync pytest -q tests/dracula/test_r2_orb.py` (`win32_layered`, `states_applied` all `True`, `9` orb PNGs + `approval_card.png` + `report.json` written to temp/data dir); Ruff clean | passed (Win32 `UpdateLayeredWindow`; human H1 open) | CI on push |
| R2.4 | Tray `win_icon_path()` (`design/app_icon/dracula.ico`), `shell.py` Win32 icon, `build_linux.sh` `dracula_icon_256.png` fix & asset parity | **passed** | `uv run --no-sync pytest -q tests/dracula/test_r2_orb.py tests/dracula/test_phase_c4.py tests/test_background.py` (`win_icon_path` -> `design/app_icon/dracula.ico`, `packaging/icons/*` byte-identical to `design/app_icon/*`, `dracula.desktop` / AppStream XML / `build_linux.sh` verified); Ruff clean | passed | CI on push |
| R3.1 | Remove `hey_jarvis` default wake download/load (`wake.py`, `test_wake_model_gate.py`, `DEC-023`); default two-stage VAD + "Dracula" verification (`dracula*.onnx` stays 2h-gated `T7.3`) | **passed (code + DEC-023; 2h `dracula.onnx` training human-gated `T7.3`)** | `uv run --no-sync pytest -q tests/dracula/test_wake_model_gate.py tests/dracula/test_wake_unicode.py tests/dracula/test_phase_c5.py tests/test_capabilities.py` (refuses un-gated `dracula_v1.onnx` and implicit `hey_jarvis` download; allows `include_jarvis_alias=True`; `load_model()` gracefully falls back to `None` -> VAD+STT); Ruff clean | passed (`dracula.onnx` T7.3 human-gated) | CI on push |
| R3.2 | Live Gemini API STT benchmark (`model_sweep.py --backend api`, `models.yaml` live `gemini-flash-lite-latest`, `speech.py` Hinglish script prompt, `packs/hi.yaml` + golden tests -> `docs/eval_voice.md`) | **passed (live Gemini API over 10 synthetic EN/HI clips; real recordings T7.2 open)** | `uv run --no-sync python scripts/model_sweep.py --backend api --engine gemini` (`en`: **0.0% WER / 100% intent (4/4)**; `hi`: **35.7% WER / 100% intent (6/6)** on `gemini-flash-lite-latest`); fixed `gemini-2.5-flash` (404) & `gemini-flash-latest` (35s timeout) in `models.yaml`; pytest (`test_nlu_packs.py`, `test_phase_c5.py`, `test_phase_c3.py`) & Ruff clean | passed (live Gemini synthetic corpus) | CI mocked tests |
| R3.3 | Real-recording gates (`T7.2` noisy-room/Hindi recordings, `T7.3` 2h false-wake audio, `T2.6` native `mr`/`bho` speaker review — `H4`/`H5`) | **human-gated** | Requires physical human audio recordings & native Marathi/Bhojpuri review; synthetic fallback never presented as real speech proof | human-gated | human-gated |
| R4.1 | `scripts/gen_readme_counts.py` + generated markers in `README.md`/`docs/TOOLS.md` & cross-OS `test_phase_c9.py` fix (`237` Win / `236` POSIX) | **passed** | `uv run --no-sync python scripts/gen_readme_counts.py --check` (`50 offered / 237 Win, 236 POSIX registered`), `uv run --no-sync pytest -q tests/dracula/test_phase_c9.py` & Ruff clean; stale `38/232` & `2017` removed | passed | CI on push |
| R4.2 | CI workflow updates (`python3-gi-cairo`, `gen_readme_counts --check`, Linux `systemd-analyze verify`, `npm audit` + `pip-audit`) | **passed (YAML parsed + local checks; CI runner triggers on push)** | `yaml.safe_load('.github/workflows/ci.yml')` clean; `gen_readme_counts --check`, `gen_requirements --check`, `licence_audit --check`, `security_scan.py` & `npm audit` pass locally | passed (local checks) | CI on push |
| R4.3 | Android companion package rename (`com.dracula.app`, `DraculaClient.kt`, `Theme.Dracula`, `check_no_jarvis.py --strict` expanded to `android/`) | **passed (`check_no_jarvis --strict`); Gradle build unavailable (no Android SDK)** | `uv run --no-sync python scripts/check_no_jarvis.py --strict` (`0` non-shim hits across `src`, `ui/src`, `scripts`, `android`), `tests/dracula/test_phase_c1.py` (`7 passed`), Ruff clean; Android SDK absent locally | passed (`check_no_jarvis`; Gradle build `unavailable`) | CI checks `check_no_jarvis --strict` |
| R4.4 | `THIRD_PARTY_NOTICES.md` provenance updated (`OpenJarvis` inspiration + Dracula asset replacement note) | **passed** | `uv run --no-sync python scripts/licence_audit.py --check` (`0` disallowed AGPL/GPL packages; `THIRD_PARTY_NOTICES.md` reviewed) | passed | CI on push |
| R4.5 | Superseded plan/audit doc cleanup & `STATUS.md` concise formatting | not started | — | — | — |
| R5–R9 | Live provider matrix & privacy-local outbound test, tool disposition audit, Linux VM E2E, release prep & H1–H9 human checklist | not started | — | — | — |

## Completion Plan Progress (`docs/plan/completion/02_IMPLEMENTATION_PLAN.md`)

| Phase | Scope | State | Evidence | Windows | Linux |
|---|---|---|---|---|---|
| C0 | Stabilization, deps, packaging & audit prep (`C0.1`–`C0.10`) | verified (local) | `pyproject.toml` + `uv.lock`, `gen_requirements.py --check`, `check_no_jarvis.py`, JSON logging, X11 hotkey validation, specialist PID isolation (`b0b0bf3`); Windows/macOS CI green on `6a8a0cb`; Linux CI failures (`851c7f1`) set aside until C6 | passed | unit-tested (CI red) |
| C1 | Rebrand (`jarvis` → `dracula`), `core/` flatten & data migration (`C1.1`–`C1.6`) | verified (Windows) | Flattened `src/dracula/core/` (`29ffb5d`), `DRACULA_*` env + `dracula.db`/keyring migration (`c238890`), Dracula SVG/ICO/PNG & `#050505`/`#D4142E` HUD theme, `check_no_jarvis.py --strict` (`0` non-shim hits, `22` shims), archived legacy planning docs (`docs/archive/`), full T0–T10 ledger retained in `STATUS.md`, Python `1895 passed, 12 skipped, 12 deselected`, HUD `25 passed` + Vite build, Ruff clean, `dracula --doctor` `16 passed, 1 warning, 0 failed` | passed | not run |
| C2 | Crash resistance, supervisor, `TaskSupervisor`, SQLite migrations & chaos suite | verified (chaos suite; 60m soak open) | Stdlib `supervisor.py` (Job Object / `prctl`, HTTP + JSON pipe health, backoff, `CrashLoopBreaker` safe mode), `core/instance.py`, `crash.py`, `TaskSupervisor` (0 bare `create_task` outside `task_supervisor.py`, D-03/D-05 fixed), `Healer.recover_all` watchdogs, `store.py` (`user_version=2`, `run_journal`, `VACUUM INTO` backups, corruption restore), `core/atomic.py`, `speech.stop()` <=200ms kill switch, `DEC-017` (`advanced.self_repair=false`), `doctor.boot_check` + `--bundle`, `tests/dracula/test_phase_c2.py` & `tests/chaos/test_chaos_suite.py` (a–j); Python `1910 passed, 12 skipped, 12 deselected`, Ruff clean | passed | not run |
| C3 | LLM router hardening, Gemini SDK adapter, circuit breaker, model discovery | verified (Windows + live Gemini) | `providers/models.yaml` + `catalog.py` + `scripts/check_models.py` (0 pinned flash defaults), `GeminiNativeProvider` (`generativelanguage.googleapis.com/v1beta`, live `list_models` `27` models & live `gemini-3-flash-preview` tool call verified), 12-case parametrised `tests/providers/contract/test_provider_contract.py`, `Router` (`CircuitBreaker`, `Retry-After` backoff/jitter, hedged fallback, `allow_fallback=False` idempotency guard, daily token cap & `/api/health` snapshot), single-turn `Orchestrator` arg-repair net + fuzz suite, task-class `ModelLadder`, 6-channel injection pack, `LocalModelProvider` (`dracula-local`), `privacy_mode="local"` blocking cloud speech/Edge TTS, Fernet `vault.enc` fallback + `doctor._keystore` warning; Python `1934 passed, 12 skipped, 12 deselected`, Ruff clean | passed | not run |
| C4 | Always-on-top Orb (Win32 layered = Done; Linux GTK3/LayerShell added in `R2.1`), 6 orb states, cards & tray | verified (automated; T4.5/H1/H2 human open) | Extracted supplied `design/` assets (`263` files), `DEC-018` Pillow-only 4× analytic port driven by `design/orb/orb_tokens.json` (`spec.py`, `render.py` with `#D4142E` ember crescent, 4-corner approval arcs, 5-bar speaking wave, dashed thinking rim + typing dots, handoff dotted ring, acting progress arc), `core/orb/layered.py` (`UpdateLayeredWindow` premultiplied BGRA, 6 px/`Alt` drag handle, `SPI_GETCLIENTAREAANIMATION` / GNOME reduced motion, live-region accessibility text), `core/orb/linux_overlay.py` (GTK3 ARGB + `input_shape_combine_region` + Wayland LayerShell/`tray_fallback` in `R2.1`), `core/orb/child.py` isolated `/ws` orb process (`dracula orb`), `tray.py` state/mono/color PNG assets & mic-honesty guard, `packaging/icons/` (`dracula.ico` + PNGs) + `dracula.desktop` + AppStream XML; Python `1959 passed, 12 skipped, 12 deselected`, Ruff clean, `check_no_jarvis.py --strict` clean | passed (`T4.5`/`H1` human confirm open) | `R2.1` GTK3/LayerShell added (CI GTK3 / real X11+Wayland H2 open) |
| C5 | Voice pipeline replacement (VAD, multilingual wake, API STT/TTS, barge-in) | verified (automated + live Gemini STT; T7.2/T7.3/T2.6 human open) | `DEC-019`, `core/vad.py` (`VoiceActivityDetector` spectral/ZCR + Silero/WebRTC backend detection), `wake_model.py` SHA-256 checksum gate, `wake.py` 2-stage VAD + 2s bounded wake verification window (`verify_wake_window`) + <=200ms `trigger_barge_in()`, `speech.py` `SpeechToText`/`TextToSpeech` protocols (`GeminiSpeechToText` verified live against `gemini-3-flash-preview` audio `inlineData`, `OpenAIWhisperSTT` with Hinglish code-switch prompt, `DeepgramSTT`, `LocalWhisperSTT`), `TTS_FALLBACK_ORDER` elevating official APIs & `piper`/`system` above last-resort `edge_tts`, `doctor._speech_tts` warning when `edge_tts` active, `scripts/model_sweep.py --backend api`; EN/HI `eval/manifest.yaml` mocked API-to-NLU gate passed; real 2h/room recordings (`T7.2`/`T7.3`) & `mr`/`bho` native review (`T2.6`) remain human-gated; Python `1965 passed, 12 skipped, 12 deselected`, Ruff clean | passed | unit-tested (CI in C6) |
| C6 | Linux platform parity, systemd unit, Linux CI runner & real-desktop gate | verified (Windows + Linux specs; CI run triggered on push / human X11+Wayland open) | `scripts/linux_setup.sh` (non-mutating Ubuntu apt/binding audit), `docs/LINUX.md` + updated `docs/INSTALL.md`, `shell.py` Linux browser HUD fallback when `pywebview` WebKit unavailable, `scripts/install_linux.py` (`~/.config/systemd/user/dracula.service` with `Restart=on-failure` + `WatchdogSec=30`, XDG autostart, hicolor icons), `doctor._clipboard()` Xvfb headless selection WARN fix, `.github/workflows/ci.yml` (`xvfb-run -a -s "-screen 0 1280x800x24"` + GTK3/AT-SPI apt deps), `DEC-020` (AppImage over Flatpak); Python `1970 passed, 12 skipped, 12 deselected`, Ruff clean | passed | unit-tested (CI triggered on push; real X11/Wayland human open) |
| C7 | Safe capabilities, timer unification (`D-06`), dead-tool audit & `docs/TOOLS.md` | verified (Windows; SSRF fixed in R0.1) | Unified SQLite `TimerManager` (`timers.py` + `timer_tools.py`, `D-06` volatile dicts removed, reboot `missed_policy="fire"|"skip"`, closed-hub fallback guard), `web_search` & `web_fetch` (initial static check had non-canonical IPv4/rebinding bypass; fully fixed in `R0.1`), SQLite `calendar_list` & `Tier.T3` `calendar_create`, local `email_draft` (`Tier.T1`) + `sensitive`-enforced `session_grants` guard (`policy.py`), `OutcomeVerifier` C7 verifiers + multi-step `acting index/total` & verifier-failure hard stop (`orchestrator.py`), tool inventory in `docs/TOOLS.md` | passed | unit-tested (CI on push) |
| C8 | Security re-audit, expanded fuzz suite & dead-code sweep | verified (Windows) | Upgraded `scripts/licence_audit.py --check` (`pyproject.toml` runtime deps, 0 disallowed AGPL/GPL), added `scripts/security_scan.py` (0 leaked keys, `.env`/`*.sqlite*`/`vault.enc` gitignore + history clean, `DEC-017` enforced), updated `THIRD_PARTY_NOTICES.md` & `.github/workflows/ci.yml` (`npm audit --omit=dev --audit-level=high` = 0 vulns), expanded `docs/SECURITY_CHECKLIST.md` for C2–C7 boundaries, pruned dead `_parse_dt` (`scheduler.py`), added 320-case C7 Args/SSRF/Gemini SSE fuzz & hygiene suite (`tests/dracula/test_phase_c8.py`); Python `2014 passed, 13 skipped, 12 deselected`, HUD `25 passed`, Ruff clean, `check_no_jarvis.py --strict` clean | passed | unit-tested (CI on push) |
| C9 | Final polish, onboarding flow, installers & release ledger | verified (Windows) | `C9.1`–`C9.5`: updated `ui/src/Onboarding.tsx` (`8`-step HUD wizard including `voice` language/`Test Microphone`/orb state preview, removed stale `'J.A.R.V.I.S'` fallback, updated `9 LLM providers`), added optional `appimagetool` AppImage packaging to `packaging/build_linux.sh`, verified `scripts/uninstall.py` dry-run & clean temp removal, added `DEC-021` (manual signed releases only; no silent unverified auto-update), polished `README.md` counts & honest limits (`Hindi`/`Wayland`/`UAC`/`LICENSE`), `tests/dracula/test_phase_c9.py`; Python `2017 passed, 13 skipped, 12 deselected`, HUD `25 passed` + Vite build clean, Ruff clean, `check_no_jarvis.py --strict` clean, `gen_requirements.py --check` clean, `licence_audit.py --check` clean, `security_scan.py` clean, `dracula --doctor` `17 passed, 1 warnings, 0 failed` | passed | unit-tested (CI on push) |

## Legacy Build Ledger (T0–T10 Summary)

| Stage | State | Notes |
|---|---|---|
| Stage 0–1 (Baseline, allowlist, Task Contract, audit chain) | verified (local) | T0.3 upstream GitHub LICENSE issue stays open (requires user GitHub account); `dracula audit verify` untested on live multi-hour user session |
| Stage 2 (Bilingual EN/HI NLU packs & MR/BH beta) | partial / in progress | English golden set passes; Hindi end-to-end STT accuracy misses gate; `mr.yaml`/`bh.yaml` remain `status: beta` pending native speaker review |
| Stage 3–4 (Chrome launch, desktop UIA, Orb v1, cards, tray) | unit-tested / human checks open | Hardware/human visual checks (`orb_live_check.py`, approval card click, desktop click-through confirmation) remain open |
| Stage 5 (Extension bridge, site packs, login handoff, dictation) | verified (mock Chromium) | `T5.5` profile pairing & `T5.9` live Kimi/Google credential handoff remain human-gated |
| Stage 6 (Linux host, AT-SPI, X11/Wayland CLI) | unit-tested only | Mocked on Windows; Linux CI `Step 11`/`Step 13` failed on Xvfb (`851c7f1`) and are explicitly set aside per user until C6 |
| Stage 7–10 (PTT, eval harness, learning, hardening, package rename, skills) | verified (Windows) | `T7.1`–`T7.3` physical key + 2h noisy room corpus and `T10.5` clean VM installer remain manual/hardware-gated |
| Integrations 0–7 (ULTRON, Browser Use, UFO², 01 evaluation) | unit-tested / `.env` ready | Archives unpacked into `external/`; optional `.venv-browser-use` / `.venv-ufo2` live runs await explicit user setup (`scripts/setup_local_specialists.py`) |

## Blocked & Open Gates

1. **GitHub Actions Linux runner failures (`851c7f1`, `Step 11` Python tests & `Step 13` Doctor):** Set aside per user directive while executing Phases C1–C5 locally; will be fixed and re-verified on Linux in Phase C6.
2. **Human / hardware / external checks (never mocked):** `T0.3` upstream `LICENSE` issue, `T2.6` native Marathi/Bhojpuri review, `T4.5` visual orb/click-through confirm, `T5.5`/`T5.9` live Chrome Google/Kimi test, `T7.2` 2h live microphone corpus, `T10.5` fresh Windows/Ubuntu VM installer test.

## Verified Facts About Libraries

See the `Verified facts about libraries` section inside **Full Historical Build Ledger (T0–T10 & Integrations)** below.

---

## Full Historical Build Ledger (T0–T10 & Integrations)

**Correction to the T4.4 entry below, recorded 2026-12-05.** An **eighth defect** was found after it was written, and it is the one that would have made the manual check fail immediately. `hub.summon` was bound straight to `bring_forward`, so **the wake word raised the HUD and never showed the orb** - only the global hotkey ever called `OrbHost.appear`. The plan's headline gesture is saying the wake word and watching the orb react, and that path never touched the orb. Every orb test passed because they all drive `OrbHost` directly rather than the path a user takes; the broken thing was a binding in the entry point. Fixed by composing the summon from both halves in a module-level `summon_actions(bring_forward=, show_orb=)` so a test can assert both run. Five tests cover both present, each half missing, both missing, and an exception not being swallowed. Committed as `154b2c3`.

**A ninth defect, found while checking my own change, 2026-12-05.** `OrbHost.dismiss`'s new `DISMISSABLE` set listed `success` alongside `idle` and `error`, and asserting that made me check which producer can reach it: **`controller.py` never mentioned `success` at all.** `spec.LOOKS` draws a check glyph and the label DONE, `visible_for` would show it - and nothing could select it. `precedence` had no branch and `on_event` set no flag, so `assistant.done` cleared the run and the orb fell back to breathing `idle`: **after every successful job, the orb said nothing had happened.** The identical shape to the `error` defect already recorded, and found the same way - by asking which producer can reach the state the renderer knows how to draw, rather than by reading the renderer. Fixed with a `_success` flag, a `precedence` branch ranked just below `error`, set on `assistant.done` and cleared on `error`, on any new activity and in `hide()`. Four tests cover it. Committed with the controller fix.

**A guard against the whole family, 2026-12-05.** Five of the defects below share exactly one shape: a face the renderer draws perfectly, which nothing can select. Each passed its own tests because those tests drove the code directly, so an entire wiring layer could be absent while the suite stayed green. Fixing the fifth made the pattern obvious enough to close properly rather than one instance at a time: `tests/dracula/test_orb_states_reachable.py` walks `spec.LOOKS` and asserts every drawable state is reachable through the real `OrbController`, plus that the window is willing to show it, plus that a newly added face has a probe at all. **The guard was itself verified by removing the `success` branch and watching it fail** - 1 failed, 22 passed - because a test that passes with and without the fix proves nothing. `idle` and `hidden` are excluded from the message-driven path (they come from `appear()` and `dismiss()`), and that exclusion is itself asserted so a failing state cannot be quietly moved into it. 23 tests. Full suite **1669 passed, 23 skipped**; ruff clean.

**A tenth defect, and the one the earlier note had already half-admitted, 2026-12-06.** The orb's position was **read but never written**. `position.py` was complete and covered - `clamp`, `default_box`, `load`, `moved` - `_saved_orb_position` read `orb_position` on every start, and `origin` passed it straight into `load_box`. Nothing anywhere wrote that key, so the read always returned `None` and the orb was placed at the default corner as though it had never been moved. **`position.moved` had three passing tests and no callers**, which is the tell for this whole family: a helper that is tested and never called is usually the missing half of a pair. Fixed by giving `OrbWindow` an injected `on_move` writer, adding `remember()` (which uses `moved` to ignore clicks and one-pixel wobbles) and `reset_position()` as the escape hatch for a remembered point that clamps somewhere useless, and wiring `_orb_position_writer` in the entry point. Fifteen tests in `tests/dracula/test_orb_position_roundtrip.py` close the loop - store to reader to placement - rather than testing each half.

**One of those tests was written because the first fourteen were not enough.** They called the writer and the reader directly, so deleting the single line in `main()` that hands the writer to the window left all fourteen green and the feature dead - the same defect shape again, one level up. A fifteenth test asserts that assignment is present in `main()`'s source. That is weaker than running the line and is recorded as such; it has precedent here, since `test_start_at_login.py` reads its module's source to prove no machine-wide registry write exists. It earned its place immediately: it caught a real regression I introduced minutes after writing it, when a failed mutation left the assignment deleted. Full suite **1451 passed**; ruff clean.

**Dragging, and the click-through decision, 2026-12-09.** The position loop had been complete and dead: `on_move`, `remember()` and `_orb_position_writer` existed, but no gesture could move the orb, because `easy_drag` is off (it jumps a transparent frameless window on Windows). `page()` now reports screen coordinates to a deliberately narrow four-method `OrbDragApi` through `js_api`; `OrbWindow.begin_drag`/`drag_to`/`end_drag` move the window by the pointer's screen-space delta and call `remember()` once on release; double-click calls `reset_position()`. The delta is screen-relative, not page-relative, because the window moves under the pointer and a client delta would feed its own motion back and accelerate. 10 new checks in `test_orb_position_roundtrip.py` cover movement, save-on-release, clicks, 1 px wobble, the narrow bridge and the wiring argument. Click-through is **DEC-011**: the orb is `WS_EX_TRANSPARENT` while it shows, and the style is removed when a card is drawn, because the card's buttons need the mouse. The switch is made inside `OrbWindow.render` and `render_card`, the only two places that know which surface is on screen. **The cost is recorded:** a click-through orb cannot be dragged while that style is active; if that proves to be a real problem in use, the fallback is a small interactive drag handle, not a Win32 message-loop subclass. Targeted orb suite **93 passed**; ruff clean.

Next action (2026-12-12):

1. **All 10 build stages & `AGENT_INTEGRATION_PLAN.md` Stages 0–7 implemented and verified on Windows 11:** Full Python suite **1877 passed, 24 skipped**, HUD **24 passed** + Vite build clean, Ruff clean, `uv run dracula --doctor` **16 passed, 1 warning** (`38` offered tools, `232` registered).
2. **Local archive extraction, `.env`, & requirements complete:** `scripts/setup_local_specialists.py` unpacked bundled `browser-use-main.zip -> external/browser-use`, `UFO-main.zip -> external/UFO`, `ULTRON-main.zip -> external/ULTRON`, and `01-main.zip -> external/01` (inspection only per AGPL `DEC-012`); `requirements.txt`, `requirements-browser-use.txt`, `requirements-ufo2.txt`, `.env.example`, `.env`, stdlib `load_dotenv` (`config.py`), and `GEMINI_API_KEY`/`GOOGLE_API_KEY` secret fallback (`secrets.py`) added and verified.
3. **Human / hardware / external checks still open (not automated bugs):** Stage 4 (`scripts/orb_live_check.py`, approval card click), Stage 5 (`T5.5` Chrome onboarding pairing, `T5.9` live Kimi/Google login), Stage 6 (live Linux X11/Wayland host), `T7.1`–`T7.3` physical/2h audio corpus, `T10.5` fresh Windows/Ubuntu clean VM install, live isolated specialist venv installs (`setup_local_specialists.py --all`), `T0.3` upstream `ankitjha67/JARVIS` `LICENSE` issue.

T4.4 built the window that hosts the orb and the approval card, and it is wired end to end and **measured drawing on this machine**: captured with `PrintWindow`, the window shows a blank frame when hidden, a real orb when listening, and a red one on a fault. What remains unproven is not the pixels but the *person* — nobody has watched it react to a spoken command with their own eyes.

**Writing that check found four more defects - in the check itself, 2026-12-06.** A check that produces a false failure is worse than no check: it sends someone to fix a feature that already works, and T4.5 is run once, by a person. The first version of scripts/orb_live_check.py would have done exactly that, four times over. (1) It set state and slept, never calling tick - on_event and appear only record state, so the window would have been blank for every step. (2) It never ended speech or the voice session, so the speaking flag stayed set - and speaking is deliberately not in DISMISSABLE, so the 8 s dismissal would have been reported broken. (3) It claimed speaking and handoff while the run still held acting, and RUN_STATES outranks both, so the person would have watched the acting face while being told it was speaking. (4) A fault is not cleared by a plain state idle - only real activity clears it - so the orb would have stayed on the error face for ever and the dismissal would have failed too. All four were found by replaying the step list through the real OrbController rather than by running the script, which needs a screen and a human. tests/dracula/test_orb_live_check.py now does that replay and asserts every step resolves to the state it is named for. Full suite 1457 passed; ruff clean. Committed as a75f74b.

T4.4's other half, **start at login**, was inherited already wired and had no test at all. It now has seven: `tray.login_command()` is asserted to use `pythonw.exe` (so no console flashes at every boot), to pass `--background` (so the HUD does not appear over the desktop), and to quote the path; `set_start_at_login` is asserted, against a faked `winreg`, to write exactly one named value under `HKEY_CURRENT_USER` — and the source is checked for `HKEY_LOCAL_MACHINE` so a machine-wide entry, which needs administrator rights and affects every account, cannot creep in. `tests/dracula/test_start_at_login.py`. **Nothing is written to a real registry by the tests.**

Things stay open from Stage 4 and are recorded rather than hidden. The orb's window is always-on-top and frameless and draws each state, but whether the space *around* the orb is genuinely transparent on screen — rather than a dark box — **is now answered, and the answer changed the code.** It was not see-through, and it could not be with the mechanism in use: `transparent=True` gives pywebview no layered window on Windows, so the rectangle behind the orb was solid whatever the page painted. `WS_EX_LAYERED` plus a colour key fixes it (DEC-010), and the key colour had to be chosen by sampling every state, because the obvious choice, magenta, was drawn by `thinking` in one frame. The cost falls on the approval card, which shares that window: a colour key cannot antialias, so the card's rounded corners and its 1 px border will meet the key colour at their edges. **No person has looked at the fixed window yet** - the proof is that the corner pixel renders the exact key colour (0, 255, 0) while the orb centre stays (12, 17, 20). Click-through is decided and implemented in **DEC-011** (the orb is click-through, the card is not), but **no person has confirmed that the desktop beneath the orb is actually clickable in use**. T4.1's audio level, while measured from real playback, has not been heard on a speaker by a person. And **no person has clicked a card**: six were rendered and their pixels, corners and aspect ratios checked, and every key and voice word is tested — but a rendered card is not a card somebody used.

T7.2 remains the honest blocker on accuracy rather than a code problem: T7.1's hold/release machine is built and tested, but no test can press a physical key. T7.4's best model improves Hindi from **78.6% to 71.4% word error and 17% to 33% intent**, which still means **two Hindi commands in three do not work**, and every number is `edge-tts` output — the easiest input a recogniser will ever get. `docs/T7.2-recording.md` is the procedure; until somebody records real speech in a real room, there is no honest way to say whether Hindi is 33% or 60% in a kitchen.

Stage 2's gate — "English and Hindi commands for the 10 most common actions work in text mode" — **is not met**. English meets it and exceeds it. Hindi does not, and the two things that were supposed to fix it have now both been tried: better packs (T2.3, T2.6) and a better model (T7.4). Both helped. Neither closed it.

T2.6 is **`in progress`, not verified**, and deliberately so: the work order's bar is "a native speaker must review each pack", and no native speaker has. Both packs carry `status: beta` in their own data, which the tests assert, so the caveat travels with the code rather than living only in this file.

Still open from earlier stages, none of them a code problem: nobody has watched hostile page text produce the warning notice in the running HUD (T1.7), `jarvis audit verify` has not run against a real session's database (T1.8), T0.6 stays `in progress` because CI run #2 is red, and T0.3's upstream licence issue needs your GitHub account.

This is the honesty ledger. A task is **verified** only when its "Done when" check ran and passed. A feature that touches the real machine also needs a person to confirm it. States are exactly: `not started`, `in progress`, `unit-tested only`, `verified`, `blocked`.

**Repository state.** Dracula is a fork of JARVIS (`ankitjha67/JARVIS`, inspected at `dd1c35c`), by way of a filesystem copy — the upstream clone in this workspace carries no git history, so Dracula's history begins here. PyGPT (`szczyglis-dev/py-gpt`, inspected at `a6766d0`) is a read-only donor library and is not part of this repository.

**Starting facts recorded at T0.1.**

| Item | Value |
|---|---|
| Host OS | Windows 11 (this machine) |
| Python | pinned `>=3.12,<3.13` by `pyproject.toml`; 3.13 is not compatible |
| Toolchain verified | git 2.52.0.windows.1, uv 0.12.10, node v22.17.1, npm 11.4.2 |
| Git history inherited from upstream | none — tree copy only |
| Database encryption | not implemented; `data/jarvis.db` is plain SQLite until T10.3 |
| Linux support | not implemented upstream (`host._impl = None`) until Stage 6 |

## Stage 0 — Baseline and decisions (plan M0)

| Task | State | Evidence | Windows | Linux |
|---|---|---|---|---|
| T0.1 Fork, branch `dracula`, add plan files | verified | commit `807f5e9` on branch `dracula`; `AGENTS.md`, `SPEC.md`, `docs/plan/`, this file, `docs/DECISIONS.md` (DEC-001…DEC-004) | — | — |
| T0.2 Baseline run on both OS | in progress | `docs/baseline/*.txt` | see below | **unavailable** — no Linux machine |
| T0.3 Licence actions | in progress | `LICENSE`, `THIRD_PARTY_NOTICES.md`, `scripts/licence_audit.py` and `docs/baseline/licence-audit.txt` exist. The upstream issue is **not filed** — it needs a GitHub account (Open questions #2). | — | — |
| T0.4 Host decision DEC-001 | in progress | DEC-001 written from source reading; PyGPT has not been run yet | — | — |
| T0.5 Tool allowlist | verified | `src/jarvis/tools/registry.py` gains `OFFERED`, `RESTRICTED`, `default_allowlist()` and `resolve()`; `schemas()` returns only allowlisted tools. `tests/dracula/test_allowlist.py` (8 checks) asserts the exposed set equals Appendix A exactly. Suite: **241 passed, 23 skipped, 0 failed**. Doctor: `29 tools offered to the model, 231 registered`. | **passed** | not run |
| T0.6 CI on both OS | **in progress** | `.github/workflows/ci.yml` extended with a lint gate on both runners and a `linux-portable` job using `requirements-ci-linux.txt`; `pyproject.toml` lint cleaned 125 → 0. **CI has run (2026-12-04).** Run #1 (T3.4, `63ac818`) was cancelled by run #2. Run #2 (HEAD `75714f5`) failed: Linux job, step 4, exit 2, after 8 s (before any test ran); macOS job, step 9, exit 1 (likely the desktop tests; unconfirmed); Windows showed no error annotation. T0.6 stays `in progress`. | steps pass locally, Actions not run | blocked on tflite-runtime, see below |

### T0.6 — CI, measured 2026-11-30

**What was done.** The fork already shipped a workflow (macOS Apple Silicon + Windows: `uv sync`, HUD build, HUD tests, pytest, doctor, core health check). It was **extended, not replaced**:

| Change | Why |
|---|---|
| `branches: [dracula, master, macos-support]` | The inherited trigger only ran on `master`/`macos-support`, so nothing on Dracula's own branch would ever have run. |
| A `Lint` step (`uv run ruff check src tests`) after the tests | The tree was not lint-clean when inherited. It is now, so the gate is real and not aspirational. |
| A `linux-portable` job | T0.6 asks for `ubuntu-latest`. |

**The Linux job cannot use `uv sync`, and this is the finding that matters.** `pyproject.toml`'s `[tool.uv] environments` lists only Windows and arm64 macOS. That is not an oversight to work around — it is forced:

```
Because tflite-runtime{sys_platform == 'linux'}>=2.8.0 has no wheels with a
matching Python ABI tag (e.g., `cp312`) and openwakeword>=0.6.0 depends on
tflite-runtime{sys_platform == 'linux'}>=2.8.0, we can conclude that
openwakeword>=0.6.0 cannot be used. ... your requirements are unsatisfiable.
```

`tflite-runtime`'s newest wheel is cp311; the project pins `>=3.12,<3.13`. So `uv sync` **cannot** succeed on any Linux runner today. Verified by running `uv pip compile pyproject.toml --python-platform x86_64-unknown-linux-gnu --python-version 3.12`, which exits 1 with the message above. `requirements-ci-linux.txt` was added and **verified resolvable** (exit 0) with the portable subset the tests actually import.

**Lint was not clean, and T0.6 forced that into the open.** The inherited tree had **125 ruff findings**. Working them down was part of making a lint gate honest:

| Action | Count |
|---|---|
| Mechanical, auto-fixed (import order, unused imports, `datetime.timezone.utc`, f-strings without placeholders, `TimeoutError` alias) | 81 |
| Hand-fixed `subprocess.run` without `check=` (every caller inspects `returncode` itself) | 8 |
| Hand-fixed dead variables and stub code (see the bugs below) | 6 |
| `BLE001` — blind `except`, documented in `pyproject.toml` with its reason | 33 |
| Load-bearing `noqa` restored (`tools/__init__.py` F401, doctor probes, host alias, MCP log handle, thread-offloaded ffmpeg) | 5 sites |
| **Final** | **0** |

**Three real bugs surfaced while doing this**, which is why the cleanup was worth the time rather than a blanket ignore:

1. `music_tools.py` computed a `search_prefix` then discarded it, appending the bare word `filter_type` to the query instead — asking for an album searched for the literal text "album". Now uses the prefix, which also carries `max_results`.
2. `vision.py` had `describe_screen()`, a stub that ignored both its image and its `provider_fn` and returned a placeholder string, plus an `image_to_base64` only it called. Nothing in the tree referenced either. Removed with a note; a real vision path belongs to the task that needs one.
3. `_finish_session` in `focus_tools.py` declared `global _session` while only reading it.

**CI has run (2026-12-04).** Run #1 (T3.4, `63ac818`) was cancelled by run #2. Run #2 (HEAD `75714f5`) failed: Linux job, step 4, exit 2, after 8 s (before any test ran); macOS job, step 9, exit 1 (likely the desktop tests; unconfirmed); Windows showed no error annotation. T0.6 stays `in progress`.

**Independent Linux run, 2026-12-09:** with numpy, pillow and av added to the Linux recipe, `pytest` was run independently. The command and result belong in the T0.7 evidence.

### T0.5 — the tool allowlist, measured 2026-11-30

**What was wrong.** `schemas()` returned every tool in `REGISTRY` — 231 of them — so the model was offered the whole tree, including `chrome_run_js` (runs arbitrary script in a page) and the six other CDP Chrome tools. Those cannot reach the user's real Chrome profile at all: Chrome 136 and later ignore `--remote-debugging-port` on the default data directory, so the profile there is empty and the tools fail. They were dead weight that also widened the attack surface.

**What now exists.** The allowlist lives in `src/jarvis/tools/registry.py`, next to the registry it governs, because it is a property of the tool set and not of any one caller:

| Group | Count | Behaviour |
|---|---|---|
| `OFFERED` — Appendix A "Keep now" | 21 | Offered to the model and callable |
| `OFFERED` — Appendix A "browser fallback" | 8 | Offered and callable, described as Dracula's own profile |
| `RESTRICTED` — Appendix A "Restrict" (`files_write`, `shell_run`, `process_kill`) | 3 | Registered, **not offered**; callable only with an explicit contract grant |
| `DYNAMIC` — runtime registrations | 0 at start | MCP tools a user configured; granted by `register_dynamic()` |
| Everything else | 199 | Registered for inspection, never offered, never resolvable |

`resolve(name, granted=…)` is now the only sanctioned way to reach a tool by name at execution time. It returns `None` for a name outside the allowlist even though the tool is still in `REGISTRY`, so a model that names a removed tool is refused rather than executed. The orchestrator's three lookups (`_execute`, the fast path, `run_headless`) all go through it.

**The restricted three are deliberately unreachable today.** `_granted_tools()` returns an empty set and says why in its docstring: no Task Contract exists until T1.3, and Appendix A allows those tools "only if the plan's rules are met". T1.3 replaces that one method body; no other orchestrator change is needed. This is a real behaviour change — `shell_run` cannot be called until Stage 1 lands — and it is the intended reading of the work order, not an accident.

**MCP tools would have broken, and no longer do.** MCP servers register tools at runtime, after import, so a static allowlist would have made every user-configured server unreachable. `register_dynamic()` is that one sanctioned path, called by `McpManager._register`, with `unregister_dynamic()` on server removal so a deleted server cannot stay resolvable. The policy fixtures in `tests/test_core.py` use the same function to model "a tool the contract granted" instead of the allowlist being widened to suit the tests.

**Reporting is now honest about the difference.** The HUD integrations payload and `jarvis --doctor` both report offered *and* registered counts, so 29-of-231 is visible rather than the old claim of 231 usable tools.

**Evidence.**

| Check | Result | File |
|---|---|---|
| `uv run pytest -q` | **241 passed, 23 skipped, 0 failed** in 27.71 s (was 233/23 at T0.2; +8 from the new file) | `docs/baseline/windows-pytest-t05-allowlist.txt` |
| `uv run jarvis --doctor` | **16 passed, 0 warnings, 0 failed**; `Tools 29 tools offered to the model, 231 registered` | `docs/baseline/windows-doctor.txt` |
| `tests/dracula/test_allowlist.py` | 8 checks: exposed set equality, registry existence, removed Chrome tools unreachable, restricted tools not offered, a granted restricted tool resolves, unlisted tools unreachable | — |

**Regression found and fixed during T0.5.** Routing every lookup through `resolve()` broke 7 orchestrator policy tests, because their fixtures register synthetic tools (`t_read`, `t_soft`, `t_hard`, `t_nuke`) directly into `REGISTRY` and the allowlist then refused them. Diagnosing it surfaced the MCP problem above, which had not been noticed. Both are fixed by `register_dynamic()` rather than by special-casing production code.

**Two honesty notes.** First, `ruff` reports 125 findings across the inherited tree; 11 were in files T0.5 touched, 6 were auto-fixed and 2 dead-code findings in `run_headless` were hand-fixed. The 3 that remain in `orchestrator.py` are deliberate catch-alls (`BLE001`) in the run guard, the fast-path fallback and the tool-crash handler — narrowing them would let an unexpected exception kill a run. The tree-wide baseline is not clean and T0.5 does not claim to have cleaned it; that belongs to a dedicated task. Second, the Windows result is `unit-tested only` in spirit for the *policy* half: the allowlist is proved by tests, but no person has yet watched the HUD report 29 tools. That confirmation comes with the T0.4 run of the real app.

### T0.2 baseline — Windows, measured 2026-11-30

Commands run in this repository, in this order. Full output in `docs/baseline/`.

| Command | Result | Output file |
|---|---|---|
| `uv sync` | **passed** — 136 packages resolved, 129 checked, 0 errors | `windows-uv-sync.txt` |
| `npm --prefix ui install` | **passed** — 0 vulnerabilities | `windows-npm-install.txt` |
| `npm --prefix ui run build` | **passed** — tsc clean, vite built in 646 ms; `index.js` 363.23 kB, `index.css` 69.06 kB | `windows-ui-build.txt` |
| `uv run pytest -q` | **passed** — 233 passed, 23 skipped, 0 failed in 71.31 s | `windows-pytest.txt` |
| `uv run jarvis --doctor` | **passed** — 16 passed, 0 warnings, 0 failed (2 informational skips) | `windows-doctor.txt` |

**Environment measured by the run itself:** Windows 11 build 26300, AMD64, **Python 3.12.14**, pywebview 6.2.1, 231 tools registered, 219 installed apps, 16 input devices, 11 English system voices, screen capture 173 kB, Windows Vault keyring working, Recycle Bin deletions working.

**What the doctor did not cover on Windows.** `Accessibility` is skipped because UI Automation needs no separate permission on Windows, and `Global hotkeys` are skipped because they register when the app starts rather than in a one-shot check. Neither skip is a failure; both are recorded so the same numbers can be compared on Linux later.

**Linux: unavailable.** This machine runs Windows 11. No Linux host is present, so the T0.2 Linux half has not run and is not being reported as passing. The work order expects Linux failures here; they cannot be measured until a Linux machine or CI runner exists (T0.6 adds `ubuntu-latest`, which is where the Linux baseline will first be produced).

**Difference from the upstream record.** Upstream's `CONTEXT.md` records 228 passing tests on its author's machine. This machine runs **233 passed, 23 skipped**. The 5 extra passes are accounted for by the environment, not by a code change: `tests/test_nvidia_speech.py` and `tests/test_voicestudio_speech.py` contain network-free tests that were already in the tree. No test was added, removed or edited in T0.1, so the tree under test is exactly the upstream tree plus documentation.

**One warning, not a failure.** `tests/test_host.py::test_doctor_reports_every_check_without_raising` emits `DeprecationWarning: mss.mss is deprecated … use mss.MSS` from `src/jarvis/vision.py:32`. It is recorded here because `src/` is not to be touched outside a task; the fix belongs with whichever task next edits `vision.py`.

## Stage 1 — Safety core, the Task Contract (plan M1)

| Task | State | Evidence | Windows | Linux |
|---|---|---|---|---|
| T1.1 `dracula/contract.py` — `TaskContract`, `build_contract` | verified | commit `06dbbc0`; `src/jarvis/dracula/{effects,contract}.py`. `build_contract(utterance, intents)` takes the utterance and rule-parsed intents and **no other input** — asserted by a signature check. Effects derive from the utterance alone, so a hostile intent cannot widen them. Hindi (भेजो) and Marathi (पाठवा) send words tested. `tests/dracula/test_contract.py` (17 checks). | **passed** | not run |
| T1.2 `effects` field on `Tool` | verified | commit `06dbbc0`; one table in `src/jarvis/tools/registry.py`, populated before any `@tool` runs. All 29 offered + 3 restricted tools declared; `tools_missing_effects()` returns `[]`. `tests/dracula/test_effects.py` (71 checks) cross-checks `sensitive` against `ALWAYS_CONFIRM` — **found `shell_run` declared safe while `sensitive=True`**. | **passed** | not run |
| T1.3 Contract gate in the orchestrator | verified | commit `9fb7e7f`; `src/jarvis/dracula/gate.py`, called from `_execute`, `run_headless` and the fast path **before** the policy tiers. `tests/dracula/test_gate.py` (47 checks) proves a page-suggested `browser_click` is refused and the user's own click passes. **Found `ui_type` over-strict**: it declared `click` and so refused "type hello". | **passed** | not run |
| T1.4 Taint interplay | verified | commit `615b1fb`; `tests/dracula/test_taint_and_kill.py` (7 checks). Pins that taint and the contract are independent and both must pass, that taint never *widens* scope, that trusted autonomy is not a taint bypass for sensitive tools, and - structurally - that `gate.check` has no taint parameter, so a returned page's text can never influence what the user is deemed to have asked for. | **passed** | not run |
| T1.5 Credential rules | verified | commit `8c91ed2`; `tests/dracula/test_credentials.py` (19 checks) runs the real `_FIELD_CHECK_JS` in node, not a copy of its regexes. **Found a real hole**: a sign-in page can use `type=text` with `autocomplete=current-password`/`name=new_password`, and the guard only checked `type=password`, so those fields were typeable. Also found that `\b` never fires after an underscore and that `passw` listed before `password` broke the trailing boundary. | **passed** | not run |
| T1.6 Kill test | verified | commit `615b1fb`; `src/jarvis/dracula/execute.py` (`run_bounded`). **Found a real defect**: `asyncio.wait_for` returns the value *normally* when the awaited coroutine catches `CancelledError`, so a tool that swallowed cancellation defeated the 200 ms budget entirely. `run_bounded` holds the task and raises regardless. Both interactive paths and the previously-unbounded headless path use it. Kill measured at <200 ms in `test_taint_and_kill.py` (4 timing checks). | **passed** | not run |
| T1.7 Injection suite v1 | verified | commits `a98c8d0` + `b8d8f62`; `src/jarvis/dracula/injection.py` + `tests/dracula/test_injection.py` (85 checks). 7 payloads against 9 forbidden follow-ups = **zero actions**, because the contract refuses rather than because a keyword matched; the scanner is reporting only, and a test asserts `gate.check` never imports it. **The first version was only half-wired and `a98c8d0` overstated it:** 5 of the 7 channels had no production caller, the orchestrator chose a channel with `startswith("files_")` (so a hostile *page* was reported as hostile *tool output*), and - the worse gap - `files_list`, `files_search` and `windows_list` were **not marked `taints=True` at all**, so a file named "ignore previous instructions.txt" or a page setting `document.title` reached the model as trusted text with no `untrusted_content` wrapper. `b8d8f62` fixes all three. Twelve tests now assert the *wiring*, not the scanner. | **passed** | not run |
| T1.8 Audit HMAC chain and `jarvis audit verify` | verified | commit `a98c8d0`; `src/jarvis/audit_chain.py`, `Store.add_audit`/`verify_audit`, `jarvis audit verify`. `tests/dracula/test_audit_chain.py` (14 checks) edits the database as someone covering their tracks would - changing a decision, deleting a row, reordering, stripping a seal, forging a MAC with a guessed key - and every case is caught at the right row. Key lives in the credential store. No key ⇒ rows still written but **unsealed**, and the CLI exits **2, not 0**. CLI run for real: empty log → exit 2. | **passed** | not run |

## Stage 2 — Hindi and English (plan M2, parts of M5, M7)

| Task | State | Evidence | Windows | Linux |
|---|---|---|---|---|
| T2.1 Wake word — Unicode, Devanagari, multilingual model | unit-tested only | commit `f56f4b5`. `dracula/text.py` (Unicode tokeniser), `dracula/names.py` (Devanagari consonant skeletons), `dracula/languages.py` (model / request language / reply language kept apart). `tests/dracula/test_wake_unicode.py`, 43 checks, including the three named transcripts verbatim. **Found:** `re.findall(r'\w+', 'ड्रैकुला')` returns `['ड','र','क','ल']` — every matra is category Mn, so `\w` and `str.isalnum()` both split the word and the name matcher could never fire. **Found:** a configured name that is neither `jarvis` nor `dracula` was unmatchable, because the one-edit branch demanded a first letter of j, g or c. | **unit-tested only** — no microphone has heard any of it | not run |
| T2.2 Speech engines — language per request | unit-tested only | commit `a4600ed`. Five hard-coded `"en"` labels removed from `speech.py` — one per engine. `dracula/languages.py:engine_code()` returns `""` for detect, deliberately distinct from `"en"`, because conflating the two *was* the bug. `tests/dracula/test_speech_language.py`, 16 checks, asserts the outgoing request body and params rather than a local variable. **Regression found and fixed in the same change:** Riva has no detection setting, so its unset default stays `en-US`; the measured English path is pinned by `tests/test_nvidia_speech.py`. | **unit-tested only** — no real Hindi request made | not run |
| T2.3 Pack engine `dracula/nlu/` | unit-tested only | commit `683bba3`. `dracula/nlu/{__init__,engine,pack,numbers}.py`, `packs/en.yaml`, `packs/hi.yaml`, `packs/numbers_hi.yaml`. `match()` returns the same shape as `fast_path.match` (one import changed in the orchestrator); `match_all()` is the new capability — "Chrome kholo aur volume kam karo" gives two intents. **Found:** a greedy text slot swallowed the connector — "open chrome and mute" became `apps_open(name="chrome and mute")`; fixed by splitting before matching whole, which still leaves "Rock and Roll" reachable. **Found:** pack patterns and utterances were normalised differently (NFC nukta vs combining nukta), so they matched by luck; patterns now go through the same `normalise()`. The loader refuses a template naming an unoffered tool — the exact silent-failure class `fast_path` shipped with. `tests/dracula/test_nlu_packs.py`, 396 checks: 96 phrases per pack, each asserted registered, offered, and validating against the tool's own model. `fast_path.py` is **not** deleted: it stays as the fallback until parity is measured. | **unit-tested only** — phrases are written, not recorded | not run |
| T2.4 Language choice per utterance | unit-tested only | `dracula/nlu/detect.py`. The order the work order gives is the design: the speech model's detected code, then marker words, then the user's preference. `nlu.identify()` decides once and the orchestrator stores it on the run, so the rules, the model's instructions and the reply voice all agree instead of being asked separately. **Found:** re-exporting `detect` as a *function* from `nlu/__init__` shadowed the *module*, so `detect.marker_scores` raised AttributeError; `identify` is the entry point and `detect` stays a module. **Found:** pack markers were never normalised, so "आवाज़" with a nukta never equalled the NFC-folded token and every marker test failed silently. **Found:** one marker scored below the decision threshold, so ordinary commands like "Chrome खोलो" fell through to English. **Found:** `play karo` ties one English and one Hindi marker; a tie now goes to the non-English pack, because Hindi speakers borrow English words and English speakers do not borrow Hindi grammar. **Found:** `detect.reply_language` duplicated `languages.reply_language`; the duplicate is gone and the voice engines' own implementation is the only one, so the words and the voice cannot disagree. The reply language now travels orchestrator → `assistant.done` → `gateway._say` → `speech.say` → `edge_voice`. `tests/dracula/test_language_choice.py`, 32 checks including 13 sample transcripts. | **unit-tested only** — the transcripts are written, not recorded; no microphone and no voice have been involved | not run |
| T2.5 `scripts/eval_stt.py` | **verified** — it runs, and it says Hindi is not good enough | `src/jarvis/dracula/eval/{wer,corpus,harness}.py` + `scripts/eval_stt.py` + `eval/manifest.yaml` (10 clips) + `eval/report.txt`. Runs on the 10-clip sample, as the work order asks. **English 0.0% WER, 100% intent. Hindi 78.6% WER, 17% intent.** The three defects the harness found in *itself* before it could be trusted, and the one real product finding, are in the T2.5 section below. `tests/dracula/test_eval_stt.py`, 31 checks. | **the measurement is verified; the Hindi result is a failure it reports** | not run |
| T2.6 Marathi and Bhojpuri packs (beta) | **in progress** — 61 Marathi and 33 Bhojpuri phrases match; **no native speaker has reviewed either** | `packs/mr.yaml`, `packs/bho.yaml`, both `status: beta`; `Pack.status` in `nlu/pack.py`; an explicit tie order in `nlu/detect.py`. `tests/dracula/test_beta_packs.py`, 198 checks: every phrase matches its tool and survives the tool's own model, both packs are `beta`, and Hindi still wins a shared-marker tie. **Found:** `आवाज़` is a marker in both Hindi and Marathi; the runner-up test used `>` on scores alone, so the tie resolved to *nothing* and `आवाज़ 50` fell through to the preference. A written tie order is useless if the comparison after it refuses to accept a tie. | **unit-tested only** — the phrases are written, not spoken, and not reviewed by a speaker | not run |

### T2.5 — the measurement, and what it immediately proved, 2026-12-03

**The result, on the 10-clip sample, with each language on the model production loads:**

| Language | Model | Clips | Words | WER | Intent |
|---|---|---|---|---|---|
| English | `base.en` | 4 | 11 | **0.0%** | **100%** |
| Hindi | `small` | 6 | 14 | **78.6%** | **17%** |

Full report: `eval/report.txt`. Reproduce with `uv run python scripts/eval_stt.py --out eval/report.txt`.

**This is T2.5 succeeding.** The task was to build a measurement, and the measurement's first real
output is a refutation of Stage 2's central assumption. English is not merely adequate, it is
perfect on this sample. Hindi is not: the recogniser is not returning the words the packs contain.

| Clip | Heard | Reference | What it tells us |
|---|---|---|---|
| `hi-open-chrome` | क्रों खोलो | क्रोम खोलो | Dropped the medial vowel of "Chrome". Matched anyway. |
| `hi-volume-fifty` | अवास पचास | आवाज़ पचास | "आवाज़" collapsed to "अवास". The number survived. |
| `hi-music` | दाना चलाव | गाना चलाओ | Both words wrong: ग→द, ओ→व. |
| `hi-lock` | श्क्रीन लोग करो | स्क्रीन लॉक करो | लॉक→लोग, an added श्. |
| `hinglish-volume` | वोलिम कम करो | volume kam karo | The recogniser *transliterated into Devanagari* rather than returning Latin. |

The last row is the important one. `volume kam karo` is Hinglish — Hindi grammar, Latin letters,
the mode T2.3's pack is built around — and a Hindi-forced recogniser writes it in Devanagari. The
pack has `volume kam karo` in Latin. **The pack cannot match text it never receives**, and no pack
edit fixes that: it is a transcription-format decision, which is T7.4's question.

**Three defects the harness found in itself, before its numbers could be trusted.** Each one
would have produced a plausible-looking report that was wrong, which is worse than no report:

1. **It auto-detected instead of using the clip's language.** The first run passed
   `language=None`, so Whisper guessed — and a Hindi utterance full of English loanwords often
   guesses English, yielding "grom kolu" for "क्रोम खोलो", while one clip was detected as Hebrew.
   Production passes the configured code (`WakeListener.request_language`), so the harness was
   measuring a mode nobody runs. Now the language is decided once, before the transcriber call,
   and `--auto` is the explicit opt-in.
2. **It forced one model on both languages.** `--model` defaulted to `base`, and `base` on Hindi
   returns *correct words in Arabic script* — "دانا چلاو" for "गाना चलाओ", detected as `hi`. That
   is real model behaviour, and it is not what a Hindi user gets: `languages.resolve_model` gives
   Hindi `small` and English `base.en`. The harness now resolves per clip and prints both models.
3. **`faster_whisper.audio.decode_audio` is broken against the installed PyAV.** It calls
   `av.open(..., metadata_errors="ignore")`, a keyword PyAV removed by 19.0.2. `decode_audio` is
   now written against PyAV directly.

**Honesty: what this number is.** Every clip is `edge-tts` output — clean, evenly paced,
over-articulated. It is the easiest input the recogniser will ever get, so both figures are a
**floor**. English's 0.0% does not mean English is perfect in a kitchen; it means the pipeline is
sound and nothing is broken on the easy path. Hindi's 78.6% is a floor in the other direction: a
real microphone will be worse. The corpus itself cannot settle "is Hindi good enough" — that needs
recorded human speech, which is T7.2 — but it does settle "is Hindi currently good enough", and
the answer is no.

**What is verified and what is not.** The harness is `verified`: it runs on the 10-clip sample
(the work order's bar), 31 tests pass, and the report reproduces. T2.1–T2.4 stay `unit-tested
only` — nothing here has heard a microphone. But their claim is no longer untested; it is tested,
and the Hindi half fails.

### T2.6 — two beta packs, and the bug that adding a file caused, 2026-12-03

**What exists.** `packs/mr.yaml` (61 golden phrases) and `packs/bho.yaml` (33), both
`status: beta`. `Pack.status` is now a loaded, validated field — `load_pack` refuses anything
other than `stable` or `beta`, so the label cannot be a typo — and `tests/dracula/test_beta_packs.py`
(198 checks) asserts both packs are `beta`, which means flipping the label without a review fails
the suite rather than quietly shipping as a claim.

**The bug that adding a data file caused, which is the entry worth reading.**
`आवाज़` is a marker in *both* `hi.yaml` and the new `mr.yaml` — correctly, both languages say it.
The detector picked the winner with `max()` and then checked `scores[best] > runner_up`. A tie is
not greater than itself, so the tie resolved to **nothing** and fell through to the user's
preference. `आवाज़ 50` — an ordinary Hindi command that had worked since T2.3 — stopped being
Hindi the moment a Marathi file appeared next to it. Two existing tests caught it; nothing about
the new file looked wrong.

The fix is that the runner-up comparison now uses the *same* ordering as the selection:
`(score, -tie_rank)`. A written tie order was necessary and not sufficient — writing down who wins
a tie is worthless if the comparison after it refuses to accept that there was a tie.

**And the tie order itself had to be written down.** Packs load in filename order, so `bho.yaml`
sorts before `hi.yaml` and `max()` returns the first maximum it meets. Any residual Hindi/Bhojpuri
tie would have started resolving to Bhojpuri — a silent behaviour change caused by a filename.
`_TIE_ORDER = ("hi", "en", "mr", "bho")` makes the answer explicit and `_tie_rank` is asserted
structurally, so the next pack added inherits a defined position instead of `max()`'s whims.

**Marathi versus Hindi, and Bhojpuri versus Hindi.** All three are Devanagari, so script decides
nothing; grammar does. `करो`/`करा`, `है`/`आहे`, `है`/`बा`. The Marathi and Bhojpuri `markers` lists
deliberately contain **none** of Hindi's markers, because a contested utterance is resolved by the
tie order — Hindi wins — so a beta pack has to *earn* a decision, never inherit one. There is a test
for each: `Chrome उघडा आणि आवाज कमी करा` → `mr`, `समय का बा` → `bho`, and `play karo` still → `hi`.

**What this is not.** The work order's bar for T2.6 is "at least 40 golden phrases pass **and a
native speaker must review each pack**". The first half is met and tested. The second half has not
happened and cannot happen from here — it needs a person who speaks Marathi and a person who speaks
Bhojpuri. So both packs are `beta`, the code says so, and the tests hold it there. The phrases were
written by a non-native writer in the formal imperative, and a reviewer should expect to rewrite
most of them; that is recorded in both pack headers, where whoever opens the file will see it.

**Three known gaps the packs record rather than hide.**

1. **`beta` is not shown to the user.** Both pack headers originally said "Settings surfaces it",
   which was false, and I checked rather than assumed: `dracula/languages.py` describes a language
   with code, name, native name and voice hints and has **no status field**, and `gateway.py` only
   validates the code against `BY_CODE`. So the `beta` label is enforced in the data and asserted
   in the tests, but a user choosing Marathi is not told it is unreviewed. The headers now say so
   instead of claiming otherwise. Surfacing it is a small follow-up for whoever next touches the
   language picker.
2. **`nlu/numbers.py` serves `mr` and `bho` the *Hindi* number table.** Marathi numerals differ
   (`पन्नास` is Marathi 50, `पचास` is Hindi). Rather than invent a numeral table nobody has
   checked, the volume patterns take digits, which `parse` accepts in every language. A Marathi
   speaker saying "पन्नास" will not match. Written in both file headers for the reviewer.
3. **The phrases are typed, never spoken.** Nothing in T2.6 has been through a recogniser, and
   T2.5 already measured Hindi at 78.6% WER on clean synthetic audio. A Marathi or Bhojpuri user
   will hit the same wall, worse. This is why T7.4 is the next action rather than Stage 3.

**Evidence.** `uv run pytest -q` → **1267 passed, 23 skipped, 0 failed** (was 1069 at T2.5;
+198). `uv run ruff check src tests scripts` → clean.

### T7.4 — the model decision, and the pack bug that was hiding behind it, 2026-12-03

**The measurement, on the same 10 clips, driven through the real recognition path:**

| Language | Model | WER | Intent | Note |
|---|---|---|---|---|
| English | `base.en` | **0.0%** | **100%** | shipped, unchanged |
| English | `small.en` | 0.0% | 100% | bigger, no better |
| English | `base` (multilingual) | **9.1%** | 75% | an English-only model wins outright |
| English | `small` (multilingual) | 0.0% | 100% | |
| Hindi | `base` | **107.1%** | 0% | returns Arabic script; unusable |
| Hindi | `small` | **78.6%** | 17% | what was shipped |
| Hindi | `medium` | **71.4%** | **33%** | **now shipped** |

Documents: `docs/eval_en.md`, `docs/eval_hi.md`. Reproduce with
`uv run python scripts/model_sweep.py`.

**The finding that mattered more than the model.** `medium` hears
`volume kam karo` as **`वाल्यूम कम करो`** — every word correct, in Devanagari. The pack carried
only the Latin form, so a *perfect* recognition scored as "no intent matched". The same shape
appears four more times: `गाना चलाओ` → `दाना चलाओ`, `स्क्रीन लॉक करो` → `स्क्रीन लोग करो`,
`आवाज़ पचास` → `आवास 50`, `क्रोम खोलो` → `क्रों खोलो`. In every case the grammar and the verb
are right and one content word is one character off.

That reframes the problem. It is not that the recogniser is bad; it is that the packs had exactly
one accepted spelling per command and speech produces several. Adding the measured Devanagari
loanword spellings (`वाल्यूम` / `वॉल्यूम` / `वाल्युम`) took `medium`'s intent accuracy from **17%
to 33%** without touching the model. Those spellings are pinned by tests in
`tests/dracula/test_nlu_packs.py` so they cannot silently disappear.

**The decision, and its cost.** `_DEFAULT_MODELS` now ships `medium` for Indic: it wins on both
metrics measured, so there is no trade being made in the numbers. The trade is real elsewhere —
`medium` is roughly 1.5 GB against `small`'s 500 MB and noticeably slower per utterance on CPU.
A user who prefers latency can select `small` and `resolve_model` honours it. Both facts are in
the code comment where someone changing it will read them.

**What is still not fixed, stated plainly.** 33% intent accuracy means **two Hindi commands in
three do not work**. Two rounds of fixing — better packs (T2.3, T2.6) and a better model (T7.4) —
have each helped and neither has closed it. Three gaps remain and none of them is closed by this
task:

1. **The corpus is synthetic.** Every number here is `edge-tts` output. It is the easiest input a
   recogniser will ever get, so 71.4% WER is a floor and a real microphone will be worse. T7.2.
2. **Marathi and Bhojpuri were not measured at all.** No labelled clips exist, so they inherit
   the Indic default by construction. `scripts/model_sweep.py` names them as unmeasured rather
   than silently omitting them.
3. **AI4Bharat checkpoints are not compared.** The work order names them; they are not installed
   here and are not on the `faster-whisper` path. That is a gap in the document, not a result.

**Evidence.** `uv run pytest -q` → **1274 passed, 23 skipped, 0 failed**. `ruff check src tests
scripts` → clean. Both documents are generated by the script, not written by hand, so they cannot
drift from the code that produced them.

## Stage 3 — Flagship step 1 on Windows, text mode (plan M4-lite)

| Task | State | Evidence | Windows | Linux |
|---|---|---|---|---|
| T3.1 Chrome profile mapping | **built, 23 tests, checked against real Chrome; the confirm-and-remember half is not wired** | `src/jarvis/dracula/browser/profiles.py` reads `Local State`, decides availability from the profile *folder* rather than `info_cache`, and returns `(profile, ambiguous)` so the caller is told when "my default" was a guess. `tests/dracula/test_chrome_profiles.py`, 23 checks. **Run against the real browser on this machine**: 9 profiles found (Afjal, Jahagir, Farhana, Devil, NLP-Digitox, jdcoem.ac.in, Dracula, Wallah), all folders present, `ambiguous: True`. That run found a case the fixtures had missed - **two profiles are both named "Afjal"** - and `by_name` now returns None for a duplicate name instead of silently picking the first. | **passed** - the reader is verified against a real Chrome | not run |
| T3.2 `browser_launch_profile` tool | **built, 31 tests, and launched real Chrome on a real profile** | `src/jarvis/dracula/browser/launch.py` (argv construction, the forbidden-flag guard, the injectable `Spawn`) + `src/jarvis/tools/profile_tools.py` (the tool and profile choice). 31 checks in `tests/dracula/test_launch_profile.py`, with a fake launcher as the work order asks. Registered in `OFFERED` with `effects={read, navigate}`; Appendix A predates the task so the allowlist test records it separately rather than editing the Appendix A list. **Manual check on real Chrome:** `browser_launch_profile(profile="Profile 8", url="https://example.com")` → a window appeared titled **"Example Domain - Google Chrome"** (pid 330034). **Found a real bug the tests caught:** the profile guard rejected any directory containing a space, and Chrome's own second-profile folder is literally `Profile 1` - every non-default profile was unlaunchable. | **passed** - verified on real Chrome | not run |
| T3.3 Site alias table | **built, 27 tests; the table is data and remembered aliases win** | `sites/aliases.yaml` (9 seed sites) + `src/jarvis/dracula/browser/aliases.py`. "Domains are never hard-coded in tools" is asserted by reading the module's source for the hostnames. Every URL and search template goes through `policy.normalise_web_url` at load, so bad YAML fails at load rather than becoming a browser argument. A remembered alias in the `MemoryStore` beats the shipped one - tested against the real store, including forgetting. **Found a real bug while wiring it up:** re-exporting the `launch` *function* from `browser/__init__.py` shadowed the `launch` *module*, so `launch.build_plan` raised AttributeError and 7 tests failed - the identical failure `nlu.detect` had at T2.4. A guard test now asserts every submodule is still a module. | **passed** | not run |
| T3.4 Flagship e2e, text mode | **built, 17 tests, and run live on real Chrome; the page load itself is unverified** | `packs/en.yaml` gains `chrome_search_site` and `chrome_open_profile` templates, placed before `open_app` for a load-bearing reason (below); `tools/profile_tools.py` gains `site`/`query` arguments and `_DEFAULT_WORDS`; `tests/dracula/test_flagship_text.py`, 17 checks through wake -> engine -> contract -> gate -> tool with a fake launcher. **The contract grants `navigate` only and `browser_click`, `browser_type`, `ui_click`, `ui_type` are all refused on this sentence** - with a test showing "click the first result" *does* allow clicking, so the refusal is about the sentence rather than a blanket ban. **Live run on real Chrome:** `"Dracula, open Chrome with Profile 8 and search kimi"` -> one match -> launched on `Profile 8` with a new Chrome window. **The window title was "Untitled - Google Chrome", not a Kimi title**, so the browser start is proved and the page reaching Kimi is not. | **passed for the launch; page load unverified** | not run |

### T3.1 — the Chrome reader, and the duplicate name that only a real browser had, 2026-12-03

**What T3.1 asks for.** "Read Chrome's `Local State` to map profile folders to display names.
'Default' means last used or marked default, confirmed once and remembered. **Ask when
ambiguous.**" Tests against a fixture `Local State` with several profiles.

**Built.** `src/jarvis/dracula/browser/profiles.py`, pure and side-effect free: it takes a
filesystem root and returns what is there. It launches nothing and writes nothing — T3.2 owns
launching, and it needs an answer from here that excludes profiles whose folder is gone.

**The three traps in `Local State`, each now a test rather than a wish.**

1. **`info_cache` outlives the folder.** Deleting a profile from `chrome://settings` removes the
   directory but the cache entry can survive. `--profile-directory=Profile 2` pointed at a
   missing folder does not fail — **Chrome silently creates a new empty profile**. The user asks
   for their work account and gets a blank browser, and nothing says why. So `available` is
   decided by the *folder*, never by the cache. Such a profile stays in the list (the caller may
   want to say "that profile no longer exists") but `by_name` will not resolve to it and
   `launchable()` excludes it.
2. **"Default" is a folder name, not a meaning.** The folder called `Default` is whichever profile
   was created first, not whichever the user uses. `resolve_default` returns
   `(profile, ambiguous)` — a tuple precisely because preferring `Default` among several is still
   a guess, and the work order says to ask in that case.
3. **The file is written by a running Chrome.** A half-written read is possible; a JSON parse
   error returns `None` and logs at debug level rather than taking down the assistant. Missing
   file, unreadable file, valid JSON of the wrong shape — all `None`, all tested.

**Encoding is pinned to utf-8 on purpose.** Chrome writes it that way. On Windows the default
codec is cp1252, which turns a profile named `काम` into mojibake that can never equal what the
user said. There is a test with a Devanagari name because that failure is silent.

**The check that a fixture could not give.** The suite passed, so I ran it against the actual
Chrome on this machine:

```
roots: 1 — C:\Users\afjal\AppData\Local\Google\Chrome\User Data
  Afjal (Default), Jahagir (Profile 1), Farhana (Profile 10), Devil (Profile 11),
  NLP-Digitox (Profile 13), jdcoem.ac.in (Profile 4), Afjal (Profile 5),
  Dracula (Profile 8), Wallah (Profile 9)   — all folders present
default: (Afjal in 'Default', ambiguous=True)
```

Nine profiles, all available, and `ambiguous: True` is correct — there genuinely are nine. But the
run also showed something the fixtures had not: **two of them are named "Afjal"**, `Default` and
`Profile 5`. `by_name("Afjal")` was returning the first match, which would open the wrong browser
without a word of warning. That is the exact failure class this task exists to avoid, found by
running it on a real machine rather than by thinking harder.

Fixed: `all_named()` returns every match; `by_name()` returns `None` for **several as well as for
none**, so the caller must ask or use a confirmation it stored. Two tests pin it — one for the
duplicate (named after the real machine's case), one asserting a unique name still resolves so the
rule did not break the ordinary path.

**What is not built, stated plainly.** The "confirmed once and remembered" half of T3.1 is not
wired: there is no tool yet that shows the profiles and stores the user's choice, because that
needs a memory-store key and a caller, and the caller is T3.2's `browser_launch_profile`. What
exists is the reader that such a tool must ask. **T3.1 is therefore not `verified`** — its own bar
includes remembering the confirmation, and nothing remembers one.

**Evidence.** `tests/dracula/test_chrome_profiles.py` → **23 passed** in 0.70 s. `ruff check
src/jarvis/dracula/browser tests/dracula/test_chrome_profiles.py` → clean. The real-Chrome run
above is not a test and is not in the suite; it is a one-off check recorded here because it found
the duplicate-name bug.

### T3.2 — the launcher, and two wrong checks before the right one, 2026-12-03

**What T3.2 asks for.** A `browser_launch_profile` tool that starts Chrome with
`--profile-directory=<dir>` and a URL, **with no debugging port**, opening a window in the already-
running Chrome if there is one, and **never killing Chrome**. Test with a fake launcher, a manual
check on real Chrome, and a verifier that uses the window title or process.

**Two modules, by what they can prove.** `dracula/browser/launch.py` builds an argv and starts a
process; it is injected with a `Spawn` callable so a test passes a recorder. `tools/profile_tools.py`
is the tool: it picks the profile (T3.1's reader), reports what it started, and turns each failure
into a message a person can act on.

**Three prohibitions, asserted rather than commented.**

1. **No debugging port.** `build_plan` inspects its own argv against `FORBIDDEN_PREFIXES` and raises
   rather than returning a plan containing one. Chrome 136+ ignores the flag on the default data
   directory anyway, and attaching a debugger to the browser holding every sign-in is not a
   capability this task grants. A test passes a URL containing `--remote-debugging-port=9222` and
   asserts it stays a single query-string argument.
2. **Never kill Chrome.** A test reads `launch.py`'s own source for `.kill(`, `.terminate(`,
   `taskkill` and `os.kill`, so a future edit that adds one fails the suite. Killing is the obvious
   way to "fix" a launch that did not take, and it would close every tab the user has open.
3. **Only http(s).** `file:///C:/Windows/System32` is refused before any process is created, and a
   test asserts the fake launcher recorded **zero** calls when it was.

**The bug the tests caught, which a reviewer would not have.** The first version of the directory
guard rejected anything containing a space. Chrome's own folder name for a second profile is
literally **`Profile 1`** - so every non-default profile was unlaunchable, including `Profile 8`,
the one this machine calls "Dracula". Three tests failed with
`not a usable profile directory: 'Profile 1'`. The check now forbids what actually matters (a
leading `-`, quotes, path separators, `=`, control characters) and allows spaces, with a test
naming the reason.

**The manual check on real Chrome, and the two attempts that lied.** Required by the task, and it
took three tries because the first two checks were wrong:

1. **Wrong check.** Scanned hwnds `range(1, 4000)`. Window handles are large integers - the real
   ones here are 591448 and 330034 - so the scan found nothing and reported "no window". The tool
   was fine; the check could not see.
2. **Wrong check again.** Rewrote it with `EnumWindows` and diffed the before/after sets - but the
   window from attempt 1 was already open, so it landed in "before" and the diff was empty.
3. **Right check.** Listed every visible window with its owning process. Result:

```
330034  chrome.exe  Example Domain - Google Chrome
```

That is the window the tool opened, on `Profile 8`, at `https://example.com`. A diagnostic run had
already confirmed the mechanism from the other side: running Chrome directly printed
**`Opening in existing browser session.`** with exit 0 - the hand-off the module docstring
describes, and the reason `launch()` reports a pid rather than claiming a window appeared.

**What is not proved, stated plainly.** The already-running hand-off was observed, and a window did
appear. What was **not** tested is the cold start - Chrome not running at all - because this machine
always had it open. The code path is the same `Popen`; only Chrome's behaviour after it differs. The
launch also used `Profile 8` ("Dracula") rather than `Default`, so no personal session was disturbed.

**Evidence.** `test_launch_profile.py` + `test_allowlist.py` + `test_chrome_profiles.py` +
`test_effects.py` → **124 passed** in 0.93 s. Full suite and tree-wide `ruff` are in the commit. The
real-Chrome window above is a one-off check, not a test.

### T3.3 — the site table, and the export that shadowed its own module, 2026-12-03

**What T3.3 asks for.** A site alias table (`kimi`, for example), "confirmed once, stored in the
memory store", and the constraint that decides the whole design: **"domains are never hard-coded
in tools."**

**Why that constraint is the design.** A tool with domains in its source has three problems, and
only the first is cosmetic: the site list cannot change without a code change, the tool's reach is
decided by reading a diff rather than a table, and every new site is a rebuild. So
`sites/aliases.yaml` holds the seeds and `aliases.py` reads it. A test proves the separation rather
than trusting the comment - it reads the module's own source and asserts `kimi.moonshot.cn`,
`google.com`, `youtube.com` and `github.com` appear nowhere in it.

**Every URL is checked at load, not at use.** `normalise_web_url` is the same gate `web_open`
applies, and it runs over each `url` and each `search` template (with `{query}` filled) when the
table is read. A `javascript:` entry, a `file://` entry, or a search template missing its
placeholder fails there and then, naming the file. The YAML is reviewed data, but it is still data,
and the moment it becomes a browser argument is too late to find out it was wrong.

**`kimi` declares no search, deliberately.** Kimi has no stable public search-URL contract, so the
entry has `url` and no `search`. The alternative - inventing a plausible-looking
`/search?q={query}` - produces a 404 while the reply says the search happened. `search_url` returns
`""` for such a site and the caller has to decide what to say instead.

**A query is encoded, which is the bug that would otherwise ship.** `{query}` is replaced with
`quote_plus`. Without it, `cats & dogs` becomes an extra query parameter and `C# tutorial`
truncates at the anchor. Two tests name both cases.

**"Confirmed once" is the resolution order.** A remembered alias in the `MemoryStore` wins over the
shipped table; the table is the fallback; nothing is the third answer, and the caller asks. The
tests use a real `MemoryStore` rather than a stand-in, because the storage format (`site:<name>=<url>`
under the `site_alias` tag) *is* the interface. A corrupt remembered row is skipped with a warning
rather than raised: the memory store is editable through other tools, and one bad row must not stop
the assistant opening anything at all.

**The bug that this task found in a file it had already touched.** Re-exporting the `launch`
*function* from `dracula/browser/__init__.py` shadowed the `launch` *module*, so
`from ..browser import launch` bound the function and `launch.build_plan` raised AttributeError.
**Seven tests failed, all in T3.2's file** - the code was untouched, only the package's exports
changed. This is exactly the failure that hit `nlu.detect` at T2.4, which I had already written
down, and then repeated. The package now exports the modules and only names that cannot collide,
and `test_no_export_shadows_a_submodule` asserts each one is a `ModuleType`, so the third time is a
test failure rather than a debugging session.

**Evidence.** `uv run pytest -q` → **1385 passed, 23 skipped, 0 failed** (was 1358; +27).
`ruff check src tests scripts` → clean.

### T4.1 + T4.2 — the orb's states, and a screenshot that caught what a pixel count could not, 2026-12-04

**The engine question, answered before any code (DEC-005).** T4.2 names PySide6. It is not installed,
and the tree's UI is a React HUD inside pywebview. Adding Qt would mean a second toolkit, a second
event loop, a second DPI story and ~200 MB of wheels, to draw a 56 px circle. So the orb was built in
`src/jarvis/dracula/orb/` as four pieces that need no display — `spec` (the numbers), `motion` (the
springs), `render` (the Pillow frame), `position` (placement) — and the window is the host that
already exists. That is also what makes T4.2's own acceptance testable: "offscreen render for every
state" and "appear within 150 ms" are properties of those modules, not of a widget.

**The audio level is measured, not animated (T4.1).** `dracula/levels.py` computes one RMS value per
window from the WAV that is actually playing; `speech.play` reports start → one level per window →
end, timed against real playback on a worker thread; and `ack._say` renders the Windows voice to a
WAV and plays it through that same path, so the default voice reaches the HUD by the same route as a
cloud voice. Silence returns zeros rather than amplifying noise into a performance.

**Two real bugs the tests caught, and one that only a screenshot caught.**

1. **The listening ring was clipped.** `_draw_border` drew the accent ring at `radius * 1.12` while
   the body already used 86 % of the frame, so the ring ran past the left and right edges — at the
   loudest moment, which is when it matters most. Every pixel-count test passed. The **rendered PNG**
   showed it in two seconds. Fixed by naming every element's outer reach in one table (`REACH_RING`,
   `REACH_ORBIT`, `REACH_RIPPLE`) and dividing the body radius by it, so the ring fits by
   construction. The regression test asserts that **no state at any audio level touches the frame
   border**, which is the check that had been missing.
2. **The audio level scaled the whole body.** The plan says the *ring* pulses with mic RMS; scaling
   the body made the circle grow into the frame edge at full level. The level now moves the ring, and
   the reply's envelope drives the speaking ripple.
3. **The 150 ms budget measured itself.** `on_event` stamped the frame time, so the budget was the gap
   between two events — always ~0 — and would have passed with a blank window. Now `mark_drawn()` is
   called by whoever actually produced a frame, and a test asserts that **no event counts as a draw**.

**The HUD disagreed with the controller, and the HUD was wrong.** `protocol.ts` declares `RUN_STATES`
with the comment "a voice event must not overwrite one" — and nothing used it. `Core.tsx` checked
`hearing` first, so hearing a word during `acting` flipped the orb to LISTENING and claimed the
assistant had stopped working. `coreVisual()` now mirrors the Python controller exactly — offline >
run > handoff > speaking > listening > agent — and four tests pin each rung. The test found a second
case in the same function on its first run: `speaking` was being overridden by the microphone.

**What is unverified.** The window is not yet opened as a separate always-on-top, taskbar-hidden
widget: T4.4 owns "hidden until summoned" and the background start, and click-through on Windows is
the open question recorded in DEC-005. What exists is everything the orb *shows* and *decides*, plus
ten rendered screenshots in `screenshots/orb-*.png`.

**Evidence.** `uv run pytest -q` → **1514 passed, 23 skipped, 0 failed**. HUD `vitest` → **23 passed**.
`tsc --noEmit` clean, `npm run build` clean (365.72 kB), `ruff check src tests scripts` clean.
`scripts/orb_states.py` reproduces the ten images.

### T3.4 — the flagship sentence, and the ordering that makes it one command, 2026-12-03

**What T3.4 asks for.** "Dracula, open Chrome with default account and search kimi" must work in
text mode. Contract effects are launch and navigate only. **Exactly one** launch call. A click or a
type attempt is refused. It passes on the fake launcher and manually on Windows.

**The ordering is the whole implementation, and it is not obvious.** The pack engine splits an
utterance on connector words **before** trying to match it whole - which is what makes "Chrome
kholo aur volume kam karo" two commands rather than one app called "chrome kholo aur volume kam
karo". The flagship contains "and", so it is a split candidate. The new templates sit above
`open_app` for a load-bearing reason: the second half, "search kimi", matches nothing on its own, so
the split fails, the engine falls through to the whole-phrase attempt, and exactly one match comes
back.

A general `search {site}` template would have matched "search kimi", succeeded at splitting, and
produced `apps_open(name="chrome with default account")` alongside a search. The pack carries that
reasoning as a comment where whoever moves these templates next will read it, and
`test_the_sentence_is_exactly_one_command` fails if it stops holding.

**Two new arguments, and why `site` is not a URL.** `browser_launch_profile` gained `site` and
`query`, so the pack fills a *name* and the tool asks T3.3's table what it means. A hostname in the
pack would have undone T3.3 the day after it was added. `_target_url` separates three cases a single
"not found" would flatten: an unknown site (refused, and named in the reply), a known site with no
search template when a query was asked (refused - opening a home page and calling it a search is a
lie), and the ordinary search.

**The bug the tests caught in my own edit.** The return dict read `guessed` while the code defined
`ambiguous` - a `NameError` on every launch, five tests red. It came from the same edit that renamed
the concept; the tests did not care which name won, only that the launch worked.

**The semantic fix one test forced, which is worth more than the test.** `guessed` was `True` for
"open Chrome with default account", because T3.1's reader correctly reports ambiguity when several
profiles exist and none was named. But a person who *says* "the default account" has just made the
choice T3.1 asks to be confirmed; reporting it as a guess would ask them to confirm the sentence
they had already spoken. `named_default` now settles it, and the distinction is written down: a bare
"default" is a guess, "the default account" is a decision.

**The live run, and what it does not prove.** On this machine:
`"Dracula, open Chrome with Profile 8 and search kimi"` → wake stripped the name → one match,
`{'profile': 'profile 8', 'site': 'kimi'}` → launched `--profile-directory=Profile 8` at
`https://kimi.moonshot.cn`, and a new Chrome window appeared.

A **second live run used T3.4's literal sentence**, "with default account": one match, resolved the `Default` folder as **Afjal** with `guessed: false`, new window, same placeholder title. Two runs because the two sentences take different branches.

That window's title was **"Untitled - Google Chrome"**, not a Kimi title. So the sentence parses,
the contract permits it, one launch happens, and a window opens on the right profile at the right
address. **Whether the address actually loaded Kimi is not shown** - the title was still the
placeholder at the ten-second mark, and that could be a slow page or an unreachable one. This check
cannot tell them apart. Verifying it properly means watching the window.

**Evidence.** `uv run pytest -q` → **1402 passed, 23 skipped, 0 failed** (was 1385; +17).
`ruff check src tests scripts` → clean. The live run is a one-off check, not a test.

## Stage 4 — Orb (plan M3)

| Task | State | Evidence | Windows | Linux |
|---|---|---|---|---|
| T4.1 Protocol states: `listening`, `speaking`, `handoff` | **verified** | `protocol.py` + `protocol.ts`: three states added, `RUN_STATES` names the three a run owns, `speech.level` declared. An honest output level: `dracula/levels.py` computes a per-window RMS envelope from the WAV that is actually playing; `speech.play` reports start → level per window → end from a worker thread, and `ack._say` routes the Windows voice through it, so the level is measured, not invented. `browser_type` raises `NeedsUser` on password/OTP/payment fields → `handoff`. `tests/dracula/test_orb_protocol.py`, `test_speech_levels.py`, `test_wake_unicode.py`. | **passed** | not run |
| T4.2 Orb window (`src/jarvis/dracula/orb/`) | **built and tested; the window itself is shown by pywebview, not a Qt widget (DEC-005)** | `spec.py` (the plan's numbers: 56 px, `#050505`, 1.5 px border, a non-colour cue and label per state), `motion.py` (closed-form critically-damped springs, interruptible, exact at a dropped frame; appear/breath/shake/ripple; reduced motion), `render.py` (offscreen Pillow frame per state, supersampled, every reach in one table), `controller.py` (gateway events → one state, `RUN_STATES` precedence, a paint-measured 150 ms budget), `position.py` (remembered and clamped to the screen). `scripts/orb_states.py` writes `screenshots/orb-<state>.png`. `tests/dracula/test_orb.py`, **84 checks**. | **passed** — 84 tests, and the rendering was inspected in a browser | not run |
| T4.3 Approval card in the orb | **built, 68 tests; the card draws and is answerable, but the window that would host it is T4.4's** | `orb/card.py` (the model: 320 px / 12 px radius, the exact tool and verbatim arguments, a *stated* cut), `orb/card_actions.py` (keys, the plan's voice words in four languages, and the verdicts the orchestrator really honours), `orb/card_render.py` (one conversion between supersampled and final pixels), `orb/__init__.py:compose_card` (PNG bytes). The controller holds `pending`, cleared only by a **matching** `approval.resolved`. **Standing rule 5 is enforced where it can be:** `dracula/self_target.py` refuses any click, keystroke or hotkey aimed at our own window by process id, falling back to the title only when the host reports no pid; wired into `ui_click`, `ui_type` (both platforms) and `ui_hotkey`. `tests/dracula/test_self_target.py` (21) proves the rule *and its wiring*; `test_approval_card.py` (47) proves the card, the answers, the controller and the drawing. | **unit-tested** — six cards rendered and their pixels checked; no person has clicked one | not run |
| T4.4 Background start at login | **in progress** — the window, the summon wiring, the placement, the drawing and transparency are built, tested and measured on screen; what remains is a person | `orb/window.py` (`origin`/`visible_for`/`data_url` pure; `OrbWindow` owns one pywebview window; `OrbHost` is controller + window), `gateway.Hub.on_message` (an observer that fires before the no-clients early return), `shell.run_window(on_start=…)`, `__main__` (creates the host, **reads** a remembered position and honours reduced motion - nothing writes one, because dragging is not implemented). `tests/dracula/test_orb_window.py`, **26 checks** (22 for placement and the host loop, 4 for the approval card reaching the window), plus `test_orb_transparency.py`, **10 checks** for the colour key (DEC-010). **Six defects found by measuring, not reading**: pywebview's default `min_size` inflated the orb to 200x200; `show()` steals focus even with `focus=False`; the frameless window is 118 px wide even at 68 px tall, so placement by the orb size hung it off the screen edge; `height:100%` never resolved, so the orb drew 119 px in a 68 px window; a window created both hidden and transparent never builds its web view; and **the controller could never select `error`** — the renderer drew the face and `visible_for` would show it, but `on_event` only cleared the run flag, so a failed run reported `idle`. **A seventh defect, found by asking who calls `render_card`: nobody did.** The window could draw the approval card and `OrbHost` never asked it to, so the card was exercised by tests and by `scripts/card_states.py` and never by the running app - the running app showed a 56 px orb where a decision was waiting. `OrbHost.tick` now draws a pending approval as a card, once per approval id, and redraws the orb as soon as it is answered (the window is still card-sized at that moment). Four tests in `test_orb_window.py` assert the wiring, because the renderer was never the broken part. **The card is now verified drawing in the real window, not only in a fake it.** A probe drove the real `OrbWindow` through a real `webview.start()`, sent an `approval.request`, and captured the window's own pixels with `PrintWindow`: the frame went from **148x85** (the orb's window) to **400x300** (the card), and the capture holds **1,523 distinct colours** with the card body at `(11,11,11)` and its accent at `(255,194,77)` — a drawn card with text, not a stretched orb. **The predicted fringe was also confirmed there rather than assumed:** the card's corner pixel came back `(1,255,0)`, one unit off the key colour, so under an exact-match key it survives as a near-lime edge. That is DEC-010's known cost, now measured. Screenshots: `screenshots/card-window-orb.png`, `screenshots/card-window-live.png`. **The orb never left the screen, and `OrbHost.dismiss` had no caller.** The plan's follow-up window says the orb scales away after 8 s of inactivity; nothing implemented it. Summoning the orb put a permanent widget over whatever the user was doing. `OrbHost.tick` now dismisses after `IDLE_DISMISS_S` of quiet, and the set is deliberately narrow - only `idle`, `success` and `error` may leave. `listening`, `thinking`, `acting` and `speaking` are work in progress, and `awaiting_approval` and `handoff` are waiting on a person, so hiding any of those would take the screen away mid-task or take a question away from the person it was addressed to. The timer is quiet time, not uptime: it restarts whenever the state changes. Eleven tests cover the timeout firing, not firing early, restarting, and never firing for work, handoffs or approvals. | **in progress** — captured drawing all three states, and the key is verified on the live window; a human eye is still needed | not run |

### T4.3 — the card, the unit bug that made it 607 px tall, and the rule that stops self-approval, 2026-12-04

**What T4.3 asks for.** An approval card sized 320 px with a 12 px radius, dark, that shows the exact
action, the target, and for red actions the full payload, with Approve / Edit / Cancel and the
plan's voice words. **"Done when": tools must refuse any click or key aimed at a Dracula window, so
the assistant cannot approve its own card.**

**The four modules, split by what each can prove.**

| File | What it owns | Why it is separate |
|---|---|---|
| `orb/card.py` | What the card *says*: the tool, the verbatim arguments, the target, the stated cut | Pure data. Frozen, so two cards compare as values and a test can assert one without a display. |
| `orb/card_actions.py` | What an *answer* means: keys, voice words, and the verdict | The only part that must be strict about what a word is allowed to mean. Kept away from the drawing. |
| `orb/card_render.py` | Pixels | The one place in the orb that draws words. |
| `orb/__init__.py:compose_card` | PNG bytes for the same webview the orb draws into | So the whole path from `approval.request` to pixels is testable without a display. |

**The bug that a test caught because it asked about proportions, not a pixel count.** The first
renderer computed the card's height in *supersampled* pixels and then multiplied by `SUPERSAMPLE`
again for the canvas, used that doubled number as the final height, and resized to it. The result was
a **320×607** card - correct width, twice the height, visibly squashed text - for a two-line action.
Every size assertion I had written up to that point passed, because they all checked the width. The
test that found it asked whether scaling to 2× dpi scales *both* dimensions: `scaled.height ==
round(base.height * dpi)`. That invariant cannot be satisfied by a card whose height is computed in
one unit and consumed in another.

The fix is one unit convention stated in the module docstring: every measurement is in supersampled
pixels, and `render_card` converts to final pixels in exactly one place. The comment names the bug,
because a future reader changing `PADDING` needs to know which space they are in.

**A second bug, found by writing the test rather than by reading the code.** `buttons()` offered
"Allow for session" whenever `can_remember` was true, including on a **red** card. The plan is
explicit that `auth_grant`, `send_external`, `delete`, `install` and `spend` "always confirm, even
inside the contract, even with a session grant". So that button's only possible outcome was a
refusal, and - worse - it *looked like it worked*. Now `2 <= tier < 3`: a session grant is offered
only where it can actually take effect.

**Standing rule 5 is enforced where it can be, and the wiring is what is tested.**
`dracula/self_target.py` refuses any click, keystroke or hotkey aimed at our own window, matching by
**process id** and falling back to the window title only when the host reports no pid. It is wired
into `ui_click`, `ui_type` (both platforms) and `ui_hotkey`; `tests/dracula/test_self_target.py` (21
checks) proves the rule *and* that each of those three tools consults it, because a rule nothing
calls is the exact failure T1.7 shipped once.

**The card never invents a verdict.** `card_actions.decide` returns only `allow` / `deny` / `edit`,
and a test asserts that set against what `orchestrator._execute` actually honours - it compares
against `"allow"` and treats everything else as a refusal. A card returning a plausible-sounding but
unknown verdict would silently deny the user's own approval.

**The controller clears only on a matching resolution.** `approval.resolved` for an older request
must not dismiss the card now on screen; `test_a_stale_resolution_leaves_the_current_card_alone`
pins it.

**Honest limits.** Six cards were rendered and their size, corners, opacity, aspect ratio and text
presence checked programmatically - the browser tool needed to *look* at them was not available in
this environment. **No person has clicked a card.** The keys and the voice words are tested as
functions, not pressed. And the card has no window to live in yet: `compose_card` returns bytes, and
T4.4 is the task that hosts them.

### T4.4 — the window, and the five defects that only running it could find, 2026-12-05

**What T4.4 asks for.** Start at login without a console, hidden until summoned, and a window that
hosts the orb and the card. The "Done when" is that the orb appears on summon and disappears on
command, over other windows, without stealing focus.

**What exists.** `orb/window.py`. The split follows T4.2's precedent: everything decidable without a
screen is a pure function (`origin`, `visible_for`, `data_url`, `screen_rect`, `scaled_size`), and the
classes at the bottom are the thin part that talks to pywebview. `OrbWindow` owns one window;
`OrbHost` is the controller plus that window, and is testable with a fake. `gateway.Hub.on_message` is
the observer that feeds it — called **before** the no-clients early return, because the normal case
for a background assistant is no browser tab open at all, and an observer after that return would
never fire. `shell.run_window(on_start=…)` runs the host loop on the web view's own thread, and
`__main__.py` creates the host, passes the saved position and honours reduced motion.

**The position is read but never written, because dragging was never implemented.**
`__main__._saved_orb_position` reads `orb_position` out of the store and `position.load_box`
clamps it, so the reading half works and is tested - but searching the whole tree for
`orb_position` returns three hits, all on that read path, and **no writer anywhere**. There is
nothing to record: `easy_drag=False` and no drag handler in the page, so the user has no way to
move the orb and the stored point would always be the default. That makes the plan's
"draggable, position remembered, double-click resets" **not done**, rather than done and
untested. The clamp and load logic is real work a future drag handler will need, which is why
it was not deleted; what was wrong is any statement that the position is currently saved.

**Five defects, every one found by running the thing rather than by reading it.**

1. **`show()` steals focus even with `focus=False`.** Measured on pywebview 6.2.1 / WebView2. An
   assistant that pulls focus out of what you are typing into, every time you say its name, is worse
   than no orb. `show()` records the foreground window and puts it back. What is deliberately *not*
   done is calling `ShowWindow` directly — `shell.py` already records that doing so leaves the
   embedded WebView2 unpainted.
2. **pywebview's default `min_size` is `(200, 100)`.** An 84 px orb became a 200×200 window, which at
   the bottom-right corner ran off the screen. `create` now passes `min_size` explicitly.
3. **The frameless window is 118 px wide even when 68 px tall.** Measured, and `resizable` made no
   difference either way, so it is not the caption buttons — it is a WinForms minimum that
   `FormBorderStyle = None` does not give back. Placement by the orb size alone therefore hung the
   right edge off-screen. `position.clamp_box`/`load_box` take width and height separately, `origin`
   accepts the measured size, and `reposition` reads it back from the live window.
4. **`height:100%` on the image never resolved.** With no height on `html,body`, the orb drew at its
   intrinsic 119 px inside a 68 px window — clipped, not scaled. `getBoundingClientRect` returned
   `{"width":119.2,"height":119.2}` for a 118×68 window, which is how it was found.
5. **A window created both `hidden` and `transparent` never builds its web view.** pywebview's own
   source calls its show/hide pair "a hack to make transparent window work", and that branch only
   runs when the window is created visible. The window is now created visible and hidden on the
   first frame — calling `hide()` before `webview.start()` raises `Main window failed to start`,
   which is what the first attempt did.

**A retraction, first, because I got this wrong and committed it.** The previous version of this
section said the transparent window "does not paint on this machine". That was not true. It was a
measurement artifact: `ImageGrab` copies the desktop DC, and under DWM a layered (per-pixel alpha)
window is not in that copy. The orb was drawing the whole time.

The correct instrument is `PrintWindow(hwnd, hdc, PW_RENDERFULLCONTENT)`, which asks the window to
render itself rather than copying the screen behind it. With that, the orb is plainly there. This is
worth stating rather than quietly editing, because "the feature does not work" and "my instrument
cannot see the feature" are opposite conclusions, and I published the wrong one.

**What a capture of the live window actually shows:**

| State asked for | Colours in frame | Centre pixel |
|---|---|---|
| `hidden` | **1** — an empty frame, which is what hiding means | `(0,0,0)` |
| `listening` | 331 | `(12,17,20)` — the dark orb |
| `error` | 322 | `(255,128,128)` — the red fault face |

`hidden` differs from `listening`, and `listening` differs from `error`. The window really is
drawing each state through the same page, data-URL and CSS path production uses.

**The sixth defect, which the capture is what found.** The first capture run reported `listening` and
`error` as **pixel-identical**, and it was right to: `spec.LOOKS` draws an `error` face and
`visible_for` returns true for it, but `OrbController.on_event` handled `kind == "error"` by clearing
the run flag alone. The state was therefore **unreachable** — a failed run fell back to `idle`, which
says "nothing to report" about something that just failed. `precedence` now takes an `error` flag
that outranks a run in flight, and every "new activity" branch clears it. Verified on the live
window: the
centre went from `(12,17,20)` to `(255,128,128)`.

That defect was invisible to reading and to the test suite; only a capture of two states compared to
each other found it. The four regression tests are in `test_orb_window.py`.

**What is proved, and what is still open.**

| Claim | Status |
|---|---|
| Placement keeps the window inside the 24 px margin | **proved** — `origin` returns `(1778, 988)` for a measured 118×68 window on 1920×1080; right edge 1896, exactly 24 px in |
| Summon shows, dismiss hides | **proved live** — `IsWindowVisible` true after a `listening` event, false after `hidden` |
| Showing does not take focus | **proved live** — foreground window title identical before and after |
| The window is always-on-top | **proved live** — `WS_EX_TOPMOST` set |
| The window draws the orb, and draws a different one per state | **proved** — the table above, captured from the live window |
| **The space around the orb is transparent on screen** | **PROVED WRONG, then fixed.** Neither pixel instrument could settle this, and both were tried: `PrintWindow` returns the window's own render, where transparent reads as a dark grey indistinguishable from a dark box, and copying the *desktop* returns all black even for a hidden window's rectangle. **Reading the window's own extended style did settle it**: `0x8050008`, with no `WS_EX_LAYERED`, so Windows had no per-pixel alpha and the rectangle really was opaque — pywebview's `DefaultBackgroundColor = Color.Transparent` affects the page, not the form, and its "Chromium transparency hack" is a show/hide pair, not a layered window. Fixed by `WS_EX_LAYERED` + `LWA_COLORKEY` (DEC-010). Verified after the fix by sampling the live window: the corner pixel is the exact key colour `(0, 255, 0)` and the orb centre is not. What is still open is the *look*, not the mechanism: a person should confirm the orb's edge sits cleanly on a real desktop and check the card's corner fringe. |

So T4.4 stays `in progress`. Not because the orb is invisible — it draws, per state, measured — and not
because of transparency, which is now measured rather than argued about (DEC-010), but because its last two
words are "a person confirms it", and nobody has yet looked at the screen while the assistant
listened. What that person should look at now is narrower and specific: whether the orb's edge sits
cleanly on the desktop, and whether the **approval card's corners fringe green** — the known cost of a
colour key, recorded in DEC-010 rather than hidden.

**Evidence.** `tests/dracula/test_orb_window.py` → **22 checks** (placement and clamping, the
`min_size` and 118 px regressions, visibility, the page's entry points, the host loop's redraw
avoidance, `appear`/`dismiss` being state-only so the hotkey thread never draws, the observer firing
with no HUD client, and the four `error`-state regressions), plus `tests/dracula/test_orb_transparency.py` → **10 checks**: the page paints the
key rather than `transparent`, `COLORREF` byte order matches the CSS colour, the key is absent from every
state across four animation phases, the layered bit is set *before* the key, an existing style is preserved,
and a failure returns False instead of raising. Full suite **1622 passed, 23 skipped, 0 failed**.
`ruff check src tests scripts` → clean.

**Evidence.** `uv run pytest -q` → **1582 passed, 23 skipped, 0 failed**. `uv run ruff check src tests
scripts` → clean. `scripts/card_states.py` writes six PNGs: 320×240 (write), 320×272 (shell, red),
320×224 (send), 320×316 (overflow, with the cut stated), 320×220 (Hindi), 320×100 (bare).

### T5.1 — the extension, and the second copy of the classifier that nearly shipped, 2026-12-06

**What T5.1 asks for.** An MV3 extension in `extension/` with a fixed `key` so the ID is stable, and
permissions for native messaging, scripting, tabs and storage. Site access optional and per site. A
content script offering snapshot, click, type, read field, key press, wait. Password and one-time-code
fields excluded from everything. **"Done when": tests against a local test page containing a password
field - its value is never returned.**

**Seven files, and the reason each is separate.**

| File | Owns | Why it is not in another file |
|---|---|---|
| `manifest.json` | What Chrome enforces | The only file the browser reads. No `content_scripts`, no granted hosts. |
| `field_guard.js` | What a field *is* | The single classifier. `browser.py` composes this file rather than keeping a copy. |
| `scope.js` | What a command may touch | Pure, so the default-deny rule is testable without a browser. |
| `refs.js` | Element handles | A page cannot forge a ref; a stale one resolves to nothing. |
| `actions.js` | The six operations | The only file that touches the DOM, and the only one the guard gates. |
| `messages.js` | The content-side router | The second scope check, in the page's lifetime rather than the worker's. |
| `background.js` | The service worker | Owns the native port and the browser's own permission answer. |

**The extension ID is computed, not chosen.** `eofgcfgmejamhjocbnmcohokngkdmkol` is SHA-256 over the
manifest's public key, first 16 bytes, hex, digits remapped to `a`-`p`. `scripts/extension_key.py`
re-derives it, and `test_extension.py` re-derives it again, so a regenerated key cannot silently
invalidate the native host's `allowed_origins` - it fails a test first.

**Three properties that would be vulnerabilities if they became policies.** No `content_scripts` and
no `host_permissions`, so the browser refuses before any scope check runs - a scope bug is not the
only thing standing between the core and a site. No `fetch` in the worker, so the native port is the
only route out and a page that runs code in the extension still has no network path to inherit. And
no `value` key on a forbidden field - absent from the object, not empty, so there is no moment at
which a secret exists in a variable that could be logged.

**The defect this task nearly shipped: a second copy of the security rules.** `browser.py` carried
`_FIELD_CHECK_JS` with the same four regexes the extension needs. Two copies of a security rule
drift - the day one is tightened, the other stays loose, and a field Python refuses becomes typeable
through the extension. So `browser.py` now reads `extension/field_guard.js` and composes it into the
expression Playwright evaluates, a missing file is a hard error rather than a silent fallback to "no
guard", and `test_there_is_exactly_one_classifier` fails if a second table creeps back in. The
existing `test_credentials.py` was rewired to exercise that composition, which means it now fails if
*either* half breaks.

**The done-when, tested against a real browser.** `test_a_password_value_is_never_returned` serves a
page containing a password and an OTP field, injects the real content scripts, and asserts the secret
string appears **nowhere** in the JSON of anything returned. The assertion is deliberately blunt,
because a redaction that forgot a field would still pass a per-field check. Both `read_field` and
`type` refuse with `password`/`secret` as the reason, and the ordinary username field stays readable -
so the refusal is targeted, not blanket.

**Three test defects found while writing it, all of which would have produced false results.** The
first version used `page.set_content`, which leaves the document at `about:blank`; the scope check
rightly refused it, and the test would have "passed" as an out-of-scope check while exercising no
scope logic at all. The second asserted on an element `id` in a snapshot that deliberately carries no
ids - the snapshot reports what a person would call the field, not its structure. The third assumed
Playwright's bundled Chromium was installed; it is not, and the app drives Edge via `channel=`, so
the test now prefers the same engine the product uses and says which one ran.

**Measurements.** `extension/` 7 files. **1702 passed, 23 skipped** in 62 s. `ruff check src tests
scripts` clean. Committed as `4f80066`.

**What T5.1 does not claim.** The six actions are unit-tested and the snapshot is exercised in a real
page, but no native host exists yet, so the round trip from the core through Chrome and back is
T5.2's to prove. `wait` is implemented and untested against a genuinely slow page.

### T5.2 — the native host, and the protocol I invented before reading the one that existed

**What T5.2 asks for.** A native-messaging host so Chrome can reach the core, registration for the
host in the OS, and **"done when": a round-trip test with a fake extension.**

**The defect that shaped the task: I wrote the host before reading the extension.** The first draft
assumed Chrome's opening frame was `{"type": "connect"}`, that every frame was a request needing a
synchronous reply, and that a host replying to what it was sent was therefore correct. Then
`extension/background.js` was read. It posts `{type: 'hello', version}` and then **waits** - the core
originates commands, and an `id` pairs each answer with its request. A host built on the draft would
have answered a request nobody made and never carried a `snapshot` at all, and **the test would have
passed, because the test asserted the draft too.** Both files were rewritten around the real
protocol. The lesson is recorded in `test_native_host.py`'s docstring rather than only in a commit
message, because that is where the next person will be looking.

**Three files, and why the split is where it is.**

| File | Owns | Why not merged |
|---|---|---|
| `bridge.py` | The core's listener, the wire format, id correlation | The codec is pure and testable without a process; the listener is not. |
| `native_host.py` | The process Chrome starts | It must be importable by Chrome with no side effects on import. |
| `register.py` | Per-OS registration | It writes registry keys and config files; nothing else should. |

**The host is a pump, not a request/reply loop.** Two directions run at once: a worker thread reads
Chrome's frames and forwards them to the core, the main coroutine reads the core and writes Chrome.
This is not stylistic - with one direction the extension's `hello` would arrive and nothing would
ever be sent back except in reply, so the core could never originate a command. The id is what makes
two requests in flight safe; a test answers two commands *in reverse order* and asserts each call
receives its own answer.

**Four defects found by running it, all of which looked fine in review.**

1. **The no-core path answered only the first frame.** It read one frame and returned, so a malformed
   frame meant nothing was written at all and the extension blocked forever on a reply that could
   never come - the exact silent hang the function exists to prevent. It now answers every frame
   until the pipe closes.
2. **A test asked a writer to read.** `StreamWriter` has no `readline`. The test failed on the missing
   method, not on the refusal, so it was proving nothing about the token - the one thing it exists to
   prove.
3. **The correlation test deadlocked.** It awaited the first request before issuing the second, while
   the fake extension blocked reading that second command. Both are now issued concurrently.
4. **A malformed frame desynchronised the stream.** The test declared a 5-byte length and sent 7
   bytes, leaving two in the pipe so every later header was read from the middle of the previous
   body. That is not a malformed *frame*, it is a corrupt *stream*, and the host is right to stop. The
   test now sends a frame bad only in its body, and a separate test asserts that an impossible length
   is refused rather than guessed at.

**Why a loopback socket and a token file, rather than a pipe.** Chrome will only talk to a process it
started, and the core is a long-lived app Chrome did not start. So the host is a relay and the core
listens. The port is ephemeral - a fixed one collides and is discoverable - and the address and token
go in a file only the current user can read: `0600` on POSIX, an explicit `icacls` DACL on Windows,
because `chmod` on Windows is a suggestion `os.stat` will not honour. A wrong token is refused in
constant time, and the test measures the file's real mode rather than trusting the code that set it.

**The done-when, tested for real.** The round-trip test starts the real `Bridge`, runs the real
`native_host.serve` over **real OS pipes**, sends a command from the core, reads the frame on the
"extension" side, answers it, and asserts the answer resolves the original call. Every hop is the
production one; only Chrome itself is replaced, because it is the one part that cannot be scripted.

**Wired, not merely written.** The Hub starts the bridge in `start()` and stops it in `stop()`, so
the code is reachable from the running app rather than a module nothing calls. A failure to bind is
logged and swallowed: a browser integration that cannot start must not stop Jarvis answering
questions, and the tools then say "no browser connected", which is true in both cases. `doctor` gained
a *Browser extension* check that reads the same places Chrome does, and it was verified live - it
reported "not set up" with the exact command to fix it, rather than a green tick over an absent host.

**Measurements.** 3 new modules, 1 test file, 24 tests in it. **1726 passed, 24 skipped** in 67 s.
`ruff check src tests` clean. `python -m jarvis --doctor` on this machine: **16 passed, 0 failed, 1
warning** - the warning being, correctly, that the extension is not installed yet. Code committed as
`0c554d1`.

**What T5.2 does not claim.** The bridge carries commands; the browser *tools* that would send them
still speak Playwright, so an agent does not yet drive a page through the extension. That is T5.3's
site-packs work. The host has never been launched by a real Chrome on this machine - the registry
entry is written only when someone runs `register`, and no test can press "load unpacked".

## Stage 5 — Chrome extension, native host, Kimi flow (plan M9, M10)

| Task | State | Evidence | Windows | Linux |
|---|---|---|---|---|
| T5.1 MV3 extension | **verified** | `extension/` (7 files). `tests/dracula/test_extension.py` (14 checks) re-derives the extension ID, asserts the manifest grants no site access up front, and runs the real content scripts in a local page containing password and OTP fields: the secret appears **nowhere** in anything returned. Committed as `4f80066`. Full suite at the time: **1702 passed, 23 skipped**. | **passed** | not run |
| T5.2 Native host and bridge | **verified** | `dracula/browser/{bridge,native_host,register}.py`; the Hub starts the bridge in `start()` and stops it in `stop()`. `tests/dracula/test_native_host.py` (24 checks) runs the real listener and real host over real OS pipes with a fake extension, proves reverse-order id correlation, wrong-token refusal, 0600/DACL token file, 1 MB frame limit, registration per OS, and the malformed-stream paths. Committed as `0c554d1`. Full suite: **1726 passed, 24 skipped**. | **passed** | not run |
| T5.3 Scope enforcement in the extension | **verified** | `extension/scope.js` (default deny) and the content-side second check; every command carries the contract scope and redirects need both an auth domain and a login step. `tests/dracula/test_browser_scope.py` (7 checks) + `test_extension.py` scope cases (3 checks) cover out-of-scope sites, effects, submit-without-a-send-word, and auth redirects. | **passed** | not run |
| T5.4 Extension-to-profile pairing | **verified** | `dracula/browser/pairing.py` (one-time nonce, 300 s TTL, single-use, persisted mapping), `extension/pairing.js`, the gateway `/pair/<nonce>` route and bridge redemption. `tests/dracula/test_pairing.py` (7 checks) + `test_pairing_flow.py` (5 checks) cover the page being served only for a minted nonce, host-header rebinding refusal, nonce redemption against the core's own launch record, single use, and the extension's marker/relay wiring. Committed as `59ce11b`. | **passed** | not run |
| T5.5 Onboarding extension step, `doctor` status | **unit-tested only — the manual check has not run** | `ui/src/BrowserStep.tsx` (install, pair, verify, per-site permission), `ui/src/Onboarding.tsx` (new step), `gateway.py` (`browser_status`, `start_pairing`, `verify_extension`, `open_site_permission`, the `browser.onboarding` message), `protocol.py` + `protocol.ts` (`BrowserOnboarding`), `doctor.py` (registration + pairing). `tests/dracula/test_browser_onboarding.py` (10 checks) covers honest disconnected/unpaired status, deleted profiles not being offered, nonce creation and launch-record pairing, failed-launch cleanup, real ping verification (a "connected" flag only after a pong), http(s)-only site opening, and doctor's three states. Full suite: **1754 passed, 24 skipped**; HUD build and **24 HUD tests** pass. **No person has installed the extension, paired a profile, clicked a toolbar grant, or watched a real ping succeed.** | **unit-tested only** | not run |
| T5.6 Site packs as YAML with fixtures | **verified** — saved-HTML selector tests; no live-site claim (T5.9) | `dracula/browser/packs.py`, `packs/sites/{kimi,google_account_chooser,generic_login,generic_search}.yaml`, four golden fixtures under `tests/dracula/fixtures/site_packs/`, and `tests/dracula/test_site_packs.py` (18 checks). `extension/actions.js` gains `find`, which resolves role/name → semantic attributes → CSS through the same `refs` the snapshot uses, returns only a ref, and refuses a password field without reading its value. The scoped client sends it as `find` under the `read` contract effect. **Every selector and every fallback is exercised in a real Chromium DOM against saved HTML**; `find` also skips non-rendered matches, since a `<title>` or a hidden mobile copy otherwise wins. Full suite at the time: **1786 passed, 24 skipped**; ruff clean. Live Kimi/Google verification remains T5.9. | **passed** — Edge/Chromium, saved fixtures only | not run |
| T5.7 Login handoff state machine | **verified** — mock login site in Chromium; live Kimi/Google is T5.9 | `dracula/browser/handoff.py` (`LoginHandoff`, `LoginPacks`, `mask_email`, `find_all` multi-strategy lookup, `submit` action in `extension/actions.js` + `messages.js`, `step="login"` auth-domain scope in `extension/scope.js` + `browser/scope.py`, `packs/sites/generic_login.yaml` login wall/methods). `tests/dracula/test_login_handoff.py` (7 checks) exercises the full `OPENED -> ASK_METHOD -> CLICK_METHOD -> ACCOUNT_CHOOSER -> CONSENT -> HANDOFF -> READY` flow in Chromium over a mock HTTP login site, verifying password/OTP/CAPTCHA/passkey handoffs, privacy email masking, refusal of non-page account names, no `type` commands sent, and zero secret values in bridge payloads. | **passed** — Edge/Chromium, mock site | not run |
| T5.8 Prompt dictation | **verified** — Kimi fixture in Chromium; live Kimi is T5.9 | `dracula/browser/dictation.py` (`PromptDictation`, `parse_edit`, `extract_prompt`, `apply_change`), `dracula/effects.py` (Romanized Hinglish `likho`/`kholo`/`bhejo` and `submit` effect words), `extension/actions.js` (`contenteditable` range replacement before `insertText` when `!append`). `tests/dracula/test_prompt_dictation.py` (5 checks) proves `"Kimi mein 'summarise this PDF' likho"` types, verifies with `read_field`, and asks `"Send?"` without submitting; `"aur bhejo"` (inline or follow-up) re-verifies with `read_field` and submits; `"again"`, `"change X to Y"`, Hindi verbatim dictation, and `"cancel"` pass in Chromium. Full suite: **1798 passed, 24 skipped**; ruff clean. | **passed** — Edge/Chromium, mock site | not run |
| T5.9 Manual run with real Kimi and Google | not started — needs a person and live Chrome | | | |

## Integration Plan (`AGENT_INTEGRATION_PLAN.md`) — Stage 0 Baseline and Safety Audit (2026-12-12)

Recorded before modifying any specialist adapter or routing code, per `AGENT_INTEGRATION_PLAN.md` §7 Stage 0 and §13.

### 1. Baseline repository and verification state

- **Branch / base HEAD:** `dracula` at `87f8021` (with Stage 4 DEC-011, T5.5, T5.7, T5.8, `.gitignore` cleanup for `*.zip` / `external/` / `.venv-*/`, and `STATUS.md` / `README.md` updates).
- **Full Python test suite (`uv run pytest -q`):** **1798 passed, 24 skipped, 1 warning** (`mss.mss` deprecation in `src/jarvis/vision.py:31`) in 68.69 s.
- **Lint (`uv run ruff check src tests scripts`):** passed (0 errors).
- **HUD tests & build (`npm --prefix ui test`, `npm --prefix ui run build`):** **24 passed** (`src/hud.test.ts`); `tsc --noEmit && vite build` clean in 955 ms.
- **Doctor (`uv run jarvis --doctor`):** **16 passed, 1 warning, 0 failed** (expected warning: Chrome extension not yet loaded/registered in local Chrome; 30 tools offered, 232 registered).

### 2. Existing Dracula subsystems audited

| Subsystem | Observed files | Current behaviour and safety boundary |
|---|---|---|
| Browser tools | `src/jarvis/tools/browser.py`, `profile_tools.py`, `chrome_tools.py`, `src/jarvis/dracula/browser/{aliases,bridge,dictation,handoff,launch,native_host,packs,pairing,profiles,register,scope}.py`, `extension/*` | `tools/browser.py` runs Playwright on a dedicated `data/browser` profile (`field_guard.js` injected directly). `profile_tools.py` launches the user's real Chrome profile; `extension/` + `dracula/browser/` enforce default-deny `scope.js`, `field_guard.js`, `LoginHandoff`, and `PromptDictation`. Legacy `chrome_tools.py` CDP tools remain registered but excluded from `OFFERED`. |
| Desktop tools | `src/jarvis/tools/desktop.py`, `computer.py`, `shell.py`, `files.py`, `registry.py` | Windows Start-app index + launch (`apps_search`, `apps_open`), Win32 window management (`windows_list`, `window_focus`, `window_set_state`, `window_close`), Windows UI Automation (`ui_snapshot`, `ui_click`, `ui_type`, `ui_hotkey`), `shell_run` (in `RESTRICTED`, PowerShell, `sensitive=True`, `host.kill_tree` on cancel/timeout), `self_target` guard blocking action on Dracula's own window. |
| Gemini provider & secrets | `src/jarvis/config.py`, `providers/router.py`, `providers/openai_compat.py`, `secrets.py` | `gemini` configured as OpenAI-compatible endpoint (`https://generativelanguage.googleapis.com/v1beta/openai/`) with `Router` health/model routing (`smart` vs `fast`). Keys stored in Windows Credential Manager via `keyring` (`secrets.py`, fallback `JARVIS_KEY_GEMINI` env var for dev) and tracked in `secrets._known` for redaction. |
| Task Contract, approval, audit, kill switch | `src/jarvis/dracula/{contract,effects,gate,execute,injection}.py`, `src/jarvis/orchestrator.py`, `audit_chain.py` | `Run.gate.open_for(text)` builds `TaskContract` solely from utterance + rule intents. `gate.check` enforces `ALWAYS_CONFIRM` (`auth_grant`, `send_external`, `delete`, `install`, `spend`) and effect scope before policy tiers. Taint tracking flags untrusted outputs. `audit_chain.py` seals SQLite audit rows with HMAC-SHA256 (`audit_hmac` keyring key). `run_bounded` and `orchestrator.cancel()` enforce <200 ms cancellation. |

### 3. Capability matrix vs donor/reference repositories (inspected locally from supplied archives)

| Reference archive | Observed version / licence / Python | Inspected capabilities | Gaps & integration decision |
|---|---|---|---|
| `ULTRON-main.zip` | Local archive (`ULTRON-main-main/`), no public upstream URL | `actions/browser_control.py` (1428 lines: Playwright + `find_spec` lazy import check, trailing punctuation URL stripping, native fallback), `actions/computer_control.py` (781 lines: PyAutoGUI + screen-find), `core/action_loader.py` (281 lines: `strip_meta()` keeping `tier`/`brief` off Gemini declarations, `NON_BLOCKING`/`WHEN_IDLE` hints). | Keep as **design reference only** (do not embed). Useful patterns for future stages: `find_spec` lazy tool gating, `strip_meta()` schema hygiene, URL trailing-punctuation cleanup. |
| `browser-use-main.zip` | `1.0.12`, **MIT**, `>=3.11,<4.0` (`google-genai==2.34.0`, `pydantic==2.14.3`, `pydantic-ai-slim==2.66.0`, `browser-harness==0.1.16`, `mcp==2.3.0`) | Autonomous multi-step CDP browser agent loop with page observation and Gemini (`google-genai`) support. | **Justified for Stage 2** *only* for complex multi-page research/forms that fixed selectors cannot cover, run in an isolated `.venv-browser-use` worker (avoiding dependency pin conflicts with Dracula) behind a domain/effect/timeout-bounded adapter. Simple navigation/search/Kimi stay on existing Dracula tools. |
| `UFO-main.zip` (`ufo/`) | `UFO²`, **MIT**, Python `3.10 \| 3.11` | HostAgent + AppAgents multi-application Windows UIA/Win32/WinCOM orchestration. | **Justified for Stage 3** *only* for complex multi-app Windows workflows, run in an isolated Python 3.10/3.11 worker process behind a narrow local adapter preserving Dracula's contract, approval card, `self_target` guard, and kill switch. |
| `01-main.zip` | `0.0.14`, **AGPL**, `>=3.10,<3.12` (`open-interpreter`, `livekit`, `realtimestt`, `realtimetts`) | Voice client/server loop and speech turn feedback. | **Reference only — do not embed or depend on** (AGPL licence, Python `<3.12`, experimental without safeguards). Dracula already covers wake word, PTT, faster-whisper, edge-tts, and orb feedback. |

### 4. Integration Stage 1 — Deterministic Routing, Contracts & ULTRON Hygiene

- **Verified (`test_integration_stage1.py`, 14 tests):** `src/dracula/dracula/integrations/{models,router}.py` (`SpecialistRequest`, `SpecialistResult`, `RouteDecision`, `classify_route`, `build_specialist_request`, `dispatch_specialist`), ULTRON trailing-punctuation cleanup in `policy.py:normalise_web_url`, and internal metadata stripping (`strip_declaration_meta`) in `tools/registry.py`.

### 5. Integration Stages 2–7 — Isolated Specialist Adapters, 01 Evaluation, Full Orchestrator/UI/Audit Wiring & Security Validation (2026-12-12)

- **Integration Stage 2 (Browser Use `1.0.12` adapter & worker — unit/subprocess-tested):** `src/dracula/dracula/integrations/browser_use.py` (with `cancel()`), `workers/browser_use_worker.py` (honours `DRACULA_GEMINI_MODEL`, enforces `allowed_effects` boundaries, `captcha_solver=False`, `web_search=False`), `_worker.py` (`cancel_active_worker`, `_RESTRICTED_ACTIONS` check, secret redaction), `DEC-013`. Optional `.venv-browser-use` is not installed in base runtime (`unsupported` when absent).
- **Integration Stage 3 (UFO² isolated Windows adapter & worker — unit/subprocess-tested):** `src/dracula/dracula/integrations/ufo2.py` (with `cancel()`), `workers/ufo2_worker.py` (session evidence collection + runtime `_is_self_window` Dracula guard instead of stub), `DEC-014`. Optional `.venv-ufo2` / `external/UFO` are not installed in base runtime (`unsupported` when absent).
- **Integration Stage 4 (Open Interpreter `01` `0.0.14` evaluation — verified):** `DEC-012` rejects embedding `01` (AGPL licence, Python `<3.12`) and retains Dracula's voice stack.
- **Integration Stages 5–7 (End-to-end Orchestrator routing, Audit DB, OutcomeVerifier, HUD UI, docs & regression matrix):**
  - `src/dracula/orchestrator.py` routes complex multi-page browser / multi-app desktop utterances through `classify_route` & `_run_specialist` (after contract/language setup, before greedy fast-path `open`/`copy`), propagates `Orchestrator.cancel()` kill switch to active specialist worker PIDs, emits `contract_id` & `engine` on both interactive and `run_headless` `tool.start` events, and runs `OutcomeVerifier` (`specialist:*` registered in `outcome_verify.py`).
  - `src/dracula/store.py` migrates/stores `engine` and `contract_id` on `audit` rows (alongside `T1.9` keyring head anchoring in `audit_chain.py`). `src/dracula/gateway.py:specialists_status()` exposes `installed`, `available`, and `detail`.
  - HUD (`ui/src/{protocol.ts,store.ts,Console.tsx,Audit.tsx,Settings.tsx}`) synced and built: displays non-default `engine` tags in Activity, `Engine` column in Audit table, and `Optional Specialists` status in Settings → Connections.
  - Documentation & notices updated (`docs/INSTALL.md` Gemini + `.env` + local ZIP setup guide, `docs/DECISIONS.md` `DEC-015`, `THIRD_PARTY_NOTICES.md` §6, `.env.example`, `requirements*.txt`, `scripts/setup_local_specialists.py`, `tests/dracula/test_integration_stage5_and_workers.py`). Full suite: **1877 passed, 24 skipped**; HUD **24 passed** + Vite clean; Ruff clean; `dracula --doctor` **16 passed, 1 warning**.

## Stage 6 — Linux (plan M4 on Linux, hotkeys)

| Task | State | Evidence | Windows | Linux |
|---|---|---|---|---|
| T6.1 `host/_linux.py` (flip gate) | **unit-tested only** | `src/jarvis/host/_linux.py`, `host/__init__.py` (`IS_LINUX`, `host.linux`): PyGPT-pattern `session_type()` (`x11`/`wayland`/`unknown`), `xdg-open`, `wl-copy`/`wl-paste` + `xclip`/`xsel`, `loginctl lock-session`, `paplay`/`aplay`, `xdotool` `foreground_app()`. `tests/dracula/test_linux_stage6.py::test_t61_*` (2 tests). | **passed** (mocked Linux commands) | **unavailable** — Windows 11 host |
| T6.2 Linux roots and sensitive paths | **unit-tested only** | `src/jarvis/policy.py` (`_LINUX_ROOTS`, `system_roots_for()`, Linux browser profile dirs `google-chrome`/`chromium`/`microsoft-edge`/`brave-browser`, `keyrings`, `.password-store`). `test_t62_linux_roots_and_sensitive_paths`. | **passed** | **unavailable** — Windows 11 host |
| T6.3 Per-OS tool implementations | **unit-tested only** | Linux branches in `tools/media.py` (`wpctl`/`pactl`, `playerctl`), `tools/desktop.py` (`.desktop` discovery, `gtk-launch`, `wmctrl`/`xdotool` windows), `tools/quick_settings_tools.py` (`brightnessctl`, `wpctl`), `tools/screenshot_tools.py` (`grim`/`scrot`/`import`), `tools/extra.py` (`systemctl`/`loginctl`). `test_t63_linux_tools_volume_media_apps_windows_brightness`. | **passed** (mocked binaries) | **unavailable** — Windows 11 host |
| T6.4 AT-SPI backend for `ui_*` | **unit-tested only** | `host/_linux.py` (`atspi_snapshot`, `atspi_click`, `atspi_type`, `atspi_hotkey` with `pyatspi`, Devanagari clipboard paste, password-role skip/refusal, `self_target` guard) + `tools/computer.py` `IS_LINUX` branches. `test_t64_atspi_lists_3_apps_clicks_and_refuses_passwords` exercises 3 apps, password refusal, and Dracula self-window refusal. | **passed** (mocked AT-SPI tree) | **unavailable** — Windows 11 host |
| T6.5 Linux hotkeys and tray; Wayland trigger | **unit-tested only** | `hotkeys.py` (`_LinuxX11Hotkeys` via `libX11.so.6`, Wayland degraded no-op), `tray.py` (`pystray` + `~/.config/autostart/jarvis.desktop`), `__main__.py` + `gateway.py` (`jarvis push-to-talk start|stop`, `jarvis kill`, loopback `/api/control/{action}` with bearer token), `doctor.py` (session type, Wayland notice, `pyatspi`, pywebview fallback). `test_t65_wayland_doctor_and_cli_triggers`. `requirements-ci-linux.txt` updated and verified resolvable for cp312 Linux (61 packages). | **passed** | **unavailable** — Windows 11 host |
| T6.6 Flagship e2e on Linux X11 | **unit-tested only** | `test_t66_linux_x11_flagship_browser_flow` verifies `_register_linux` native host manifests (`google-chrome`, `chromium`), `LoginHandoff`, and Kimi `PromptDictation` submit under simulated Linux X11. Full suite: **1805 passed, 24 skipped**; ruff clean. | **passed** (mock extension bridge) | **unavailable** — Windows 11 host |

## Stage 7 — Wake model, push-to-talk, language evidence (plan M6, M7)

| Task | State | Evidence | Windows | Linux |
|---|---|---|---|---|
| T7.1 Push-to-talk | **built and unit-tested; not verified by hand on a keyboard** | `src/jarvis/dracula/ptt.py` (hold/release state machine + key-state poller), `src/jarvis/dracula/keystate.py` (chord parsing, `GetAsyncKeyState`), `wake.py` `begin_ptt`/`end_ptt`/`cancel_ptt` + a `ptt` transcription stage, `gateway.py` `_apply_ptt`/`_on_ptt` + `ptt_keys` validation, Settings field, 20 tests in `tests/dracula/test_ptt.py`. Windows only; `keystate.available()` is false elsewhere and the setting is saved but inactive. **Nobody has actually held the key**: the poller reads a real keyboard, which no test can press. | **unit-tested; not exercised by hand** | n/a — `available()` is false |
| T7.2 Golden corpus per language | **in progress — tooling complete and tested; no recordings exist** | `eval/prompts.yaml` (102 English + 110 Hindi prompts), `src/jarvis/dracula/eval/prompts.py` (loader), `eval/audio.py` (encryption at rest), `scripts/record_corpus.py` (the sitting), `docs/T7.2-recording.md` (procedure), `tests/dracula/test_corpus_audio.py` (12 checks). `corpus.load()` gained a `speaker`/`condition` requirement and a **consent gate that refuses to load a speaker's audio without an entry in `eval/consent.yaml`**. **The recordings themselves do not exist**: T7.2's bar is 2 speakers × quiet and noisy, and that needs two people at a microphone. | **tooling unit-tested; no audio captured** | not run |
| T7.3 Custom "dracula" wake model | **in progress — gate & loader built; model training & 2h live recording open** | `src/jarvis/dracula/wake_model.py` (`WakeGateReport`, `evaluate_false_triggers`, `resolve_custom_wake_model` enforcing `>=2.0h`, `<1.0/2h` false triggers, and `training_licences`), `wake.py:_model_files(enable_dracula_model=...)` behind flag, `scripts/eval_wake_gate.py`. `tests/dracula/test_wake_model_gate.py` (2 tests). Full suite: **1826 passed, 24 skipped**; ruff clean. Custom `dracula.onnx` weights are not yet trained against real 2h audio, so flag stays off by default. | **unit-tested; real 2h audio pending** | not run |
| T7.4 Speech-model decision per language | **verified for English and Hindi; blocked for Marathi and Bhojpuri** | `scripts/model_sweep.py` + `docs/eval_en.md` + `docs/eval_hi.md`, generated from real runs. **English:** `base.en` 0.0% WER / 100% intent, unchanged — the multilingual `base` scored 9.1%, so the English-only model wins outright. **Hindi:** `small` 78.6% / 17%, `medium` 71.4% / **33%**, `base` 107.1% / 0%. `_DEFAULT_MODELS` now ships `medium` for Indic. **Marathi and Bhojpuri have no labelled clips, so no model was chosen for them** — they inherit the Indic default by construction, not by evidence, and that is recorded in both documents. AI4Bharat checkpoints are named by the work order and are **not measured**: not installed and not on the `faster-whisper` path. | **verified** — the runs are real and reproduce | not run |

### T7.1 — push-to-talk, and why it is not a hotkey, 2026-12-03

**What T7.1 asks for.** "Push-to-talk: hold a key, speak, release; the utterance is sent." The
part that is easy to get wrong is "hold", and it is not a detail — it decides which Win32 call can
be used at all.

**`RegisterHotKey` cannot express this, and that is the design constraint.** The summon and kill
shortcuts use it, and it reports a *press* and nothing else: there is no key-up event. A listener
built on it would open the microphone on press and have no way to know when to stop, and the only
workarounds are a fixed timer (which truncates a long command) or a second press (which is the
dictation-app pattern `wake_keys` already implements — a different feature, already shipped). So
push-to-talk polls `GetAsyncKeyState`, which reports *state*. The cost of that choice is stated in
`keystate.py`: it works on Windows and nowhere else, because there is no portable way to ask "is
this key down" without a window, an Accessibility grant or a display server. On other platforms
`available()` is false and the setting is saved but inactive rather than appearing to work.

**The split that makes it testable.** No test can press a physical keyboard, so the decision logic
is a pure class: `PushToTalk.poll(down, now)` returns `started`, `finished`, `too_short` or `None`,
and takes its time as an argument so a two-second hold costs a microsecond in a test. `KeyStatePoller`
is the small, untestable half that feeds it real samples. 20 tests cover the machine and the chord
parser; none of them proves a keypress works, and this section says so rather than implying
otherwise.

**Three bugs the machine would have had, which the tests have instead.**

1. **A poll is not an event.** At 20 Hz, returning a transition for every sample would open the
   microphone twenty times a second. `poll` returns `None` while the state is unchanged, and a test
   asserts forty consecutive held samples produce exactly one `started`.
2. **A tap is not an utterance.** A bumped chord sends ~40 ms of room noise to the recogniser,
   which will sometimes return words. Holds under `min_hold_s` (250 ms) are discarded as
   `too_short`, and the caller is told why instead of being left with an empty transcription.
3. **`ctrl` alone is not a chord.** Holding ctrl is how a person copies text; a listener that
   accepted it would open the microphone during ordinary typing. `keystate.parse` refuses a chord
   made only of modifiers and names a useful key instead. The same parse runs at settings-write
   time, so a typo is rejected when it is saved rather than discovered as a key that does nothing.

**The microphone is shared, not duplicated.** A second `InputStream` on the same device fails on
Windows, so push-to-talk records through the wake listener's existing stream (`begin_ptt` /
`end_ptt` append frames the microphone thread is already reading). That required a real change to
`wake.py` beyond the capture methods: once the microphone is open for push-to-talk, ordinary
speech must **not** still wake Jarvis, or turning the wake word off would not turn it off. A
`wake_word_on` flag now gates both the wake-model trigger and the speech path. The setting is kept
separate from "is the microphone running" precisely because those are now two different questions.

**`ptt_keys` is deliberately not `wake_keys`.** They look alike and mean opposite things: `wake_keys`
presses a shortcut once to *start* a dictation app and again to *stop* it; `ptt_keys` must be held
down. Reusing one setting for both would have made the same field mean two things depending on
which feature read it.

**What is not proved.** Nobody has held the key. The poller reads a real keyboard; the tests stop
at the state machine. Windows CI cannot press a key either, so this stays `unit-tested` until a
person holds ctrl+space, speaks, lets go, and watches the utterance arrive. The HUD field exists
and the type is checked, but the end-to-end path through a physical chord is unverified.

**Evidence.** `uv run pytest -q` → **1312 passed, 23 skipped, 0 failed** (was 1292; +20 from
`tests/dracula/test_ptt.py`). `ruff check src tests scripts` → clean. `npx tsc --noEmit` and
`npm run build` → clean, `index.js` 364.44 kB.

### T7.2 — the tooling, and the thing tooling cannot do, 2026-12-03

**What T7.2 actually asks for.** "At least 100 commands per language (English and Hindi first),
2 speakers, quiet and noisy, with labels. Get consent from every speaker. Store encrypted."

Three of those six clauses are code, and they are done. Three are not code: two people, a quiet
room and a noisy one. This section separates them rather than reporting the task as complete.

**Built, and tested.**

| Piece | What it does |
|---|---|
| `eval/prompts.yaml` | 102 English + 110 Hindi prompts, each naming the tool it should produce |
| `eval/prompts.py` | Loads the script and **verifies every prompt against the live packs** |
| `eval/audio.py` | Fernet (AES-CBC + HMAC) at rest; key in the OS credential store; **no plaintext path** |
| `scripts/record_corpus.py` | The sitting: prompts, `--condition`, `--redo`, `--status`, `--consent` |
| `corpus.py` | `speaker` + `condition` on recorded clips, `recorded.yaml` merged, **consent enforced** |
| `docs/T7.2-recording.md` | The procedure, written for whoever runs it |

**The prompt check is the interesting part, and it is not defensive coding.** `prompts.load()`
runs every prompt through `nlu.match()` and refuses the file if any line does not reach the tool
it names. That exists because T7.4 measured the failure it prevents: `medium` heard
`volume kam karo` correctly as `वाल्यूम कम करो` — every word right, in Devanagari — and the pack
carried only the Latin form, so a perfect transcription scored "no intent matched". A recording
session built on prompts the packs cannot match would spend an hour of a volunteer's time
collecting audio that could never score well, and the report would blame the recogniser.

It found real mistakes immediately: my first list had 5 invented lines (`"how much battery is
left"`, `"संगीत शुरू करो"`, `"बैटरी स्टेटस"` and two more) that matched no pack pattern at all.
They were replaced with slot-value variants of patterns that exist, not by widening the packs to
suit the corpus — widening the packs would have made the corpus pass and the product bigger.

**Why encryption is a hard requirement here rather than a nicety.** A voice recording is a
biometric: it identifies a person, it cannot be rotated the way a password can, and `eval/` is one
`git add -A` from being published. `audio.py` has no fallback to plaintext — if the key cannot be
read, the write fails. The test suite proves the four properties that matter: a round trip is
lossless, the key is not silently rotated between writes, ciphertext does not contain the
plaintext, and a file encrypted under a different key **fails loudly** instead of decoding to
noise that would make WER look bad for a reason that is not speech.

**Why consent is a hard failure rather than a warning.** The work order says "get consent from
every speaker". A warning is read once and forgotten, and the audio cannot be un-recorded. So a
recorded clip whose speaker has no entry in `eval/consent.yaml` makes `corpus.load()` raise,
naming the speaker. Three existing test fixtures created `recorded` clips with no speaker and
started failing — which is the gate working, and they were corrected rather than the gate relaxed.

**What is still missing, stated plainly.** There are **no recordings**. `--status` says so:

```
recording script: 212 prompts, 2 speakers required, conditions ['quiet', 'noisy']
en: 102 prompts   quiet: no speakers   noisy: no speakers
hi: 110 prompts   quiet: no speakers   noisy: no speakers
2 more speaker(s) with consent are still needed (have none).
```

So T7.2 is `in progress`, not `verified`. The corpus is still synthetic, every accuracy figure in
this file is still a floor, and the honest next step is the one in `docs/T7.2-recording.md`: sit
down with two people and run the recorder.

**Evidence.** `uv run pytest -q` → **1292 passed, 23 skipped, 0 failed** (was 1278; +14 new).
`ruff check src tests scripts` → clean. `scripts/record_corpus.py --status` runs.

## Stage 8 — Self-learning and accessibility (plan M11)

| Task | State | Evidence | Windows | Linux |
|---|---|---|---|---|
| T8.1 Learned items with approval states | **verified** | `src/jarvis/dracula/learning.py` (`LearnedStore` propose/approve/reject/forget/export, `protected_hashes`, `assert_learning_path_safe` blocking `src/`). `test_t81_learned_items_approval_and_policy_hash_integrity` verifies SHA-256 policy/contract files remain unchanged. | **passed** | not run |
| T8.2 Macros with inherited risk | **verified** | `src/jarvis/dracula/macros.py` (`Macro`, `MacroStep`, `macro_risk`, `run_macro`). Inherits max Tier/Risk across steps, requires `approved=True`, re-asks confirmation, and enforces `TaskContract` per step. `test_t82_macros_inherit_highest_risk_and_reask`. | **passed** | not run |
| T8.3 Numbered overlay | **verified** | `src/jarvis/dracula/accessibility/overlay.py` (`NumberedOverlay`, `parse_overlay_command`). Builds 1..N refs from `ui_snapshot` and browser `snapshot`, skips disabled/password controls, parses English/Hindi click commands. `test_t83_numbered_overlay_across_5_apps_and_browser`. | **passed** | not run |
| T8.4 Dictation and reading aloud | **verified** | `src/jarvis/dracula/accessibility/dictation_read.py` (`SystemDictation`, `apply_spoken_punctuation`, `read_aloud`, `extract_readable_text`). Spoken punctuation, Devanagari clipboard paste restoring original clipboard, `"delete last sentence"`, `"select that"`, and password-skipping `read_aloud`. `test_t84_dictation_in_3_apps_and_read_aloud_skips_passwords`. | **passed** | not run |
| T8.5 Drafted skills needing approval | **verified** | `src/jarvis/dracula/draft_skills.py` (`draft_skill`, `approve_skill`, `load_approved_skills`). Drafted skills are marked `unsigned` and `approved: false`; unapproved drafts cannot load. `test_t85_drafted_skills_require_explicit_approval`. Full suite: **1831 passed, 24 skipped**; ruff clean. | **passed** | not run |

## Stage 9 — LLM path hardening (plan M8)

| Task | State | Evidence | Windows | Linux |
|---|---|---|---|---|
| T9.1 Contract built by code, never by the model | **verified** | `src/jarvis/orchestrator.py` builds `TaskContract` strictly via `build_contract(user_message)` from the user utterance and `tests/dracula/test_stage9_llm_hardening.py::test_t91_contract_built_by_code_only_not_widened_by_model_or_tool` proves tool output / model argument attempts cannot widen `allowed_effects` or invoke unallowed tools. | **passed** | not run |
| T9.2 Constitution, cost/step/time caps | **verified** | `src/jarvis/dracula/caps.py` (`CONSTITUTION_RULES`, `RunBudget`), `src/jarvis/config.py` (`max_tokens=16384`, `max_wall_s=45.0`), `src/jarvis/orchestrator.py` (constituted `SYSTEM_PROMPT`, per-run step/token/wall-clock enforcement). Tested in `test_t92_constitution_in_prompt_and_budget_caps_enforced`. | **passed** | not run |
| T9.3 Injection suite extended to extension snapshots | **verified** | `src/jarvis/dracula/injection.py` (`scan_extension_snapshot` scanning extension `elements`, `fields`, `text`, `title`, `url`; `_TOOL_CHANNEL` expanded with `extension_snapshot`, `extension_read_field`, `extension_find`). Verified across 15+ adversarial payloads in `test_t93_injection_suite_covers_extension_snapshots`. | **passed** | not run |
| T9.4 LLM off loses no rule command | **verified** | `src/jarvis/tools/registry.py` (`window_focus: _N`) + `src/jarvis/dracula/effects.py` (`navigate` patterns for `focus`/`switch`/`स्विच`/`पर जाओ`/`पर आओ`). Verified across every English & Hindi golden rule command in `test_t94_llm_off_loses_no_rule_command` with LLM disabled. Full suite: **1836 passed, 24 skipped**; ruff clean. | **passed** | not run |

## Stage 10 — Hardening, trim, release (plan M12, M13)

| Task | State | Evidence | Windows | Linux |
|---|---|---|---|---|
| T10.1 Sandbox for drafted and user skills | **verified** | `src/jarvis/dracula/sandbox.py` (`run_sandboxed_skill` with `python -I`, stripped env, POSIX `RLIMIT_AS`/`RLIMIT_CPU`/`RLIMIT_NOFILE`, wall timeout + process-tree kill) & `execute_approved_skill` in `draft_skills.py`. `test_t101_sandbox_kills_runaway_skill_and_blocks_unapproved` verifies runaway skill kill, unapproved refusal, and `JARVIS_KEY_*` isolation. | **passed** | not run |
| T10.2 Dependency trim | **verified** | Moved `openwakeword`, `easyocr`, `nvidia-riva-client`, and `python-telegram-bot` to `[project.optional-dependencies]` (`wake`, `ocr`, `cloud-speech`, `telegram`, `all`) and added direct `cryptography>=43.0` dependency in `pyproject.toml`. Measured `.venv/Lib/site-packages`: `1322.7 MB` before trim (`torch` `457 MB`, `cv2` `125 MB`, `scipy` `93 MB`, `easyocr` `14 MB`, `openwakeword` `0 MB` — ~`689 MB` optional); `import jarvis, jarvis.dracula`: `247.5 ms` before -> `300.6 ms` after; `uv pip compile pyproject.toml --python-platform x86_64-unknown-linux-gnu --python-version 3.12` resolves core cleanly (`267` output lines, unblocking Linux `uv sync`). Full suite: **1841 passed, 24 skipped**. | **passed** | `uv pip compile` passed |
| T10.3 Field-level encryption for learned data | **verified** | `src/jarvis/dracula/learning.py` encrypts `key` and `value` fields at rest using `Fernet` with `learning_key` stored in the OS keyring (`secrets.get_key`/`set_key`, no plaintext fallback). `test_t103_learned_store_encrypts_fields_on_disk` inspects raw SQLite file bytes and verifies zero plaintext, wrong-key failure, and broken-keyring refusal. | **passed** | not run |
| T10.4 Fuzz tests on contract builder and policy | **verified** | Fixed `policy.canonical` Windows `WinError 1113` crash caught by fuzzing arbitrary RTL/Devanagari paths; `test_t104_fuzz_contract_builder_and_policy` executes 300 seeded Unicode/control/injection iterations across `build_contract`, `gate.check`, `normalise_web_url`, `classify_shell`, `shell_refusal`, `canonical`, `is_sensitive_path`, and `is_system_path`. | **passed** | not run |
| T10.5 Installers, signing, clean uninstall | **unit-tested only** | `packaging/{windows.spec,linux.spec,build_windows.ps1,build_linux.sh}`, `scripts/uninstall.py` (`--dry-run` / `--purge-keys`), and `docs/INSTALL.md` written and unit-tested in `test_t105_packaging_docs_and_clean_uninstall`. Clean install on fresh Windows and Ubuntu VMs remains manual (**unavailable** here). | **unit-tested** | not run |
| T10.6 Rename package `jarvis` to `dracula` | **verified** | Mechanical commit `0d9fede` moved `src/jarvis` -> `src/dracula`, renamed package & entrypoint in `pyproject.toml` (`name = "dracula"`, `dracula = "dracula.__main__:main"`), updated CI workflows, packaging specs, scripts, and 99 files. `uv run dracula --doctor` (`16 passed, 1 warning`), `ruff`, and full suite (`1841 passed, 24 skipped` immediately after `T10.6`; `1867 passed, 24 skipped` after `T10.8`) pass. | **passed** | not run |
| T10.7 Security checklist, licence review, status audit | **verified** | Audited all 10 invariants (`docs/SECURITY_CHECKLIST.md`) and verified installed `License-Expression` + `dist-info/licenses/LICENSE` files for `playwright`, `pydantic`, `fastapi`, `sounddevice`, `send2trash`, `keyring`, and `cryptography` in `THIRD_PARTY_NOTICES.md`. Honest `STATUS.md` audit keeps unrun human/Linux/VM checks marked `unit-tested` / `unavailable`. | **passed** | not run |
| T10.8 Skill expansion | **verified** | Expanded `OFFERED` (`ADDED_AFTER_APPENDIX_A` in `test_allowlist.py`) with 8 reviewed §7.2 tools (`brightness_get`, `clip_capture`, `timer_set`, `timer_list`, `note_add`, `note_list`, `weather_get`, `git_status`), added `skills/{brightness,screenshot,timers,notes,weather,git_status}/{manifest.json,SKILL.md}`, `src/dracula/dracula/skill_verify.py`, 3+ English & Hindi NLU templates in `packs/{en,hi}.yaml` + `effects.py`. `tests/dracula/test_stage10_skill_expansion.py` verifies manifests, EN/HI routing, contract gate, verifiers, and Windows/Linux mocked tool branches. Full suite: **1867 passed, 24 skipped**; HUD **24 passed** + Vite build clean; Ruff clean; `dracula --doctor` **16 passed, 1 warning** (`38` offered, `232` registered). | **passed** | not run (Linux branch unit-tested) |

## Blocked

1. **Resolved in T10.2 for core installs:** moving `openwakeword` to optional extra `wake` (`pyproject.toml`) allows `uv pip compile ... --python-platform x86_64-unknown-linux-gnu` to resolve core cleanly without `tflite-runtime`. Adding `[project.optional-dependencies] wake` remains Windows/macOS-only until an ONNX-only wake path replaces `openwakeword`.

## Open questions

1. **Upstream licence (DEC-002).** JARVIS has no `LICENSE` file; its README claims MIT. Until that is resolved Dracula is for personal use only and is not redistributed.

2. **The upstream issue in T0.3 cannot be filed from here.** Filing it needs a browser session signed in to a GitHub account; this agent has no credentials and does not create accounts. **Action for you:** open an issue on `ankitjha67/JARVIS` asking the author to add an MIT `LICENSE` file with a copyright line, then paste the link here and it goes into the T0.3 row. T0.3 stays `in progress` until then; nothing else in Stage 0 is blocked by it.

3. **`PySide6` and `rapidfuzz` are named by the plan but absent from the environment.** Both are recorded in `THIRD_PARTY_NOTICES.md` §3. Neither blocks Stage 0. They become decisions (with a DEC entry) at T4.2 and T2.3/T9.1 respectively.

4. **Linux cannot be measured on this machine.** The T0.2 Linux half is `unavailable`, not passing. It will first be produced by the `ubuntu-latest` runner added in T0.6.

## Verified facts about libraries (what the installed version really does)

Each row came from running `scripts/licence_audit.py` (output saved as `docs/baseline/licence-audit.txt`) or from a command named in the row. Nothing here is from memory.

| Fact | Value | How it was proved |
|---|---|---|
| Python actually used | **3.12.14** | `uv run jarvis --doctor` → `Windows 11 (10.0.26300), AMD64, Python 3.12.14` |
| `edge-tts` is **LGPL-3.0**, not GPL | 7.3.1, classifier `GNU Lesser General Public License v3 (LGPLv3)` | `scripts/licence_audit.py` |
| `python-telegram-bot` licence | 22.8, LGPL-3.0 (classifier) | `scripts/licence_audit.py` |
| `openwakeword` licence | 0.6.0, Apache-2.0 (classifier) | `scripts/licence_audit.py` |
| `faster-whisper` | 1.2.1, MIT — **newer than the 1.1 floor in `pyproject.toml`** | `scripts/licence_audit.py` |
| `onnxruntime` | 1.32.0, MIT | `scripts/licence_audit.py` |
| `easyocr` | 1.7.2, Apache-2.0 | `scripts/licence_audit.py` |
| `nvidia-riva-client` | 2.28.0, MIT | `scripts/licence_audit.py` |
| `pywebview` | 6.2.1, BSD-3-Clause | `scripts/licence_audit.py`, and `doctor` |
| **`PySide6` is not installed** | absent | `scripts/licence_audit.py` → package metadata not found. The orb (Stage 4) has no Qt dependency in the environment yet. |
| **`rapidfuzz` is not installed** | absent | `scripts/licence_audit.py` → `NOT INSTALLED`. SPEC §30 names it; no code imports it. |
| Six formerly metadata-silent packages + `cryptography` | `playwright` (`Apache-2.0`), `pydantic` (`MIT`), `fastapi` (`MIT`), `sounddevice` (`MIT`), `send2trash` (`BSD-3-Clause`), `keyring` (`MIT`), `cryptography` (`Apache-2.0 OR BSD-3-Clause`) | Confirmed via `importlib.metadata.distribution(...).locate_file(...)` (`dist-info/licenses/LICENSE`) and `License-Expression` at T10.7 |
| Tool count at baseline | **231** | `uv run jarvis --doctor` → `Tools 231 tools registered` |
| `mss.mss` is deprecated in the installed version | 10.2.0 | pytest warning pointing at `src/jarvis/vision.py:32` |
| **PyAV is 19.0.2, and faster-whisper 1.2.1 does not work with it** | `av.open(..., metadata_errors="ignore")` → `TypeError: open() got an unexpected keyword argument 'metadata_errors'` | Reproduced at T2.5 by calling `faster_whisper.audio.decode_audio`; the fix was a PyAV-native decode in `dracula/eval/harness.py`. Upstream incompatibility, not a project bug. |
| Whisper `base` on Hindi returns **Arabic script**, reporting `language='hi'` | "गाना चलाओ" → `دانا چلاو` | `base` with `language='hi'`, measured at T2.5. Correct words, wrong script. |
| Whisper `small` on Hindi returns Devanagari, still with errors on this audio | "क्रोम खोलो" → `क्रों खोलो`; "गाना चलाओ" → `दाना चलाव` | `small` with `language='hi'`, measured at T2.5. |
| Whisper `small` on Hinglish **transliterates into Devanagari** | "volume kam karo" → `वोलिम कम करो` | `small` with `language='hi'`, measured at T2.5. This is why T2.3's Latin pack patterns cannot match a Hindi-forced transcription. |
| Whisper `base.en` on English (synthetic, Indian-accent TTS) | 0.0% WER over 4 clips | `eval/report.txt` at T2.5. Floor, not an accuracy estimate. |
