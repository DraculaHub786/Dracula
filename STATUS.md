# Status

Next action: Run live Windows manual checks `M1`–`M10` & `H1`–`H9` (`STATUS.md`), then push to `origin/dracula`.

## At-a-Glance Truth Ledger

- **Platform target:** Windows 10/11 (primary, verified locally), Linux X11 (unit-tested + CI Xvfb; VM E2E in R7/H2), Linux Wayland (degraded: CLI `push-to-talk` / `kill`, optional `GtkLayerShell` or `tray_fallback` on GNOME), macOS (inherited, non-gating per `DEC-009`).
- **Tools & Contracts:** `52` allowlisted tools (`239` registered on Windows, `238` on Linux/macOS; `night_light_toggle` Win32-only), strict `TaskContract` gate, single-turn arg repair, fail-closed post-action verifiers, unified SQLite `TimerManager` (`D-06`), SSRF-hardened `net_guard` (`R0.1`).
- **Voice & NLU:** Default wake uses two-stage `VoiceActivityDetector` (`core/vad.py`) + bounded <= 2 s `"Dracula"` STT verification (`DEC-023`; `hey_jarvis` removed from default downloads); live Gemini `gemini-flash-lite-latest` synthetic eval hits **0.0% EN WER (100% intent)** and **35.7% HI WER (100% intent)** (`docs/eval_voice.md`). Real human room audio (`T7.2`), 2h false-wake `dracula.onnx` gate (`T7.3`), and `mr`/`bho` native review (`T2.6`) remain **human-gated**.
- **Orb & UI:** Pure Pillow 4× analytic orb (`DEC-018`) matching `design/orb/png/*@112.png` within `<= 2%` premultiplied RGBA error; Win32 uses native `Win32LayeredOverlay` (`WS_EX_LAYERED` + `UpdateLayeredWindow` per-pixel alpha, replacing `#00ff00` pywebview colour-key) verified on live Windows 11 (`0` green pixels) alongside supervised HUD/Tray/shutdown wiring; Linux uses GTK3 ARGB + `input_shape_combine_region` + optional `GtkLayerShell` overlay (`tray_fallback` on GNOME). Visual eye checks (`H1`, `H2`) remain **human-gated**.

## Remaining Work Progress (`R0`–`R9`)

