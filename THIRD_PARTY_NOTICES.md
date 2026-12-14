# Third-party notices

Dracula contains work by other authors. Every entry below names the source, its
licence, and whether the code is present. Keep this file truthful: code that is
copied and not listed here is a licence violation (AGENTS.md §5.5).

Licence values in section 3 are **measured**, not assumed: they come from
`importlib.metadata` for the packages actually installed by `uv sync` on
2026-11-30. The raw output is `docs/baseline/licence-audit.txt`; the script is
`scripts/licence_audit.py`.

---

## 1. JARVIS — the base of this repository

**Source:** https://github.com/ankitjha67/JARVIS
**Inspected at:** commit `dd1c35c`, 2026-11-30 (the tree declares itself 0.8.0)
**Licence claimed:** MIT — stated in `README.md` text and in a README badge
**Licence file present upstream:** **none.** No `LICENSE` file exists, so no
copyright holder has granted a grant.

**What is present here.** Everything under `src/jarvis/`, `ui/`, `tests/`,
`android/`, `assets/`, `screenshots/`, `docs/MACOS.md`, `.github/`,
`pyproject.toml`, `uv.lock`, `setup-macos.sh`, `README.md`, `CONTEXT.md`,
`PRD.md` and `FEATURE_IDEAS.md` originates from JARVIS and is carried forward
unchanged, apart from the documentation added in T0.1 and the `.gitignore`
change recorded as DEC-004.

**Consequence.** Dracula is **not redistributed** in any form while this is
unresolved (DEC-002). T0.3 opens an upstream issue asking the author to add an
MIT `LICENSE` file with a copyright line; the issue is linked from `STATUS.md`.
If the file never appears, the JARVIS-derived modules that must be shared are
rewritten clean-room from `docs/plan/SPEC.md`.

**Recorded verbatim, for the record.** `README.md` carries
`<img src="https://img.shields.io/badge/license-MIT-yellow" alt="MIT License"/>`
and, under "License", the single word `MIT`. A badge and a one-word claim
express an intention; they are not a grant. This entry records the gap instead
of assuming it away.

---

## 2. PyGPT — donor library

**Source:** https://github.com/szczyglis-dev/py-gpt
**Inspected at:** commit `a6766d0`, 2026-10-06 (release 2.9.1)
**Licence:** MIT, and a `LICENSE` file is present.

