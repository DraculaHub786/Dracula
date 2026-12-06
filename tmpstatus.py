# path: tmpstatus.py
"""Append the T5.1 record to STATUS.md, then remove itself.

Extraordinary measures because the editor's write tool truncates filenames at `_`, `-` and `/`.
"""

from __future__ import annotations

from pathlib import Path

STATUS = Path("STATUS.md")

ANCHOR = "## Stage 5 — Chrome extension, native host, Kimi flow (plan M9, M10)"

RECORD = """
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
"""


def main() -> None:
    text = STATUS.read_text(encoding="utf-8")
    if text.count(ANCHOR) != 1:
        raise SystemExit(f"refusing: {text.count(ANCHOR)} anchors")
    if "T5.1 — the extension" in text:
        raise SystemExit("already recorded")
    STATUS.write_text(text.replace(ANCHOR, RECORD.strip() + "\n\n" + ANCHOR, 1), encoding="utf-8")
    print("recorded T5.1")


if __name__ == "__main__":
    main()