| Task | Scope | State | Evidence | Windows | Linux |
|---|---|---|---|---|---|
| R0.1 | `web_fetch` & URL SSRF guard (`core/net_guard.py`: DNS validation, non-canonical IPv4/NAT64/IPv6, IP pinning, hop-by-hop redirects) | **passed** | `tests/dracula/test_ssrf_r01.py` (`19 passed`) against local `ThreadingHTTPServer` (`hits == []`) + fake DNS/rebind; `docs/TOOLS.md` & `docs/SECURITY_CHECKLIST.md` updated | passed | unit-tested (CI on push) |
| R1.1 | Supervisor default launch path (`__main__.py`, `supervisor.py`, `--direct` debug) | **passed** | `tests/dracula/test_r1_supervision.py` (`supervisor -> core` + `/api/health` 200) | passed | unit-tested (CI on push) |
| R1.2 | Per-child `exit_policy`, `EXIT_UNAVAILABLE=78`, recoverable safe mode & `/api/health` | **passed** | `tests/dracula/test_r1_supervision.py` (clean `0`/`78` exits, auto-recover timer, `exit-safe-mode` flag/API) | passed | unit-tested (CI on push) |
| R1.3 | Supervised `orb` (error when core down) & real `core/voice_child.py` (`DRACULA_VOICE_EXTERNAL`) | **passed** | `test_r1_supervision.py` + `tests/chaos/test_chaos_suite.py` (`test_chaos_b` kills real `dracula voice` child) | passed | unit-tested (CI on push) |
| R1.4 | All `create_task` & `ensure_future` routed through `core/task_supervisor.py` | **passed** | `test_phase_c2.py::test_c24_no_bare_create_task_outside_supervisor` (`0` violations) | passed | unit-tested (CI on push) |
| R1.5 | `pytest-randomly` dev dep (`DEC-022`), `Hub.stop()` + `conftest.py` isolation & 5-seed CI | **passed** | `uv run --locked pytest -q -rs --deselect tests/test_macos_desktop.py --randomly-seed=1` (`2037 passed`) + 5 seeds (`1,3,7,42,99`) | passed | unit-tested (CI on push) |
| R1.6 | Keyringless `vault.enc` fallback for audit MAC key/head & `doctor` `_audit_chain` warning | **passed** | `test_r1_supervision.py` + `test_audit_chain.py` + `test_host.py` | passed | unit-tested (CI on push) |
| R1.7 | 60-min soak & fault-injection runner (`scripts/soak.py`, human-gated `H6`) | **human-gated (script ready)** | `scripts/soak.py --duration-s 5 --kill-interval-s 2` (`ok: true`, `rss_growth_pct: 0.0`, `audit_intact: true`) | 5s smoke passed (60m H6 open) | H6 open |
| R2.1 | Linux GTK3 ARGB + `input_shape_combine_region` / LayerShell overlay (`core/orb/linux_overlay.py`, `window.py`, `child.py`, `doctor.py`) | **passed (mocked GTK on Win32; real GTK on Linux Xvfb)** | `tests/dracula/test_r2_orb.py` + orb suites (`204 passed, 4 skipped`) | unit-tested (mocked GTK) | CI GTK3/Xvfb + H2 open |
| R2.2 | Orb design fidelity (`render.py`), `voice_child` -> `/ws/voice` level forwarding & `<= 2%` golden tests | **passed** | `tests/dracula/test_r2_orb.py` (`270 passed, 1 skipped`: all 9 `@112` sprites & `appear_0..7`/`error_0..7` `<= 2%`, live `/ws/voice` forwarding) | passed | CI on push |
| R2.3 | Visual orb selftest CLI (`--orb-selftest`, `core/orb/selftest.py`) & Win32 `UpdateLayeredWindow` | **passed (script + Win32 layered; H1 human open)** | `uv run --no-sync dracula --orb-selftest` (`win32_layered` all 9 states `True`, PNGs + `report.json`) | passed (H1 human open) | CI on push |
| R2.4 | Tray `win_icon_path()` (`design/app_icon/dracula.ico`), `shell.py`, `build_linux.sh` `dracula_icon_256.png` & icon parity | **passed** | `tests/dracula/test_r2_orb.py` + `test_phase_c4.py` (`49 passed, 1 skipped`) | passed | CI on push |
| R3.1 | Remove `hey_jarvis` default download/load (`wake.py`, `DEC-023`); default two-stage VAD + "Dracula" STT (`dracula.onnx` gated by `T7.3`) | **passed (code + DEC-023; `T7.3` human-gated)** | `test_wake_model_gate.py`, `test_wake_unicode.py`, `test_phase_c5.py`, `test_capabilities.py` (`100 passed, 6 skipped`) | passed (`dracula.onnx` H5 open) | CI on push |
| R3.2 | Live Gemini STT benchmark (`scripts/model_sweep.py --backend api --engine gemini`, `models.yaml` live `gemini-flash-lite-latest`, `packs/hi.yaml` Hinglish -> `docs/eval_voice.md`) | **passed (live Gemini synthetic corpus)** | `en`: **0.0% WER / 100% intent (4/4)**; `hi`: **35.7% WER / 100% intent (6/6)**; `479 passed, 2 skipped`, Ruff clean | passed (live Gemini) | CI mocked tests |
| R3.3 | Real-recording gates (`T7.2` room audio, `T7.3` 2h false-wake, `T2.6` native `mr`/`bho` review — `H4`/`H5`) | **human-gated** | Synthetic corpus never substitutes for real human room audio or native-speaker review | human-gated | human-gated |
| R4.1 | `scripts/gen_readme_counts.py` + generated markers in `README.md`/`docs/TOOLS.md` & cross-OS `test_phase_c9.py` | **passed** | `gen_readme_counts.py --check` (`50 offered / 237 Win, 236 POSIX`), `test_phase_c9.py` | passed | CI on push |
| R4.2 | CI workflow (`python3-gi-cairo`, `gen_readme_counts --check`, `systemd-analyze verify`, `npm`/`pip` audit) | **passed (YAML + local checks)** | `.github/workflows/ci.yml` validated via `yaml.safe_load` (`17` steps) | passed (local checks) | CI on push |
| R4.3 | Android `com.dracula.app` (`DraculaClient.kt`, `Theme.Dracula`, `check_no_jarvis.py --strict` expanded) | **passed (`check_no_jarvis`; Gradle build `unavailable`)** | `check_no_jarvis.py --strict` (`0` non-shim hits across `src`, `ui/src`, `scripts`, `android`); Android SDK absent | `check_no_jarvis` passed; SDK `unavailable` | CI checks `check_no_jarvis` |
| R4.4 | `THIRD_PARTY_NOTICES.md` (`OpenJarvis` provenance + Dracula brand replacement) | **passed** | `scripts/licence_audit.py --check` clean | passed | CI on push |
| R4.5 | Superseded plan/baseline doc cleanup & concise `STATUS.md` | **passed** | Superseded plan/archive/baseline files removed via `git rm`; `STATUS.md` trimmed | passed | CI on push |
| R5.1 | Live provider matrix (`GeminiNativeProvider` live `27` models, SSE + `system_status` tool call in `1.35s`; `OpenAI`/`Anthropic`/`Groq`/`Nvidia`/`OpenRouter` **human-gated H9** — no keys configured) | **passed (Gemini); others H9** | Live `gemini-flash-lite-latest` `list_models` (`27`) + `stream` tool call (`stop=tool_use`, `tokens=42+10`) | passed (Gemini); H9 others | CI mocked tests |
| R5.2 | Live local `Ollama` / `LM Studio` / `dracula-local` probe (`127.0.0.1:11434/1234/8080`) | **unavailable (no local daemon)** | Live HTTP probe returned `ConnectTimeout` on `11434`, `1234`, `8080` (`offline`); `dracula-local` contract tested with local fake | unavailable | unavailable |
| R5.3 | `privacy_mode="local"` blocks all non-loopback sockets/HTTP (`Router`, `speech` STT/TTS/`edge_tts`, hardened fallback guard in `speech.py:585`) | **passed** | `tests/dracula/test_r5_r9.py::test_r53_privacy_local_makes_zero_non_loopback_outbound_connections` (`outbound_targets == []`) | passed | CI on push |
| R5.4 | Daily token cap enforcement (`Router` stops further cloud calls with `kind="budget"`) | **passed** | `tests/dracula/test_r5_r9.py::test_r54_daily_token_cap_stops_subsequent_calls_deterministically` (`call_count == 1`, `exceeded == True`) | passed | CI on push |
| R5.5 | `docs/LOCAL_MODEL.md` explicit acceptance bar (`>= 80%` EN task success, `< 5.0 s` tool-call target, 7B–14B quantization limits) | **passed** | `tests/dracula/test_r5_r9.py::test_r55_local_model_doc_states_latency_accuracy_and_limits` | passed | CI on push |
| R6.1 | Complete 237/236 tool audit verification (`docs/TOOLS.md`: `50` offered, `3` restricted, `7` excluded CDP, `177`/`176` dormant unresolvable) | **passed** | `tests/dracula/test_r5_r9.py::test_r61_every_dormant_tool_is_unresolvable_and_documented` (`0` missing, all dormant unresolvable) | passed | CI on push |
| R6.2 | Real Chrome + Google/Kimi interactive handoff + prompt dictation (`T5.5`–`T5.9` / `H3`) | **human-gated (mock Chromium passed)** | Mock-site Chromium E2E passed (`T5.6`–`T5.8`); real browser login/OTP/CAPTCHA handoff remains `H3` | human-gated | human-gated |
| R6.3 | 5-step gated & verified Orchestrator loop (`(0..4, 5)` progress, Tier 3 approval, `OutcomeVerifier`, hard stop on fail) | **passed** | `tests/dracula/test_r5_r9.py::test_r63_five_step_orchestrator_progress_gate_and_verifier_stop` | passed | CI on push |
| R6.4 | Linux X11 `libX11` hotkey grab/ungrab (`Ctrl+Alt+J` / `BackSpace`) & Wayland honest refusal | **passed (mocked `libX11` on Win32; real X11/Wayland H2 open)** | `tests/dracula/test_r5_r9.py::test_r64_linux_x11_hotkey_bindings_and_wayland_refusal` | unit-tested (mocked X11) | CI Xvfb + H2 open |
| R7 | Clean-room Linux VM X11/Wayland/AppImage & Windows clean-VM installer (`H2`/`H7`; `install_linux.py` temp-dir unit/icon/desktop check passed) | **human-gated (`H2`/`H7`; install script test passed)** | `tests/dracula/test_r5_r9.py::test_r7_linux_installer_creates_unit_desktop_metainfo_and_icons_cleanly` (`systemd` unit + autostart + metainfo + hicolor icons); live Ubuntu X11/Wayland & Windows VM tests remain `H2`/`H7` | install script tested; VM H7 open | CI Xvfb on push; VM H2/H7 open |
| R8 | Human & hardware final gates (`H1`–`H9`: visual orb, live Linux desktop, real Chrome/Kimi handoff, noisy-room audio, 2h `dracula.onnx`, 60m soak, clean VM, optional specialists, remaining API keys) | **human-gated** | All 9 physical/human gates explicitly listed below (`H1`–`H9`); none claimed passed without human execution | human-gated | human-gated |
| R9 | Final full acceptance verification suite (randomized `pytest` `--randomly-seed=1`, Ruff, `check_no_jarvis --strict`, `gen_requirements --check`, `gen_readme_counts --check`, `licence_audit --check`, `security_scan`, HUD tests+build, `dracula --doctor`) | **passed (Windows local; Linux CI on push)** | `2071 passed, 16 skipped, 12 deselected` (`--randomly-seed=1`, `tests/test_macos_desktop.py` deselected per `DEC-009`), HUD `25 passed` + Vite build (`1.11s`), Ruff clean, `check_no_jarvis --strict` (`0` non-shim), `gen_requirements --check`, `gen_readme_counts --check`, `licence_audit --check`, `security_scan`, `dracula --doctor` (`17 passed, 2 warnings, 0 failed`) | passed | CI on push |

