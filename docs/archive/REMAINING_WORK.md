# Dracula — Remaining Work (single source of truth)

**Baseline audited:** `origin/dracula` @ `b6d35f6` (20 commits after `15d84c8`), Linux, Python 3.12, installed with `uv sync --locked`, tests run under `xvfb-run` with `libportaudio2`.
**This file replaces** every earlier plan/audit document (`01_AUDIT_REPORT.md`, `02_IMPLEMENTATION_PLAN.md`, `docs/archive/*`, `Project plan.md`, `AGENT_INTEGRATION_PLAN.md`, `FEATURE_IDEAS.md`, `SPEC.md`, `initial task.md`). Keep only `AGENTS.md` (safety rules), `STATUS.md` (ledger — trim it to a table that points here), `docs/DECISIONS.md`, and this file. Everything below is either **verified by running it** (V) or marked **unverified** (U) and must be re-checked by you before you claim anything.

No timeline. Work in order; do not start a package until the previous gate passes.

---

## 0. Rules for the implementing agent

1. `AGENTS.md` safety rules remain binding (Task Contract, no credentials, verify-before-claim, kill switch ≤200 ms, no free shell/JS, learning never edits `src/`).
2. **Reproduce first.** Every defect below has a repro. Run it, see it fail, write the failing test, then fix, then see the test pass. Do not trust the existing `STATUS.md` wording.
3. **Honest states only:** `passed` / `failed` / `unavailable (why)` / `blocked` / `human-gated`. A result obtained against a fake or mock is `unit-tested`, never `verified`. A title must not claim more than the body proves (the C4 row says "Linux GTK3" but no GTK code exists).
4. One task = one commit: `type(scope): summary (R<id>)`. Update `STATUS.md` (state, evidence command, result, next action) in the same commit.
5. Never mark a package done if its gate command is red. Never delete or skip a test to turn it green unless the test is wrong, and say why.
6. New dependency → `docs/DECISIONS.md` entry + pin + `scripts/gen_requirements.py`.

### Baseline commands (run at the start of every session)

```bash
uv sync --locked
sudo apt-get install -y xvfb libportaudio2 xclip wmctrl           # CI parity
xvfb-run -a -s "-screen 0 1280x800x24" uv run pytest -q -rs --deselect tests/test_macos_desktop.py
uv run ruff check src tests
uv run python scripts/check_no_jarvis.py --strict
uv run python scripts/gen_requirements.py --check
uv run python scripts/licence_audit.py --check
uv run python scripts/security_scan.py
npm --prefix ui ci && npm --prefix ui test && npm --prefix ui run build
xvfb-run -a uv run dracula --doctor
```

**Known state at baseline (V):** 2010 passed / **1 failed** / 19 skipped; ruff clean; all four gate scripts clean; HUD 25 tests pass; doctor 0 FAIL (WARNs only for missing mic/clipboard tools in the sandbox). Do not regress any of this.

### Already good — keep, do not rewrite
Task-Contract/gate/audit-chain design; `Supervisor` mechanics (Job Object / `PR_SET_PDEATHSIG`, backoff, health probe, crash-loop breaker) — **SIGKILL of the core was recovered in <2 s (V)**; `TaskSupervisor` + `/api/health` task report; SQLite `user_version` migrations, `quick_check`, `VACUUM INTO` backups, run journal; provider router (circuit breaker, hedging, budgets, native Gemini adapter, `dracula-local` capability contract, `models.yaml`); API-first STT/TTS fallback order; Pillow-only analytic orb renderer driven by `design/orb/orb_tokens.json`; rebrand (0 non-shim `jarvis` in `src`); encrypted-file key fallback; Linux installer script + browser-HUD fallback.

---

## R0 — Security defect (do first)

### R0.1 `web_fetch` SSRF bypass — **High** (V)
`tools/web_tools.py` rejects `127.0.0.1`, `169.254.169.254`, `10.x`, `localhost`, but the **non-canonical IPv4 forms are not resolved before the check**, so loopback is reachable. `web_fetch` is offered to the model and fetched pages can carry prompt injection.

Repro (start any listener on 127.0.0.1:80 returning a marker, then):
```python
from dracula.tools.registry import REGISTRY; import asyncio
t = REGISTRY["web_fetch"]
for u in ["http://0x7f000001/","http://2130706433/","http://127.1/"]:
    print(asyncio.run(t.handler(t.args_model(url=u))))   # returns the loopback page (BUG)
```
Also reachable through this bypass: `http://127.1:<core port>/api/health` and `/` (the token endpoint `/api/pair` correctly returned 403).

