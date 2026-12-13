# Status

Next action: Phase C2 (`C2.1` Process supervision split & `supervisor.py`) — start reading [02_IMPLEMENTATION_PLAN.md](docs/plan/completion/02_IMPLEMENTATION_PLAN.md) Phase C2 and `src/dracula/__main__.py`.

> Historical T0.1–T10.8 detailed notes were moved to [docs/ledger/legacy_stages.md](docs/ledger/legacy_stages.md) during Phase C1.6 so this file stays scannable.

## Completion Plan Progress (`docs/plan/completion/02_IMPLEMENTATION_PLAN.md`)

| Phase | Scope | State | Evidence | Windows | Linux |
|---|---|---|---|---|---|
| C0 | Stabilization, deps, packaging & audit prep (`C0.1`–`C0.10`) | verified (local) | `pyproject.toml` + `uv.lock`, `gen_requirements.py --check`, `check_no_jarvis.py`, JSON logging, X11 hotkey validation, specialist PID isolation (`b0b0bf3`); Windows/macOS CI green on `6a8a0cb`; Linux CI failures (`851c7f1`) set aside until C6 | passed | unit-tested (CI red) |
| C1 | Rebrand (`jarvis` → `dracula`), `core/` flatten & data migration (`C1.1`–`C1.6`) | verified (Windows) | Flattened `src/dracula/core/` (`29ffb5d`), `DRACULA_*` env + `dracula.db`/keyring migration (`c238890`), Dracula SVG/ICO/PNG & `#050505`/`#D4142E` HUD theme, `check_no_jarvis.py --strict` (`0` non-shim hits, `22` shims), archived legacy docs (`docs/archive/`, `docs/ledger/legacy_stages.md`), Python `1895 passed, 12 skipped, 12 deselected`, HUD `25 passed` + Vite build, Ruff clean, `dracula --doctor` `16 passed, 1 warning, 0 failed` | passed | not run |
| C2 | Crash resistance, supervisor, `TaskSupervisor`, SQLite migrations & chaos suite | not started | — | — | — |
| C3 | LLM router hardening, Gemini SDK adapter, circuit breaker, model discovery | not started | — | — | — |
| C4 | Always-on-top Orb (Win32 layered / Linux GTK3), 6 orb states, cards & tray | not started | — | — | — |
| C5 | Voice pipeline replacement (VAD, multilingual wake, API STT/TTS, barge-in) | not started | — | — | — |
| C6 | Linux platform parity, systemd unit, Linux CI runner & real-desktop gate | not started | — | — | — |
| C7 | Safe capabilities, timer unification (`D-06`), dead-tool audit & `docs/TOOLS.md` | not started | — | — | — |
| C8 | Security re-audit, expanded fuzz suite & dead-code sweep | not started | — | — | — |
| C9 | Final polish, onboarding flow, installers & release ledger | not started | — | — | — |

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

Full table preserved in [docs/ledger/legacy_stages.md](docs/ledger/legacy_stages.md).