## Completion Plan Summary (`C0`–`C9`)

| Phase | Scope | State | Key Verification |
|---|---|---|---|
| C0 | Stabilization, `pyproject.toml`/`uv.lock`, `gen_requirements.py --check`, JSON logging, X11 hotkey validation | **verified** | `test_phase_c0.py`, `gen_requirements.py --check` |
| C1 | Rebrand (`jarvis` → `dracula`), `core/` flatten, `DRACULA_*` env & DB/keyring migration, `#050505`/`#D4142E` HUD | **verified** | `check_no_jarvis.py --strict` (`0` non-shim), `test_phase_c1.py` |
| C2 | Stdlib `supervisor.py`, `TaskSupervisor`, SQLite `user_version=2` + `run_journal`, chaos suite (`a`–`j`), `doctor --bundle` | **verified (60m soak H6 open)** | `test_phase_c2.py`, `tests/chaos/test_chaos_suite.py` |
| C3 | Native Gemini REST/SSE, `providers/models.yaml`, `CircuitBreaker`, `ModelLadder`, `dracula-local`, `vault.enc` fallback | **verified (live Gemini)** | `tests/providers/contract/`, `test_phase_c3.py` |
| C4 | Analytic Pillow orb (`DEC-018`), Win32 layered + Linux GTK3/LayerShell (`R2.1`), `--orb-selftest` (`R2.3`), tray/app icons | **verified (H1/H2 human open)** | `test_phase_c4.py`, `test_r2_orb.py` (`<= 2%` golden sprites) |
| C5 | Two-stage VAD + bounded `Dracula` verification (`DEC-023`), API STT/TTS, <= 200 ms barge-in, live Gemini EN/HI sweep | **verified (T7.2/T7.3/T2.6 human open)** | `test_phase_c5.py`, `docs/eval_voice.md` |
| C6 | Linux X11/Wayland parity, `scripts/install_linux.py` systemd unit, browser HUD fallback, CI Xvfb runner | **unit-tested (H2 VM open)** | `test_phase_c6.py`, `test_linux_stage6.py`, `ci.yml` |
| C7 | Unified SQLite `TimerManager` (`D-06`), SSRF `net_guard` (`R0.1`), `calendar_*`/`email_draft`, verifier stop, 237/236 tool audit | **verified** | `test_phase_c7.py`, `test_ssrf_r01.py`, `docs/TOOLS.md` |
| C8 | `licence_audit.py --check`, `scripts/security_scan.py`, `npm audit --omit=dev`, 320-case fuzz suite | **verified** | `test_phase_c8.py` |
| C9 | 8-step HUD onboarding, `build_linux.sh` AppImage, `scripts/uninstall.py`, `DEC-021`, cross-OS `gen_readme_counts.py` | **verified** | `test_phase_c9.py`, UI Vitest + Vite build |

