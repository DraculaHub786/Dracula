<!-- path: extension/README.md -->
# extension

The MV3 extension for Stage 5. `manifest.json` is the authority on what it may do; this file says
why it is shaped that way.

**Extension ID:** `eofgcfgmejamhjocbnmcohokngkdmkol`, derived from the `key` in the manifest.
The ID is not chosen, it is computed - SHA-256 over the key, first 16 bytes, hex, digits remapped to
`a`-`p`. `python scripts/extension_key.py` re-derives it from the committed manifest so nobody has to
trust this sentence. Regenerating the key changes the ID and breaks every `allowed_origins` entry in
the native host manifest, so the key is generated once and never casually replaced.

## Loading it

Chrome 137 removed `--load-extension`, so T5.5's onboarding step is **Load unpacked**:
`chrome://extensions` -> Developer mode -> Load unpacked -> choose this folder. The ID Chrome shows
should match the one above; if it differs, the manifest's `key` was edited.

## Files

| File | Owns | Why it is separate |
|---|---|---|
| `manifest.json` | What the extension may do | The only file Chrome enforces. No `content_scripts`, no granted hosts. |
| `field_guard.js` | What a field *is* | The single classifier. A second copy would drift and become a hole. |
| `scope.js` | What a command may touch | Default-deny. Pure, so it is testable without a browser. |
| `refs.js` | Element handles | A page cannot forge a ref, and a stale one resolves to nothing. |
| `actions.js` | The six operations | The only file that touches the DOM, and the only one the guard gates. |
| `messages.js` | The content-side router | Second scope check, in the page's lifetime rather than the worker's. |
| `background.js` | The service worker | Owns the native port and the browser's permission answer. |
| `pairing.js` | The one-time nonce reader | Injected only into the exact loopback `/pair/<nonce>` page, after a click grants loopback access. |

These are classic scripts, not modules: MV3 content scripts are not modules, so `import` would fail
at injection time. Everything hangs off `globalThis.Dracula` and the files are injected in the order
above, which is why `messages.js` can assume `actions.js` is already defined.

## The three properties that would be bugs if they were policies

1. **No `content_scripts` and no `host_permissions`.** Site access is `optional_host_permissions`,
   granted one origin at a time by a click. A scope bug therefore cannot be the only thing between
   the core and a site - the browser refuses first.
2. **No `fetch` in the worker.** The native port is the only route out to the core. A page that
   persuades the extension to run code still has no network path to inherit.
3. **No `value` key on a forbidden field.** Not empty, not redacted: absent from the object. The
   value is never read, so there is nothing a later change could leak.

## Refusals are values

Every action returns `{ok, outcome, reason}` rather than throwing, because a throw inside a content
script is a message that never arrives, which forces the core to time out and guess. The reasons are
constants (`scope.REASON`, `messages.REASON`, `actions.OUTCOME`) so a test can assert *why* a
command was refused and not merely that it was.

## What is deliberately not here yet

- `T5.5`'s onboarding UI. The nonce route and redemption are wired (`T5.4`), but no UI step walks the user through it yet.
- Site packs (`T5.6`). `snapshot` returns refs and roles, and the pack decides what to do with them.

## Tests

`tests/dracula/test_extension.py` checks the manifest against the rules above, re-derives the ID,
and runs the shared classifier against the same case table the Python side uses. The end-to-end test
serves a local page containing a password field and asserts its value is never returned by
`snapshot` or `read_field` - T5.1's stated "done when".
