# Security & Release Audit Checklist (T10.7 / Phase C8.4)

Audited 2026-12-13 on Windows 11 (`dracula` branch, full test suite + Phase C2–C8 hardening, Ruff clean).

| # | Invariant (`AGENTS.md` §3) | Enforcing Modules | Verification Evidence |
|---|---|---|---|
| 1 | **Task Contract** built from user words, never widened by page/tool/model output | `src/dracula/core/contract.py`, `src/dracula/core/gate.py`, `src/dracula/orchestrator.py` | `test_contract.py`, `test_gate.py`, `test_stage9_llm_hardening.py` (`T9.1`), `test_stage10_hardening.py` (`T10.4` 300-case fuzz), `test_phase_c8.py` |
| 2 | **Credentials** never read/typed/stored/spoken; CAPTCHAs handed over | `src/dracula/secrets.py` (keyring + Fernet `vault.enc` fallback), `src/dracula/core/browser/handoff.py`, `extension/field_guard.js`, `src/dracula/host/_linux.py` | `test_credentials.py`, `test_login_handoff.py`, `test_extension.py`, `test_linux_stage6.py`, `test_phase_c3.py`, `scripts/security_scan.py` |
| 3 | **Sending needs a send word** | `src/dracula/core/contract.py`, `src/dracula/core/effects.py`, `src/dracula/core/browser/dictation.py`, `src/dracula/tools/comms.py` (`email_draft` vs `email_send`) | `test_prompt_dictation.py`, `test_flagship_text.py`, `test_phase_c7.py` |
| 4 | **Always confirm** `auth_grant`, `send_external`, `delete`, `install`, `spend`, plus `Tier.T3` (`calendar_create`) | `src/dracula/core/effects.py` (`ALWAYS_CONFIRM`), `src/dracula/policy.py` (session grants never cover `sensitive=True`) | `test_effects.py`, `test_gate.py`, `test_policy.py`, `test_phase_c7.py` |
| 5 | **Verify, then report** | `src/dracula/outcome_verify.py`, `src/dracula/orchestrator.py` (fail-fast multi-step verifier stop), `src/dracula/core/skill_verify.py` | `test_stage10_skill_expansion.py` (`T10.8`), `test_prompt_dictation.py`, `test_phase_c7.py` |
| 6 | **Assistant never clicks/types into own windows** | `src/dracula/core/self_target.py` | `test_self_target.py` |
| 7 | **Kill switch** stops speech & running actions <= 200 ms | `src/dracula/core/execute.py` (`run_bounded`), `src/dracula/hotkeys.py`, `src/dracula/speech.py`, `src/dracula/wake.py` | `test_taint_and_kill.py`, `test_phase_c2.py`, `test_phase_c5.py`, `test_linux_stage6.py` |
| 8 | **Mic/screen capture visibility; no unsaved raw audio by default** | `src/dracula/core/orb/`, `src/dracula/tray.py` (mic-honest guard), `src/dracula/core/eval/audio.py` | `test_orb_states_reachable.py`, `test_phase_c4.py`, `test_corpus_audio.py` |
| 9 | **No arbitrary JS/shell; SSRF & URL bounds; allowlisted tools & sandboxed workers** | `src/dracula/tools/registry.py` (`50` `OFFERED`, `3` `RESTRICTED`), `src/dracula/tools/web_tools.py` (`validate_public_url`), `src/dracula/policy.py`, `src/dracula/core/sandbox.py`, `src/dracula/core/injection.py` | `test_allowlist.py`, `test_injection.py`, `test_phase_c7.py`, `test_phase_c8.py`, `docs/TOOLS.md` |
| 10 | **Learning & self-repair never edit policy/contract/source; encrypted at rest** | `src/dracula/core/learning.py`, `src/dracula/config.py` (`DEC-017` `advanced.self_repair=false`) | `test_stage8_learning_accessibility.py` (`T8.1`), `test_stage10_hardening.py`, `scripts/security_scan.py` |

## C2–C7 Surface Threat Model Addenda (C8.4)

- **Supervisor & child processes (`supervisor.py`, `core/instance.py`):** Single-instance PID/socket guard avoids TOCTOU collisions; supervisor uses Win32 Job Objects / Linux `PR_SET_PDEATHSIG` and explicit `CrashLoopBreaker` safe mode so crashing workers cannot spin silently. Control IPC binds strictly to `127.0.0.1` on an ephemeral port with token-scoped auth.
- **Isolated orb process (`core/orb/child.py`, `core/orb/layered.py`):** Renders frames via Pillow (`DEC-018`) with zero script eval (`WS_EX_TRANSPARENT` click-through except active 6 px/`Alt` drag or explicit card bounds); subscribes read-only to `/ws` state events over localhost.
- **Crash & diagnostic bundles (`doctor.py --bundle`, `crash.py`):** Runs every text payload, log snippet, and exception summary through `secrets.redact()` before zipping; refuses exporting raw vault files or API keys.
- **Key storage (`secrets.py`):** Prefers OS Credential Vault / SecretService (`keyring`); falls back cleanly to machine-bound Fernet-encrypted `vault.enc` (gitignored, flagged by `doctor._keystore()` warning) when headless/CI lacks a keyring daemon.
- **Model discovery & provider resilience (`providers/gemini_native.py`, `catalog.py`, `router.py`):** Discovers models via provider REST endpoints (`v1beta`) with SSRF/local-only enforcement in `privacy_mode="local"` (`LocalModelProvider`), `allow_fallback=False` once side effects start, circuit breakers, and strict daily token budgets.
- **Read-only web tools & persistence (`web_tools.py`, `timers.py`, `calendar_tools.py`, `comms.py`):** `web_search`/`web_fetch` block loopback/private/link-local IPs & non-HTTP(S) schemes, disallow redirects (`follow_redirects=False`), mark runs `tainted`, and run `Channel.PAGE` prompt-injection detection. `email_draft` writes local drafts only without SMTP (`Tier.T1`), while `email_send` stays send-word-gated (`send_external`) and `calendar_create` requires `Tier.T3` approval on every call.

## Honest Open Operational / Legal Gates

- Upstream repository `ankitjha67/JARVIS` still has no committed `LICENSE` file (`T0.3`, `DEC-002`) — keep for personal use only until an upstream MIT `LICENSE` file is added.
- Live human/hardware/OS gates (`orb_live_check.py`, `T5.5`/`T5.9` live Chrome/Kimi, Stage 6 real Linux desktop, `T7.1`–`T7.3` physical/2h speech recordings, `T10.5` fresh-VM 10-minute install) remain **unverified / unavailable** from an automated Windows-only session.