## Legacy Stages & Specialist Integrations (`T0`–`T10`, `Int-0`–`Int-7`)

- **T0–T10:** Security boundaries (`TaskContract`, hash-chained SQLite audit, sandbox timeouts, encrypted `LearnedStore`, 300-case fuzz, EN/HI NLU packs, Chrome MV3 extension + mock Chromium `LoginHandoff` / `PromptDictation` + site YAML packs) verified locally. `mr.yaml` and `bho.yaml` remain `status: beta` pending native review (`T2.6`).
- **Upgrade Plan (Steps 0–5):** Applied Steps 0–3 & 5 (`voice.speak=True` default, NLU multi-step guard, `youtube_play_query` + `winrt-*` media session check + `yt-dlp`, visible `terminal_run` + temp cleanup, `is_simple_request` chain guard), and built Step 4 Win32 rotating border (`core/orb/border.py`, `core/orb/border_win32.py`, `Orchestrator._execute` + `cancel()`). Automated checks: `test_upgrade_plan.py` + `test_border_win32.py` + `test_allowlist.py` (`49 passed`), full suite ran (`2136 passed, 27 skipped`; `test_r1_supervision.py` `4 passed` on rerun). Live Windows manual checks `M1`–`M10` remain **human-gated**.
- **Specialists (`Int-0`–`Int-7`):** `Browser Use` (`DEC-013`) and Windows `UFO²` (`DEC-014`) run as isolated subprocess workers outside core dependencies when explicitly enabled and installed via `scripts/setup_local_specialists.py`; `01` rejected under AGPL (`DEC-012`).

