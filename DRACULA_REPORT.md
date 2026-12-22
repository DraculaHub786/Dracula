# Dracula: Code Analysis, Rating and Upgrade Report

Repository: `DraculaHub786/Dracula` (default branch `dracula`)
Companion file: `dracula-upgrade.patch` (applies cleanly to a fresh clone, verified with `git apply --check`)

---

## 1. Summary

Dracula is **much better engineered than "early development" suggests** (~44k lines of source, ~19k lines of tests, clean `ruff`, 2,100 passing tests on the original code). The safety architecture (Task Contract, taint tracking, tiered policy, audit log, kill switch) is genuinely above what most hobby assistants have.

The problem is the opposite of what you would expect: **the safety layer is so strict, and so disconnected from the approval UI, that the assistant cannot do most of what it was built to do.** The fixes are mostly small and surgical. I applied and tested the highest-value ones (Section 4).

### Rating (my judgment, based on the code and the tests I ran)

| Area | Before | After patch | Why |
|---|---|---|---|
| Engineering quality and safety design | 8 / 10 | 8 / 10 | Contract gate, taint, tiers, audit, injection scanning, supervisor, 2,100+ tests |
| Desktop capability | 3 / 10 | 5 / 10 | 52 of 238 tools reachable, now 68. Still UIA-only control (no vision, no mouse) |
| Everyday usability | 3 / 10 | 6.5 / 10 | Basic commands were refused by the gate; now pass or ask |
| Speed | 5 / 10 | 6 / 10 | No prompt caching and strictly sequential tool calls; both fixed. Fast path still stale |
| Accuracy / reliability | 6 / 10 | 6.5 / 10 | Good verifier and arg-repair; brittle keyword contract; blind outside UIA |
| **Overall as "a real desktop assistant"** | **~5.5 / 10** | **~6.5 / 10** | Foundations are strong; the remaining ceiling is perception and control (Section 5) |

---

## 2. What I verified, and how

| Check | Result |
|---|---|
| `git clone`, read of contract, gate, policy, orchestrator, registry, effects, fast path, MCP client, providers | done |
| `ruff check src tests` | clean before and after |
| Full test suite, original code | 2,100 passed, 5 failed |
| Full test suite, patched code | **2,173 passed, same 5 failed** |
| The 5 failures | All audio: `PortAudio library not found` in my Linux sandbox (wake-word and doctor tests). They are environmental, not code defects, but I could not confirm they pass on your machine |
| Gate behaviour | Tested directly by feeding real utterances to `ContractGate`, before and after |
| Patch | Applied cleanly to a fresh clone |

**Not verified:** anything Windows-specific (UI Automation, `pywebview` shell, power/Wi-Fi/Bluetooth tools, wake word with a real microphone). I ran on Linux. Treat the Windows paths as "reviewed, not executed".

---

## 3. Findings (all reproduced in code, ordered by impact)

### F1. Contract refusals were dead ends, not permission prompts (critical)
`AGENTS.md` rule 3.1 says out-of-contract requests should become a question to the user. In the code, `ContractGate.check()` returned a refusal and `Orchestrator._execute` returned an error straight to the model ("do not retry"). The approval card was never reached.

Measured on the original code (contract result for the sentence shown):

| You say | Tool | Original result |
|---|---|---|
| "click the save button" | `ui_click` | refused (tool needed `type` too; sentence never said "type") |
| "press ctrl+s" | `ui_hotkey` | refused |
| "scroll down" | `ui_hotkey` | refused |
| "remind me at 6 to call mom" | `reminder_set` | refused ("remind" was not a known verb) |
| "run ipconfig" | `terminal_run` | refused |
| "send the report to bob" | `email_send` | refused, **even if you would approve** |
| "delete old.txt" | `files_write` | refused, even if you would approve |

### F2. 183 of 238 registered tools were unreachable (critical)
Only an allowlist of 52 was ever offered to the model. Unreachable, but advertised in the README or fully implemented: `files_move`, `files_delete`, `files_mkdir`, `file_extract`, `file_convert`, `screen_capture`, `screen_ocr`, `process_list`, `brightness_set`, `open_settings`, `memory_*`, `stopwatch`, `power_action`, `wifi_toggle`, `bluetooth_toggle`. These tools are well written (path guards, delete goes to Trash, moves never overwrite); they simply could not be called.

