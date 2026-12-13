# Security & Release Audit Checklist (T10.7)

Audited 2026-12-12 on Windows 11 (`dracula` branch, full test suite `1867 passed, 24 skipped`, Ruff clean).

| # | Invariant (`AGENTS.md` §3) | Enforcing Modules | Verification Evidence |
|---|---|---|---|
| 1 | **Task Contract** built from user words, never widened by page/tool/model output | `src/dracula/dracula/contract.py`, `src/dracula/dracula/gate.py`, `src/dracula/orchestrator.py` | `test_contract.py`, `test_gate.py`, `test_stage9_llm_hardening.py` (`T9.1`), `test_stage10_hardening.py` (`T10.4` 300-case fuzz) |
| 2 | **Credentials** never read/typed/stored/spoken; CAPTCHAs handed over | `src/dracula/secrets.py`, `src/dracula/dracula/browser/handoff.py`, `extension/field_guard.js`, `src/dracula/host/_linux.py` | `test_credentials.py`, `test_login_handoff.py`, `test_extension.py`, `test_linux_stage6.py`, `test_stage8_learning_accessibility.py` |
| 3 | **Sending needs a send word** | `src/dracula/dracula/contract.py`, `src/dracula/dracula/browser/dictation.py`, `packs/*.yaml` | `test_prompt_dictation.py`, `test_flagship_text.py` |
| 4 | **Always confirm** `auth_grant`, `send_external`, `delete`, `install`, `spend` | `src/dracula/dracula/effects.py` (`ALWAYS_CONFIRM`), `src/dracula/policy.py` | `test_effects.py`, `test_gate.py`, `test_policy.py` |
| 5 | **Verify, then report** | `src/dracula/dracula/skill_verify.py`, `src/dracula/dracula/browser/dictation.py` (`read_field`), `src/dracula/dracula/execute.py` | `test_stage10_skill_expansion.py` (`T10.8`), `test_prompt_dictation.py` |
| 6 | **Assistant never clicks/types into own windows** | `src/dracula/dracula/self_target.py` | `test_self_target.py` |
| 7 | **Kill switch** stops speech & running actions <= 200 ms | `src/dracula/dracula/execute.py` (`run_bounded`), `src/dracula/hotkeys.py`, `src/dracula/__main__.py` | `test_taint_and_kill.py`, `test_linux_stage6.py` |
| 8 | **Mic/screen capture visibility; no unsaved raw audio by default** | `src/dracula/dracula/orb/`, `src/dracula/dracula/eval/audio.py` | `test_orb_states_reachable.py`, `test_corpus_audio.py` |
| 9 | **No arbitrary JS/shell; allowlisted tools & sandboxed user skills** | `src/dracula/tools/registry.py` (`OFFERED`), `src/dracula/policy.py`, `src/dracula/dracula/sandbox.py`, `src/dracula/dracula/injection.py`, `src/dracula/tools/computer.py` | `test_allowlist.py`, `test_injection.py`, `test_stage9_llm_hardening.py` (`T9.3`), `test_stage10_hardening.py` (`T10.1`), `test_phase_c0.py` (`C0.6`: X11 `super+l`/`win+l`/`ctrl+alt+l` -> `T1`; `ctrl+alt+f1..f12`, `ctrl+alt+backspace`, `ctrl+alt+delete` refused) |
| 10 | **Learning never edits policy/contract/source; encrypted at rest** | `src/dracula/dracula/learning.py` (`assert_learning_path_safe`, `protected_hashes`, Fernet + keyring `learning_key`) | `test_stage8_learning_accessibility.py` (`T8.1`), `test_stage10_hardening.py` (`T10.3`) |

## Honest Open Operational / Legal Gates

- Upstream repository `ankitjha67/JARVIS` still has no committed `LICENSE` file (`T0.3`, `DEC-002`) — keep for personal use only until an upstream MIT `LICENSE` file is added.
- Live human/hardware/OS gates (`orb_live_check.py`, `T5.5`/`T5.9` live Chrome/Kimi, Stage 6 real Linux desktop, `T7.1`–`T7.3` physical/2h speech recordings, `T10.5` fresh-VM 10-minute install) remain **unverified / unavailable** from an automated Windows-only session.