Fix (all required):
1. Resolve the hostname with `getaddrinfo` and validate **every** returned address with `ipaddress` (`is_private`, `is_loopback`, `is_link_local`, `is_multicast`, `is_reserved`, `is_unspecified`, IPv4-mapped IPv6, `100.64/10` CGNAT, `169.254.169.254` and metadata names).
2. **Connect to the validated IP** (pin it; send the original `Host`) so DNS rebinding cannot swap it after validation.
3. Re-validate on **every redirect hop**; cap redirects; allow only `http/https`; block userinfo (`http://a@b/`) and non-default exotic ports only if you decide so (record a DEC).
4. Apply the same guard to every other tool or module that takes a URL (grep `httpx2`, `urlopen`, `requests`, `playwright .goto`, `web_search` result fetching, MCP/OAuth discovery, `deep_research`, `skills` installers). List them in `docs/TOOLS.md`.
5. Tests: parametrised corpus — `0x7f000001`, `2130706433`, `127.1`, `0177.0.0.1`, `127.0.0.1.nip.io`, `[::1]`, `[::ffff:127.0.0.1]`, `localhost.`, trailing-dot names, a public host that redirects to `http://127.0.0.1/`, a name that resolves to a private IP (fake resolver), a name whose resolution changes between check and connect.
6. Update `docs/SECURITY_CHECKLIST.md` and correct the C7/C8 ledger rows ("SSRF-hardened" is false until this lands).

