# Dracula Pure-Rust + Tauri v2 + React (`pnpm`) Migration Plan

Status: **Phases 1–6 + Rust ↔ Python JSONL tool bridge + compiled Tauri v2 native desktop `.exe` (`rust/src-tauri/`) complete on `rust-migration`** (`DEC-025`; Phase 1 `b521a76`, Phase 2 `7a80a44`, Phase 3 `c77c195`, Phase 4 `90851b8`, Phase 5 `48298be`, Phase 6 `0f299a3`, Bridge `33f6a8e`). All `68` offered Python tools run behind Rust's `ContractGate`, `policy::decide`, approval cards, and HMAC audit log (`rust_tools: 9`, `python_bridge_tools: 68`, `tools_offered: 70`). Build `dracula-desktop.exe` with `cargo +stable build --manifest-path rust/src-tauri/Cargo.toml` (requires `rustc >= 1.92`).  
Legacy Python codebase (`src/dracula/`, 211 files / 44,543 lines) is **retained untouched as legacy code** while each subsystem is rebuilt in pure Rust (`rust/`) with zero stubs pretending to succeed.

## Target Architecture

| Layer | Technology | Location |
|---|---|---|
| Frontend HUD | Node.js (`pnpm@9.6.0`), React 19, TypeScript, Vite, Zustand, Vitest (existing) | `ui/` |
| Desktop shell | Tauri v2 (WebView2 on Windows, WebKitGTK on Linux) | `rust/src-tauri/` |
| Security, store, contracts, protocol, kernels | Pure Rust (`dracula-core`) | `rust/crates/dracula-core/` |
| HTTP/WS gateway & telemetry daemon | Pure Rust `axum` + `tokio` + `sysinfo` (`127.0.0.1:47821`) | `rust/crates/dracula-server/` |
| Language packs & browser extension | YAML & Chrome MV3 JS (reused verbatim) | `packs/`, `extension/` |
| Legacy runtime (reference until parity) | Python 3.12 / FastAPI / pywebview | `src/dracula/` |

## Migration Phases

| Phase | Scope | Replaces (legacy Python) | Exit Gate |
|---|---|---|---|
| **1 (this commit)** | Workspace, `dracula-core` (Unicode `text`, `effects`, `contract`, `gate`, `policy`, HMAC-SHA256 `audit`, `rusqlite` `store` with `user_version=2`, wire `protocol` v1, pure-Rust border/premul/VAD kernels), `dracula-server` (`axum` `/api/health`, token-authed `/ws`, live `sysinfo` telemetry, SQLite settings/audit/conversations, SPA `ui/dist`), `rust/src-tauri` Tauri v2 config | `core/text.py`, `core/effects.py`, `core/contract.py`, `core/gate.py`, `policy.py`, `audit_chain.py`, `store.py`, `protocol.py`, `telemetry.py`, skeleton of `gateway.py` | `cargo test --workspace`, `cargo check` on `src-tauri`, `ui` build/tests, cross-language parity checks |
| **2** | Providers (`reqwest` SSE for Gemini native, OpenAI-compatible, Anthropic), OS keyring (`keyring` crate) + encrypted vault (`aes-gcm`), `CircuitBreaker`, `ModelLadder`, `packs/*.yaml` loader & NLU fast path, `Orchestrator` loop with 5-step gated progress | `providers/*`, `model_ladder.py`, `secrets.py`, `core/nlu.py`, `fast_path.py`, `orchestrator.py` | Live Gemini SSE + tool-call integration test; parity tests for EN/HI/MR/BHO packs |
| **3** | Pure-Rust tools & allowlist (`68` tools), SSRF `net_guard` (DNS + IP pinning + redirects), `OutcomeVerifier`, unified SQLite `TimerManager`, Chrome MV3 native messaging host | `tools/*`, `core/net_guard.py`, `outcome_verify.py`, `timers.py`, `scheduler.py`, `extension` host bridge | Allowlist, SSRF, taint, and per-OS tool tests (Windows + Linux Xvfb) |
| **4** | Native Rust overlays: Win32 layered orb & rotating shooting-star border (`windows-rs`), Linux X11/GTK/LayerShell (`x11rb` / GTK), global hotkeys (`Ctrl+Alt+J`, `Ctrl+Alt+BackSpace` kill switch <= 200 ms), system tray (`tray-icon`) | `core/orb/*`, `hotkeys.py`, `tray.py`, `host/*` | Win32 layered alpha & Z-order tests; live visual check `H1`/`H2` |
| **5** | Pure-Rust audio & voice: `cpal` mic capture, two-stage `dracula-core` VAD + bounded cloud Gemini STT/TTS (optional `whisper-rs` offline backend), barge-in kill switch | `core/vad.py`, `speech.py`, `wake.py`, `core/voice_child.py` | EN/HI eval sweep matching `docs/eval_voice.md` |
| **6** | Full Tauri v2 desktop integration, supervisor/self-heal/diagnostics (`--doctor`), Windows NSIS/MSI & Linux AppImage/deb packaging, CI matrix switching default binary to Rust | `supervisor.py`, `selfheal.py`, `doctor.py`, `__main__.py`, `packaging/*.spec` | Clean VM install/uninstall on Windows & Ubuntu; all safety gates green |
| **Optional Go** | Reserved **only** if a specific external protocol/CLI daemon clearly warrants Go (none required in Phases 1–2) | — | Recorded in `docs/DECISIONS.md` before adding Go |

## Parity & Safety Rules (unchanged from `AGENTS.md`)

- Task Contract gate fails closed on expiry, empty effects, `ALWAYS_CONFIRM` (`auth_grant`, `send_external`, `delete`, `install`, `spend`, `disrupt`), and undeclared restricted tools (`files_write`, `shell_run`, `process_kill`).
- Server binds **only** to `127.0.0.1` and enforces per-launch token auth (`4401` on invalid/missing token).
- Append-only SQLite `audit` table uses the exact same canonical JSON + HMAC-SHA256 chaining as `src/dracula/audit_chain.py` so existing `data/dracula.db` databases verify across Python and Rust.
- Unmigrated actions in `dracula-server` return explicit `notice`/`error` messages — never fake success.
