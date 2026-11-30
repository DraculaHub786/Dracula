# Status

Next action: T0.3 — create `LICENSE` and `THIRD_PARTY_NOTICES.md`, then open the upstream issue asking JARVIS's author for a licence file.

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
| T0.3 Licence actions | not started | | | |
| T0.4 Host decision DEC-001 | in progress | DEC-001 written from source reading; PyGPT has not been run yet | — | — |
| T0.5 Tool allowlist | not started | | | |
| T0.6 CI on both OS | not started | | | |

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
| T1.1 `dracula/contract.py` — `TaskContract`, `build_contract` | not started | | | |
| T1.2 `effects` field on `Tool` | not started | | | |
| T1.3 Contract gate in the orchestrator | not started | | | |
| T1.4 Taint interplay | not started | | | |
| T1.5 Credential rules | not started | | | |
| T1.6 Kill test | not started | | | |
| T1.7 Injection suite v1 | not started | | | |
| T1.8 Audit HMAC chain and `jarvis audit verify` | not started | | | |

## Stage 2 — Hindi and English (plan M2, parts of M5, M7)

| Task | State | Evidence | Windows | Linux |
|---|---|---|---|---|
| T2.1 Wake word — Unicode, Devanagari, multilingual model | not started | | | |
| T2.2 Speech engines — language per request | not started | | | |
| T2.3 Pack engine `dracula/nlu/` | not started | | | |
| T2.4 Language choice per utterance | not started | | | |
| T2.5 `scripts/eval_stt.py` | not started | | | |
| T2.6 Marathi and Bhojpuri packs (beta) | not started | | | |

## Stage 3 — Flagship step 1 on Windows, text mode (plan M4-lite)

| Task | State | Evidence | Windows | Linux |
|---|---|---|---|---|
| T3.1 Chrome profile mapping | not started | | | |
| T3.2 `browser_launch_profile` tool | not started | | | |
| T3.3 Site alias table | not started | | | |
| T3.4 Flagship e2e, text mode | not started | | | |

## Stage 4 — Orb (plan M3)

| Task | State | Evidence | Windows | Linux |
|---|---|---|---|---|
| T4.1 Protocol states: `listening`, `speaking`, `handoff` | not started | | | |
| T4.2 Orb window | not started | | | |
| T4.3 Approval card in the orb | not started | | | |
| T4.4 Background start at login | not started | | | |

## Stage 5 — Chrome extension, native host, Kimi flow (plan M9, M10)

| Task | State | Evidence | Windows | Linux |
|---|---|---|---|---|
| T5.1 MV3 extension | not started | | | |
| T5.2 Native host and bridge | not started | | | |
| T5.3 Scope enforcement in the extension | not started | | | |
| T5.4 Extension-to-profile pairing | not started | | | |
| T5.5 Onboarding extension step, `doctor` status | not started | | | |
| T5.6 Site packs as YAML with fixtures | not started | | | |
| T5.7 Login handoff state machine | not started | | | |
| T5.8 Prompt dictation | not started | | | |
| T5.9 Manual run with real Kimi and Google | not started | | | |

## Stage 6 — Linux (plan M4 on Linux, hotkeys)

| Task | State | Evidence | Windows | Linux |
|---|---|---|---|---|
| T6.1 `host/_linux.py` (flip gate) | not started | | | |
| T6.2 Linux roots and sensitive paths | not started | | | |
| T6.3 Per-OS tool implementations | not started | | | |
| T6.4 AT-SPI backend for `ui_*` | not started | | | |
| T6.5 Linux hotkeys and tray; Wayland trigger | not started | | | |
| T6.6 Flagship e2e on Linux X11 | not started | | | |

## Stage 7 — Wake model, push-to-talk, language evidence (plan M6, M7)

| Task | State | Evidence | Windows | Linux |
|---|---|---|---|---|
| T7.1 Push-to-talk | not started | | | |
| T7.2 Golden corpus per language | not started | | | |
| T7.3 Custom "dracula" wake model | not started | | | |
| T7.4 Speech-model decision per language | not started | | | |

## Stage 8 — Self-learning and accessibility (plan M11)

| Task | State | Evidence | Windows | Linux |
|---|---|---|---|---|
| T8.1 Learned items with approval states | not started | | | |
| T8.2 Macros with inherited risk | not started | | | |
| T8.3 Numbered overlay | not started | | | |
| T8.4 Dictation and reading aloud | not started | | | |
| T8.5 Drafted skills needing approval | not started | | | |

## Stage 9 — LLM path hardening (plan M8)

| Task | State | Evidence | Windows | Linux |
|---|---|---|---|---|
| T9.1 Contract built by code, never by the model | not started | | | |
| T9.2 Constitution, cost/step/time caps | not started | | | |
| T9.3 Injection suite extended to extension snapshots | not started | | | |
| T9.4 LLM off loses no rule command | not started | | | |

## Stage 10 — Hardening, trim, release (plan M12, M13)

| Task | State | Evidence | Windows | Linux |
|---|---|---|---|---|
| T10.1 Sandbox for drafted and user skills | not started | | | |
| T10.2 Dependency trim | not started | | | |
| T10.3 Field-level encryption for learned data | not started | | | |
| T10.4 Fuzz tests on contract builder and policy | not started | | | |
| T10.5 Installers, signing, clean uninstall | not started | | | |
| T10.6 Rename package `jarvis` to `dracula` | not started | | | |
| T10.7 Security checklist, licence review, status audit | not started | | | |
| T10.8 Skill expansion | not started | | | |

## Blocked

None yet.

## Open questions

1. **Upstream licence.** JARVIS has no `LICENSE` file; its README claims MIT. T0.3 opens an upstream issue. Until it is resolved Dracula is for personal use only and is not redistributed. Recorded in `docs/DECISIONS.md` as DEC-002.

## Verified facts about libraries (what the installed version really does)

Nothing verified yet. This section is filled in from T0.2 onward, one row per library whose real API was checked against the installed version, with the command that proved it.