**Gate:** corpus all refused; a real local listener is never contacted (assert via the listener's request log).

---

## R1 — Make crash resistance real by default

### R1.1 Supervisor is not the default launch path — **High** (V)
`__main__.py:128` only supervises when `DRACULA_SUPERVISED == "1"`; plain `dracula` runs the old single process (observed: one `python -m dracula` process, no children, no supervisor log). The variable appears in no installer, autostart, tray or doc.
- Make the supervisor the default for interactive launches; `--direct` keeps single-process for debugging.
- Windows autostart, `dracula.desktop`, systemd unit and the tray "start" path must all launch the supervised form.
- Document in `docs/INSTALL.md` and `docs/LINUX.md`.
**Gate:** launching `dracula` with no flags yields a process tree `supervisor → core (+ shell, orb, voice as applicable)`; test asserts it (subprocess, temp data dir, free port).

### R1.2 Clean exits are counted as crashes — **High** (V)
`Supervisor.step` treats any exit (`code is not None`) as unhealthy. With no GTK/WebKit backend the `shell` child exits 0 every ~3 s; after one real SIGKILL the breaker reached 5 events and the whole app entered **safe mode** ~14 s later. Closing the HUD window (exit 0) would do the same.
- Add per-child exit policy: `restart = "always" | "on-failure" | "never"`. `shell`: `on-failure` (exit 0 = user closed the window; the tray/hotkey reopens it). `core`: `always`. `orb`/`voice`: `always`.
- Only non-zero exit, signal death or missed heartbeat feeds `CrashLoopBreaker`.
- Safe mode must be **recoverable**: leave it automatically after N minutes of healthy core, or on user action ("Exit safe mode" in HUD/tray/CLI), and say so in the orb/HUD. Today nothing exits safe mode.
- A child that cannot start for a *permanent* reason (missing GUI backend) is marked `unavailable`, surfaced in doctor/HUD, and **not** restart-looped.
**Gate:** tests for exit 0 / exit 1 / SIGKILL / hang per child; a run where `shell` is unavailable never trips safe mode; a real SIGKILL of core leaves `safe_mode=false`.

### R1.3 Orb and voice are not supervised; voice child is a stub — **High** (V)
`build_default_specs` returns only `core` and `shell`. `_run_voice_child()` just prints heartbeats (`__main__.py`), so the chaos test "kill voice child" proves nothing.
- Add `orb` to the default specs (with R2 overlay) and make it keep showing *error* when the core is down.
- Either implement the real voice child (owns mic, VAD, wake, STT; talks to core over loopback WS; core never imports PortAudio/ONNX) or remove the child and the test. No stubs that pretend (AGENTS rule).
- Rewrite chaos (b) to kill the **real** voice process and assert text mode keeps working and voice returns.
**Gate:** killing each child individually leaves the others untouched and returns within one restart cycle; `/api/health` lists child states.

### R1.4 Remaining fire-and-forget futures — Medium (V)
`gateway.py:697` (`asyncio.ensure_future(coro_fn())`) and `core/execute.py:34` bypass `TaskSupervisor`. Route them through it (or keep a strong reference and observe exceptions). Extend the existing lint test to forbid `create_task` **and** `ensure_future` outside `task_supervisor.py`.

### R1.5 Order-dependent tests still exist — Medium (V)
`tests/test_capabilities.py::test_email_tools_explain_missing_setup` fails under `pytest -p randomly --randomly-seed=1` and `=3` (leaked email settings). CI does not randomise, so this class of bug stays invisible.
- Add `pytest-randomly` to dev deps; CI runs one random-seed job and prints the seed; fix leaks with fixtures (per-test settings/DB, reset module state).
- Re-run the kill-switch test (`test_orchestrator_cancel_kills_active_specialist_worker`) in random order ×5.
**Gate:** 5 different seeds green.

### R1.6 Audit chain unsealed without a keyring — Medium (V)
Boot log on keyring-less Linux: `audit log is unsealed: no credential store for the MAC key`. The encrypted-file fallback covers API keys but not the audit MAC key, so tamper-evidence silently disappears. Store the MAC key through the same vault fallback; `doctor` must WARN loudly if rows are unsealed; `audit verify` must report the count.

### R1.7 Soak and fault injection — human-gated (U)
Write `scripts/soak.py` (60 min: scripted commands, provider 429/5xx/timeouts, random child kills every few minutes, disk-full simulation). Pass = no leaked threads/tasks/processes, memory growth <10 %, `/api/health` healthy at the end, audit chain verifies. Someone must run it; record the numbers.

---

## R2 — Orb: finish the implementation

### R2.1 No Linux overlay exists — **High** (V)
`core/orb/layered.py` has only `os_reduced_motion()` and `wayland_layer_shell_available()` (a probe) on Linux; the orb window is still pywebview-based. The ledger title "Linux GTK3" is untrue.
Implement a real per-pixel-alpha overlay in the **orb child process**:
- **X11:** GTK3 (PyGObject) or Qt window with an RGBA visual, always-on-top, skip-taskbar, **input-shape region** so the orb is click-through except the card/drag handle.
- **Wayland (wlroots/KDE):** `gtk-layer-shell` overlay layer. **GNOME/Mutter:** no layer-shell → degrade to tray indicator + notification actions for approvals; `doctor` states the mode.
- Reuse `render.py` frames (premultiplied), same state machine as Windows. Pywebview must not be required for the orb.
**Gate:** `xvfb` test creates the window, asserts ARGB visual + input shape, draws every state; real X11 + Wayland checks are human-gated (R9).

### R2.2 Design fidelity gaps — Medium (V, from rendering the repo's `render()`)
Compare against `design/orb/png/*` and fix: (a) **no soft glow** (needs the per-pixel-alpha path; keep `design/orb/flat` for colour-key fallback); (b) specular highlight is a hard-edged disc — use the soft crescent (blurred, α≈.17); (c) handoff state uses the old arrow-into-line glyph — use the open-hand glyph from `design/tools/orb_core.py:g_hand`; (d) thinking comet is a short stub — use the tapering tail; (e) listening outer ring should react to mic level (verify `level` plumbing from the real mic, not only in tests).
**Gate:** golden-image tests per state against the design PNGs (≤2 % mean error), including `appear` and `error-shake` frames.

### R2.3 Windows per-pixel alpha — U
`UpdateLayeredWindow` path exists but was never run by the auditor. Needs a real Windows session (R9). Add a `--orb-selftest` that renders each state into the live window and writes a screenshot for the human to look at.

### R2.4 Brand consistency
Tray/indicator icons must come from `design/tray/*` and reflect **real** mic state; app icon from `design/app_icon/*`. Verify `packaging/` and `.desktop`/AppStream use them.

---

## R3 — Voice

### R3.1 No "Dracula" wake-word model exists — **High** (V)
There is no `.onnx` anywhere in the repo; `wake.py` still loads/downloads `hey_jarvis` and the custom-model gate (`core/wake_model.py`) is behind `enable_dracula_wake=False`. The "complete C5" claim does not cover training.
- Train `dracula.onnx` (openWakeWord synthetic + real positives, hard negatives from `eval/`), or pick a maintained alternative (record DEC). Ship with SHA-256 pinned in `packs/`, download-on-first-run if too large.
- Default wake = "Dracula"; "Hey Jarvis" only as an opt-in alias. Remove `hey_jarvis` from defaults.
- Pass bar: false accepts < 1 per 2 h on real room recordings; recall ≥ 90 % on a recorded set (R9).
- Keep the "verify with STT in a 2 s window" step; no Whisper pass on arbitrary speech.

### R3.2 Measured language defaults — Medium (U)
Run `scripts/model_sweep.py --backend api` per provider with real keys on the EN/HI/Hinglish manifest; write results to `docs/eval_voice.md`; set defaults per language from the numbers. Target: EN intent ≥ 95 %, HI ≥ 85 % through the API path. Until measured, docs must say "unmeasured".

### R3.3 Real recordings — human-gated
T7.2 (2 h room audio) and T2.6 (Marathi/Bhojpuri native review) cannot be automated.

---

## R4 — Tests, docs and CI consistency

### R4.1 Failing test on Linux — **High** for CI (V)
`tests/dracula/test_phase_c9.py::test_c9_readme_tool_counts_and_honest_limits` asserts the README contains `50 allowlisted tools (237 registered)`; Linux registers **236**. Stop hard-coding platform-dependent numbers: generate the README block with `scripts/gen_readme_counts.py` (run per OS in CI, compare only the allowlisted count and "≥ N registered"), or assert the allowlisted count only.

### R4.2 README contradictions — Medium (V)
Line ~304 still says "38 allowlisted / 232 registered"; line ~55 says "2017 passed" but a clean Linux run is 2010 + the failure above; line ~40 describes T10 as the rename. Make every number generated or removed. Also re-read the Quick Start and entry points (`dracula`, not `jarvis`) for stale commands.

### R4.3 CI truth
Confirm the Linux (`ubuntu-latest`) and Windows jobs are actually green on the head commit and record the run URLs in `STATUS.md` (the auditor could not read Actions: rate-limited). Add: random-order job (R1.5), chaos suite job (`-m chaos`, nightly + pre-release), `systemd-analyze verify` on the generated unit, `pip-audit`/`npm audit` (warn on moderate, fail on high).

### R4.4 Leftover branding
Android: package `com.jarvis.app`, `JarvisClient.kt`, `build.gradle.kts` → `com.dracula.app` / `DraculaClient`; extend `check_no_jarvis.py` to scan `android/`. Comments saying "inspired by OpenJarvis" in `presets.py`, `digest.py`, `tools/digest_tools.py` are attribution — keep, but list in `THIRD_PARTY_NOTICES.md`.

### R4.5 Documentation cleanup
Delete the superseded plan/audit documents named at the top; keep `docs/INSTALL.md`, `docs/LINUX.md`, `docs/SECURITY_CHECKLIST.md`, `docs/TOOLS.md`, `docs/DECISIONS.md`, `docs/LOCAL_MODEL.md`. Trim `STATUS.md` to: summary table (state per package), human-gated checklist, last evidence, next action. Move long per-task prose to git history.

---

## R5 — Providers: verify what the auditor could not (U)

All of these need real keys; mark `unavailable` if you have none, never `passed`.
1. Live run per configured provider: model discovery, plain reply, streaming, one tool call, parallel tool calls, tool error round-trip.
2. `providers/models.yaml` still lists `gemini-2.5-*` as fallbacks. Compare against each vendor's live model list; remove retired IDs; make `scripts/check_models.py` a scheduled CI **warning** job.
3. `local` privacy mode: add a test proving **no** outbound request (LLM, STT, TTS, vision, web tools) is attempted.
4. Cost/token caps: verify the audible stop actually fires at the cap.
5. `dracula-local` slot: keep `tasks=()` until a model is added; `docs/LOCAL_MODEL.md` must state the acceptance bar (intent accuracy ≥ API baseline on `eval/`, latency and memory budgets) and the exact steps to add the later lightweight model.

---

## R6 — Capabilities and tool surface

1. Offered tools are now 50 of 236. Decide and record in `docs/TOOLS.md` for **every** registered-but-not-offered tool: remove, move behind an extra, or promote with the full checklist (arg model, tier, effects, verifier, per-OS test). `files_write` and `shell_run` are registered but not offered — decide deliberately.
2. Calendar and email: OAuth/IMAP flows need a live account to verify (R9). Send actions stay behind the send word **and** a T3 card.
3. Multi-step plans: verify with a scripted 5-step scenario that each step is gated and verified, the orb shows `n/N`, and a failed verification stops and says so.
4. Hotkeys on Linux: confirm `super+l`, `ctrl+alt+f1..12`, `ctrl+alt+backspace` handling is tested and documented.

---

## R7 — Linux completion

1. Real X11 session run of T6.1–T6.6 (human-gated, R9). Missing helper packages (`wmctrl`, `xclip`, `pactl`/`wpctl`, `python3-pyatspi`) must produce actionable doctor messages — they do today; keep it.
2. Install/uninstall round-trip of `scripts/install_linux.py` in a clean container/VM; `systemctl --user` start/stop/restart-on-kill.
3. Decide AppImage packaging end-to-end (DEC-020 chose it) and test it launches on a clean Ubuntu.

---

## R8 — Release

1. Clean-VM install + uninstall on Windows and Ubuntu (human/VM-gated; T10.5).
2. Installer signing: sign if a certificate exists, otherwise state "unsigned" in release notes.
3. First-run onboarding completes with no terminal and one API key; mic test and orb preview work (human).
4. Tag `v1.0.0` only when §10 holds.

---

## R9 — Human-gated checklist (a person must do these; agent prepares scripts and records results)

| # | Check | Pass criteria |
|---|---|---|
| H1 | Watch every orb state on Windows 11 (T4.5) | all states appear, click-through works, desktop below stays clickable, drag handle works, no edge fringe |
| H2 | Same on real X11 and on GNOME-Wayland | X11 full; Wayland shows documented degraded mode |
| H3 | Flagship scenario: real Chrome + extension + Kimi/Google sign-in (T5.5/T5.9) | handoff card appears for password/OTP; Dracula never reads or types it; outcome verified |
| H4 | 2 h room recording (T7.2/T7.3) | false wake < 1 / 2 h; recall ≥ 90 % |
| H5 | Marathi/Bhojpuri native review (T2.6) | status moves from beta only after sign-off |
| H6 | 60 min soak (R1.7) | criteria in R1.7 |
| H7 | Clean VM install/uninstall, Windows and Ubuntu (T10.5) | no leftovers, data migration works from a `jarvis.db` fixture |
| H8 | Live provider runs (R5) | each configured provider passes the live checklist |
| H9 | File upstream licence issue (T0.3) | issue URL recorded; README "personal use only" line updated when resolved |

---

## 10. Definition of done

- Full suite: **0 failed, 0 errors** on Windows and Linux (xvfb), also with 5 random seeds; chaos suite green; ruff/tsc/HUD tests clean; all four gate scripts clean.
- `dracula` with no flags starts supervised; killing **each** child returns it within one restart cycle; closing the window does not trip safe mode; safe mode is recoverable.
- `web_fetch` and every URL-taking tool pass the R0.1 corpus.
- Orb: real overlay on Windows and X11 from the supplied design, glow and glyphs per design, golden tests pass; H1/H2 recorded.
- "Dracula" wake model shipped and measured; `hey_jarvis` is not a default.
- README/STATUS numbers are generated or absent; no title claims more than its body proves.
- Every R9 item is `done` with evidence or explicitly `open (human)` with the exact check.

## Appendix — verification evidence behind this file (auditor's own runs)

| Claim | How it was observed |
|---|---|
| 2010 pass / 1 fail | `xvfb-run uv run pytest` after `uv sync --locked` + `libportaudio2` |
| Supervisor not default | launched `python -m dracula`; `ps` showed one process; only `SUPERVISED=1` path references the supervisor |
| Core restart works | `dracula supervise`, `kill -9 <core>`, new core pid in <2 s, `/api/health` ok in ~4 s |
| Safe-mode cascade | same run: `shell` restarts 2→4 (exit 0), `safe_mode` became `True` ~14 s after the kill |
| Voice child stub | source of `_run_voice_child` |
| SSRF bypass | `web_fetch` against a local `http.server`: `0x7f000001`, `2130706433`, `127.1` returned the page |
| No wake model | `find . -name "*.onnx"` empty; `wake.py` loads `hey_jarvis*.onnx` |
| No Linux overlay | `layered.py`/`window.py`/`child.py` contain no GTK/X11 window code |
| Random-order failure | `pytest -p randomly --randomly-seed=1` and `=3` |
| README test failure | Linux `len(REGISTRY)` = 236 vs README 237 |