## Blocked & Human-Gated Checklist (Never Fake-Verified)

| Gate | Requirement | Status |
|---|---|---|
| `T0.3` / `DEC-002` | Upstream `ankitjha67/JARVIS` missing `LICENSE` file (do not redistribute binaries publicly until MIT `LICENSE` upstream or clean-room rewrite) | **blocked (external author)** |
| `H1` / `T4.5` | Human eye inspection of `--orb-selftest`, click-through beneath orb, and live approval card click on Windows 11 | **human-gated** |
| `H2` / `C6` | Clean Ubuntu 24.04 X11 + GNOME/Wayland live desktop test (`dracula --doctor`, orb transparency, tray fallback, `push-to-talk`, HUD) | **human-gated (Linux VM / R7)** |
| `H3` / `T5.5`–`T5.9` | Real Chrome profile pairing, Google/Kimi OAuth consent, password/OTP/CAPTCHA manual handoff | **human-gated** |
| `H4` / `T7.2` + `T2.6` | Physical microphone noisy-room EN/HI recordings + native Marathi/Bhojpuri pack review | **human-gated** |
| `H5` / `T7.3` | Train & verify `dracula.onnx` over >= 2h real background TV/speech audio (`< 1` false trigger / 2h) | **human-gated** |
| `H6` / `R1.7` | Unattended 60-minute soak (`uv run python scripts/soak.py --duration-s 3600`) | **human-gated (5s smoke passed)** |
| `H7` / `T10.5` | Clean Windows VM + Ubuntu VM installer (`build_windows.ps1` / `build_linux.sh`) & clean uninstall test | **human-gated** |
| `H8` | Optional live multi-step E2E with `.venv-browser-use` & `.venv-ufo2` | **human-gated (optional)** |
| `H9` | Pre-release live `OpenAI` / `Anthropic` / `Groq` API checks + `pip-audit` + security sign-off | **human-gated (only Gemini key configured)** |
| `M1`–`M10` | Live Windows upgrade manual checks: typed chat spoken (`M1`), YouTube play (`M2`–`M4`), visible console `terminal_run` (`M5`–`M6`), kill switch during speech (`M7`), rotating red border follow/minimize/click-through/capture-exclude (`M8`–`M10`) | **human-gated** |

## Verified Facts About Libraries

- **`pywebview 6.2.1`:** `transparent=True` alone on Windows leaves the underlying WinForms window opaque; per-pixel alpha requires `WS_EX_LAYERED` + `UpdateLayeredWindow` (`core/orb/layered.py`) or `SetLayeredWindowAttributes` colour key.
- **`Pillow 13.0.0`:** `Image.radial_gradient("L")` maps center=`0`, edge midpoint=`181` (`round(255/sqrt(2))`), corner=`255`; `get_flattened_data()` replaces deprecated `getdata()`.
- **`google-genai` / Gemini REST (`v1beta`):** On 2026-12-14, `gemini-2.5-flash` returned `404` ("no longer available to new users") and `gemini-flash-latest` timed out at `35s` on audio requests; `gemini-flash-lite-latest` (`~1.8s`) and `gemini-3-flash-preview` (`~3.6s`) succeeded live.
- **`mss 10.2.0`:** `mss.mss()` logs `DeprecationWarning` favoring `mss.MSS`.
- **`openwakeword` / `onnx` / `torch`:** Optional/not installed in default `.venv`; `onnxruntime 1.32.0` and `sounddevice 0.5.6` are installed.