### F3. Restricted tools could never be granted (high)
`files_write`, `shell_run` and `process_kill` are only grantable via a named intent. `build_contract` is called with no intents in production, so the grant set was always empty. Writing a file was impossible.

### F4. Every MCP tool was refused (high)
`mcp_client.py` registered tools but never declared their effects. The gate fails closed on a tool with no declared effects. The registry even documents this exact failure ("the gate would keep seeing the empty set... and refuse the tool forever"), but the call that fixes it was never made.

### F5. Two content-reading tools were not marked as taint sources (medium, security)
`file_extract` and `screen_ocr` return untrusted text but lacked `taints=True`. Promoting them without fixing this would have opened a prompt-injection hole. Fixed as part of the patch.

### F6. The assistant is "blind" outside accessibility trees (high, capability)
Control is via UI Automation refs only (`ui_snapshot` capped at 140 elements, `ui_click` on refs). There is no screenshot-to-model, no coordinate click, no scroll or drag. Electron apps, canvases, games and anything with a poor UIA tree will fail. `screen_capture` and `screen_ocr` existed but were unreachable (F2).

### F7. Speed issues (medium)
- No prompt caching. The tool schema (~5k tokens at 52 tools; more now) is resent in full every turn.
- Tool calls within one model turn ran strictly one after another.
- Fast-path comments claim weather, timers and screenshots are "deliberately not matched yet because the tools are not in the allowlist". That is stale: `weather_get` and `timer_set` are now offered, so those commands still make a full LLM round trip.
- `gateway.py` is a ~1.7k-line module; the orchestrator mixes policy, persistence and fast-path result formatting.

### F8. The keyword contract is brittle (medium)
Effects are inferred from words in your sentence (regexes in `core/effects.py`). Any verb the list does not know silently under-grants. Before F1 was fixed this meant a refusal; now it means a prompt, which is acceptable, but the vocabulary should keep growing (and see Section 5, R4).

---

## 4. What I changed (in `dracula-upgrade.patch`)

16 files, +388 / -39 lines. Every change is covered by tests; 27 new tests are in `tests/dracula/test_upgrade_assistant.py`.

### 4.1 Contract misses become questions to the human (fixes F1, F3)
- `core/gate.py`: `Verdict` gains `askable` and `always_confirm`. Hard refusals remain for an expired or missing contract, and for tools with undeclared effects.
- `orchestrator.py`: new `_contract_miss_action()` returns `allow`, `ask` or `refuse`. A miss is turned into the existing approval card.

The behaviour you asked for ("only ask for sensitive activities") is now:

| Situation | Behaviour |
|---|---|
| Send, delete, install, spend, auth grant, power/Wi-Fi/Bluetooth, process kill, file write/overwrite, shell | **Always asks**, in every autonomy mode, never remembered |
| Out of your sentence, low risk, `autonomy = trusted`, nothing untrusted read yet | **Runs** (nothing but your words can have caused it) |
| Out of your sentence, run has read outside content (web page, file, screen) | **Asks**, with an explicit warning: "outside content may be steering this" |
| Out of your sentence, `autonomy = guarded` | **Asks** |

> **Design decision for you:** on a tainted run I chose "ask with a warning" rather than "hard refuse". It removes dead ends but puts a person in the loop. If you prefer the stricter original, change `_contract_miss_action` to return `"refuse"` when `run.tainted`.

### 4.2 Everyday commands pass the contract (fixes F1, F8)
- `ui_click` now declares `click` only (it never needed `type`); `ui_hotkey` declares `click`. Dangerous combos (alt+f4, ctrl+w, delete) are still raised to a higher tier by the existing `_classify_hotkey`.
- Vocabulary additions: remind, rename, move, paste, create, make, organise, sort, save, brightness, wifi, bluetooth, folder, scroll, select, drag, run, show, list, plus a few Hindi forms.