```
MIT License

Copyright (c) 2022-2026 Marcin Szczygliński

GitHub: https://github.com/szczyglis-dev/py-gpt

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

**What is present here.** Nothing yet. PyGPT is not a dependency, is never
imported, and is not vendored. The register below records every copy a later
task is expected to make. A row changes to `present` on the commit that copies
the file, and that commit message names the source path (AGENTS.md §5.5). Every
copied file keeps the PyGPT header comment block at its top.

| Source path in PyGPT | Destination in Dracula | Task | Status |
|---|---|---|---|
| `plugin/cmd_mouse_control/worker.py` (input ladder only) | `src/jarvis/host/_linux.py` | T6.1, T6.4 | not yet copied |
| `core/sandbox/builtin.py` | `src/jarvis/dracula/sandbox/` | T10.1 | not yet copied |
| `core/sandbox/native_tools.py` | `src/jarvis/dracula/sandbox/` | T10.1 | not yet copied |
| `core/sandbox/packages.py` | `src/jarvis/dracula/sandbox/` | T10.1 | not yet copied |
| `core/sandbox/cache_policy.py` | `src/jarvis/dracula/sandbox/` | T10.1 | not yet copied |
| `core/security/security.py` (allowlist and path confinement only) | `src/jarvis/dracula/security/` | T1.2, T6.2 | not yet copied |
| `ui/tray.py` | `src/jarvis/dracula/orb/tray.py` | T4.2, T6.5 | not yet copied |
| `core/platforms/platforms.py` (DPI pre-init, distribution detection) | `src/jarvis/dracula/orb/platform.py` | T4.2 | not yet copied |
| `core/audio/capture.py` | `src/jarvis/dracula/voice/capture.py` | T2.2 | not yet copied |
| `core/audio/backend/native.py`, `pyaudio.py`, `pygame.py` | `src/jarvis/dracula/voice/backend/` | T2.2 | not yet copied |
| `provider/audio_input/openai_whisper_local.py` (memory policy only) | `src/jarvis/dracula/voice/whisper_local.py` | T2.1, T2.2 | not yet copied |
| `core/agent_workflow/workflow.py`, `bridge.py` | `src/jarvis/dracula/orb/events.py` | T4.1 | not yet copied |
| `windows.spec`, `linux.spec`, `AppImageBuilder.yml`, `snap/snapcraft.yaml`, `bin/*.bat`, `bin/*.sh`, `install.sh`, `install.bat`, `pygpt.desktop` | `packaging/` (Dracula specs adapted from `windows.spec`/`linux.spec` `add_data_tree` pattern) | T10.5 | reference/adapted |
| `core/access/voice.py` | reference for the JSON contract only; no code copied | T9.1 | reference |

**Deliberately not copied from PyGPT:** its host role, agent loop, chat UI,
plugin registry, and the `llama-index` / `chromadb` / `litellm` /
`openai-agents` stack. DEC-003 records why.

---

## 3. Runtime dependencies — licences as measured on this machine

Installed by `uv sync` on 2026-11-30. "Metadata silent" means the distribution
declares neither a licence field nor a licence classifier; the upstream licence
is noted in prose and must be confirmed from the package source before release
(T10.7).

| Package | Installed version | Licence (measured) | Obligation |
|---|---|---|---|
| `openwakeword` | 0.6.0 | Apache-2.0 (classifier) | Attribution. The `hey_jarvis` model ships with it. |
| `faster-whisper` | 1.2.1 | MIT (metadata) | Attribution. Model weights carry their own licence, checked at T7.4. |
| `onnxruntime` | 1.32.0 | MIT (metadata) | Attribution. |
| `easyocr` | 1.7.2 | Apache-2.0 (metadata) | Attribution. Candidate for removal in the T10.2 trim. |
| `nvidia-riva-client` | 2.28.0 | MIT (metadata) | Attribution. Candidate for removal in the T10.2 trim. |
| `pywebview` | 6.2.1 | BSD-3-Clause (metadata) | Attribution, no endorsement. |
| `mss` | 10.2.0 | MIT (metadata) | Attribution. |
| `edge-tts` | 7.3.1 | **LGPL-3.0** (classifier) | Dynamic use only; do not vendor or modify. Optional online TTS engine. |
| `python-telegram-bot` | 22.8 | **LGPL-3.0** (classifier) | Dynamic use only. Disabled by default (T0.5); candidate for removal in T10.2. |
| `playwright` | 1.65.2 | **Apache-2.0** (`License-Expression` + `dist-info/licenses/LICENSE`, confirmed T10.7) | Separate-profile browser fallback only. |
| `pydantic` | 2.14.4 | **MIT** (`License-Expression` + `dist-info/licenses/LICENSE`, confirmed T10.7) | Attribution. |
| `fastapi` | 0.165.0 | **MIT** (`License-Expression` + `dist-info/licenses/LICENSE`, confirmed T10.7) | Attribution. |
| `sounddevice` | 0.5.6 | **MIT** (`License-Expression` + `dist-info/licenses/LICENSE`, confirmed T10.7) | Attribution. |
| `send2trash` | 2.2.0 | **BSD-3-Clause** (`License-Expression` + `dist-info/licenses/LICENSE`, confirmed T10.7) | Attribution, no endorsement. |
| `keyring` | 25.7.0 | **MIT** (`License-Expression` + `dist-info/licenses/LICENSE`, confirmed T10.7) | Attribution. |
| `cryptography` | installed | **Apache-2.0 OR BSD-3-Clause** (`License-Expression` + `dist-info/licenses/*`, added direct T10.2 / confirmed T10.7) | Attribution. |

**Declared by `docs/plan/SPEC.md` §30 but not installed here:**

| Package | Status | Note |
|---|---|---|
| `PySide6` | **not installed / superseded** | Originally drafted for the Stage 4 orb (`SPEC §30`); superseded by **DEC-018** (pure Pillow analytic orb + native Win32 `UpdateLayeredWindow` / GTK3 overlay) so no Qt dependency is shipped. |
| `rapidfuzz` | **not installed** | SPEC §30 names it for fuzzy alias resolution, but nothing in the current tree imports it. It becomes a dependency at T2.3 or T9.1, whichever first needs fuzzy matching, with a DEC entry recording why `difflib` from the standard library is insufficient. Until then it is an unfulfilled part of the specification, not a hidden dependency. |
| `piper` | not installed | Voice registry entry for en/hi TTS. Each voice's licence is checked before bundling and recorded here when chosen. |

**Node dependencies** are pinned in `ui/package-lock.json`. They are build-time
and HUD-runtime packages; the only one carrying a notable obligation is the
bundled fonts (`@fontsource/*`), which are SIL Open Font License 1.1.

---

## 4. Assets

| Asset | Source | Licence |
|---|---|---|
| `assets/logo.svg`, `assets/logo.ico` | Replaced with Dracula brand assets (`design/app_icon/dracula.ico`) in C1/R2.4 | Dracula repository assets |
| `screenshots/*.png` | JARVIS | covered by the JARVIS entry above |
| Fonts bundled by the HUD (`@fontsource/*`) | Google Fonts, via npm | SIL Open Font License 1.1 |

---

## 5. Outstanding work on this file

- **T10.7 / C8.1 completed (2026-12-13):** `scripts/licence_audit.py --check` audits all `[project].dependencies` in `pyproject.toml` via `importlib.metadata`; `01` remains rejected under AGPL (`DEC-012`); `edge-tts` and `python-telegram-bot` remain dynamic LGPL-3.0 only.
- **T0.3** opens the upstream JARVIS licence issue; the link is recorded in
  `STATUS.md`.

---

## 6. Reference & Optional Specialist Archives (`AGENT_INTEGRATION_PLAN.md`)

| Project | Licence | Integration Status | Location / Notes |
|---|---|---|---|
| `browser-use` (`1.0.12`) | MIT | Optional isolated worker only (`.venv-browser-use`, `DEC-013`); not installed in core `pyproject.toml` | `src/dracula/core/integrations/{browser_use.py,workers/browser_use_worker.py}` |
| `UFO` / `UFO²` | MIT | Optional Windows-only isolated worker (`.venv-ufo2` + `external/UFO`, `DEC-014`); not installed in core `pyproject.toml` | `src/dracula/core/integrations/{ufo2.py,workers/ufo2_worker.py}` |
| `ULTRON-main` | Reference archive | Design reference only (`strip_declaration_meta`, URL trailing punctuation); zero external runtime dependency | `src/dracula/tools/registry.py`, `src/dracula/policy.py` |
| `OpenJarvis` | Reference only (Apache-2.0 upstream inspiration) | Architectural reference only for supervision, Task-Class Model Ladder, and local model capability contract; zero external runtime code copied or imported | `src/dracula/supervisor.py`, `src/dracula/model_ladder.py`, `src/dracula/providers/local_model.py` |
| `01` (`0.0.14`) | **AGPL** | **Rejected (`DEC-012`)**; zero code copied or imported | Evaluated in `docs/DECISIONS.md` |