Contract result after the patch (whether a prompt still appears also depends on the tool's tier and your autonomy mode):

| You say | Tool | Contract result |
|---|---|---|
| click the save button | `ui_click` | passes |
| press ctrl+s | `ui_hotkey` | passes |
| scroll down | `ui_hotkey` | passes |
| remind me at 6 to call mom | `reminder_set` | passes |
| run ipconfig | `terminal_run` | passes |
| make a folder called work | `files_mkdir` | passes |
| rename report.docx to final.docx | `files_move` | passes |
| make it brighter | `brightness_set` | passes |
| what is using my cpu | `process_list` | passes |
| delete old.txt | `files_delete` | asks (always) |
| send the report to bob | `email_send` | asks (always) |
| turn off wifi | `wifi_toggle` | asks (always) |
| shut down the pc | `power_action` | asks (always) |

### 4.3 16 reviewed tools promoted to "offered" (fixes F2, F5)
`files_mkdir`, `files_move`, `files_delete`, `file_extract`, `file_convert`, `screen_capture`, `screen_ocr`, `process_list`, `brightness_set`, `open_settings`, `memory_remember`, `memory_recall`, `stopwatch`, `power_action`, `wifi_toggle`, `bluetooth_toggle`. Offered tools: **52 → 68**.
- Each has declared effects. Destructive ones keep `sensitive=True`, so a person approves every call.
- New always-confirm effect `disrupt` (interrupts the machine or network). I added it to keep the project's own invariant "a tool is `sensitive` exactly when it has an always-confirm effect", which a test enforces.
- `file_extract` and `screen_ocr` now carry `taints=True` and have injection channels mapped in `core/injection.py`.
- `README.md` and `docs/TOOLS.md` counts regenerated with your own `scripts/gen_readme_counts.py` (its `--check` passes).

### 4.4 Restricted tools reachable through approval; shell opt-in (fixes F3)
`files_write` and `process_kill` are now offered, but every call is an approval card. `shell_run` stays **off** unless you set `shell_enabled: true` in settings; even then every call asks.

### 4.5 MCP tools work (fixes F4)
`mcp_client.py` now calls `register_effects`: read-only hint → `read`; anything else → `read + system_change` (and asks).

### 4.6 Speed (F7)
- **Anthropic prompt caching** (`providers/anthropic_native.py`): the last tool schema and the stable system prefix get `cache_control`. The per-minute `Context:` line (it contains the clock) is split into its own uncached block, otherwise the cache would miss every minute. OpenAI and Gemini cache stable prefixes automatically, so no change is needed there.
- **Parallel read-only calls** (`orchestrator.py`): only a *contiguous* run of pure reads (T0, read-only effects, not sensitive, no argument-dependent classifier, and not `ui_`, `browser_`, `screen_`, `windows_`, `clipboard_`) runs with `asyncio.gather`. My first version batched non-adjacent reads, which would have let `timer_list` run before the `timer_set` that preceded it. A test now pins both the overlap and the ordering. It uses `gather`, not `create_task`, to respect your rule against unsupervised tasks.

### 4.7 Test changes you should review
I changed expectations in four existing tests; this is the part I would double-check:
- `test_allowlist.py`: the pinned allowlist now includes the 16 new tools.
- `test_stage9_llm_hardening.py::test_t91...`: previously asserted the gate *refuses* out-of-contract tools. It now asserts the person is *asked*, a denial runs nothing, and the contract is never mutated.
- `test_stage8...::test_t82`: a click's risk is now `green` (it was `yellow` only because `ui_click` used to declare `type`); the macro still re-asks because its tier is T2.
- `test_gate.py`: the skip-list for always-confirm effects now includes `disrupt`.

### 4.8 How to apply and roll back
```bash
git clone https://github.com/DraculaHub786/Dracula && cd Dracula
git apply --check dracula-upgrade.patch && git apply dracula-upgrade.patch
pip install -e . && pytest tests -p no:randomly
# settings: {"autonomy": "trusted", "shell_enabled": false}
git checkout -- .          # roll back
```

---

## 5. What is still missing (roadmap, **not applied**)

Everything below is a design proposal. None of it is implemented or tested. The code is illustrative.

### R1. Perception and control beyond UIA (largest remaining gap for "do every desktop task")
Add a vision loop and coordinate-level input, as a fallback when `ui_snapshot` returns a poor tree:

```python
# tools/pointer_tools.py (sketch)
@tool("screen_look", "Screenshot (downscaled) for the model to look at.", LookArgs, Tier.T0, taints=True)
async def screen_look(a): ...             # return image content, scale factor, and window origin

@tool("pointer_click", "Click at screen coordinates from the last screen_look.", ClickXY, Tier.T2)
async def pointer_click(a): ...           # validate (x, y) is inside the focused window; apply DPI scale

@tool("pointer_scroll", "Scroll at the cursor.", ScrollArgs, Tier.T1)
@tool("pointer_drag", "Drag between two points.", DragArgs, Tier.T2)
```
Prerequisites I did **not** check: whether your provider adapters can pass image content to the model (`providers/*`). Also needed: DPI-aware coordinate mapping, a window-bounds guard, and a post-action verification step (re-snapshot and diff). Effects: `click` (or `type` for drag-and-drop). Taint every screenshot.

### R2. Dynamic fast-path replies
The fast path returns a fixed string per pattern, which is why weather and timers cannot use it. Allow a `reply` callable (`lambda result: f"{result['temp']} degrees in {result['city']}"`), then add patterns for weather, timers, stopwatch and screenshots. This removes a 1-3 second LLM round trip for the most common commands. Also delete the stale comment in `fast_path.py`.

### R3. Tool retrieval before the schema gets large
At 68 tools the schema is roughly 6-7k tokens (estimate, not re-measured). Caching makes that cheap, but accuracy drops as the list grows. Keep a ~25-tool core always on, and add category tools (files, email, calendar, system, browser) by keyword match on the utterance. Fall back to the full list on a model "unknown tool" error. Do this only if you cross ~100 offered tools.

### R4. Replace keyword-inferred effects with an intent classifier
The verb lists will always lag natural language. Better: classify the utterance once (small local model or a cheap model call) into effect classes, and keep the regex as the fast path. The askable gate (4.1) already makes misses safe; this just reduces unnecessary prompts.

### R5. Reliability and "act like a real assistant"
- **Plan-and-verify loop for multi-step jobs.** `OutcomeVerifier` exists; make "verify after every state-changing step" the default for UI tasks.
- **Undo journal.** Record each reversible action (move, rename, brightness, volume) and add an `undo` tool. This is what makes "only ask for sensitive things" comfortable.
- **Remembered grants per scope.** "Always allow moving files inside `~/Downloads`" instead of a global trust mode. `policy.decide` already has `session_grants`; extend it to path/app scopes.
- **Task benchmark.** You have 2,100 unit tests but no end-to-end task-success suite. Build 30-50 scripted desktop tasks and track pass rate and latency per release. This is the single best way to measure "accuracy".

### R6. Maintainability
Split `gateway.py` (~1.7k lines) and move fast-path result formatting out of the orchestrator. Replace the many `except Exception: pass` blocks with logged, typed handling. Document the Windows-only vs cross-platform boundary (Linux/macOS currently degrade).

### R7. Voice latency
I could not test the wake-word and speech pipeline in my sandbox. Measure end-to-end (wake → first audio) on your hardware before optimizing; likely wins are streaming TTS from the first sentence and keeping the STT model warm.

---

## 6. Suggested order of work

1. Apply the patch and run the suite on your Windows machine (confirm the 5 audio tests pass there).
2. R2 (fast-path replies): small, big felt-speed gain.
3. R1 (vision + pointer): biggest capability gain; needs the provider image check first.
4. R5 undo journal and scoped grants: makes trusted mode safe to leave on.
5. R5 task benchmark: so every later change is measured instead of guessed.

---

## 7. Honest caveats

- The ratings are my judgment, not a standard metric. The test counts, the gate results and the patch behaviour are measured.
- `trusted` mode plus an untainted run auto-runs low-risk out-of-contract actions. That is a deliberate trade for the "ask only on sensitive things" goal; it relies on the taint tracker being complete. I fixed two gaps (F5); there may be others, so any new content-reading tool must declare `taints=True`.
- Prompt caching savings depend on your provider and model; I verified the request shape and that tests pass, not the billing effect.
