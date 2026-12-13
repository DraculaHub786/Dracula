# path: scripts/record_t52.py
"""Insert the T5.2 record into STATUS.md. Self-contained: the text lives here, not in a second file.

Two earlier attempts failed for the same underlying reason - a chain of files whose names this
machine's write tool truncates, plus an em dash in the anchor that inline shell quoting mangled. One
file that carries its own text and asserts its own result has neither failure mode.
"""

from __future__ import annotations

import sys
from pathlib import Path

STATUS = Path("STATUS.md")
ANCHOR_PREFIX = "## Stage 5"
MARKER = "### T5.2 — the native host"

RECORD = """### T5.2 — the native host, and the protocol I invented before reading the one that existed

**What T5.2 asks for.** A native-messaging host so Chrome can reach the core, registration for the
host in the OS, and **"done when": a round-trip test with a fake extension.**

**The defect that shaped the task: I wrote the host before reading the extension.** The first draft
assumed Chrome's opening frame was `{"type": "connect"}`, that every frame was a request needing a
synchronous reply, and that a host replying to what it was sent was therefore correct. Then
`extension/background.js` was read. It posts `{type: 'hello', version}` and then **waits** - the core
originates commands, and an `id` pairs each answer with its request. A host built on the draft would
have answered a request nobody made and never carried a `snapshot` at all, and **the test would have
passed, because the test asserted the draft too.** Both files were rewritten around the real
protocol. The lesson is recorded in `test_native_host.py`'s docstring rather than only in a commit
message, because that is where the next person will be looking.

**Three files, and why the split is where it is.**

| File | Owns | Why not merged |
|---|---|---|
| `bridge.py` | The core's listener, the wire format, id correlation | The codec is pure and testable without a process; the listener is not. |
| `native_host.py` | The process Chrome starts | It must be importable by Chrome with no side effects on import. |
| `register.py` | Per-OS registration | It writes registry keys and config files; nothing else should. |

**The host is a pump, not a request/reply loop.** Two directions run at once: a worker thread reads
Chrome's frames and forwards them to the core, the main coroutine reads the core and writes Chrome.
This is not stylistic - with one direction the extension's `hello` would arrive and nothing would
ever be sent back except in reply, so the core could never originate a command. The id is what makes
two requests in flight safe; a test answers two commands *in reverse order* and asserts each call
receives its own answer.

**Four defects found by running it, all of which looked fine in review.**

1. **The no-core path answered only the first frame.** It read one frame and returned, so a malformed
   frame meant nothing was written at all and the extension blocked forever on a reply that could
   never come - the exact silent hang the function exists to prevent. It now answers every frame
   until the pipe closes.
2. **A test asked a writer to read.** `StreamWriter` has no `readline`. The test failed on the missing
   method, not on the refusal, so it was proving nothing about the token - the one thing it exists to
   prove.
3. **The correlation test deadlocked.** It awaited the first request before issuing the second, while
   the fake extension blocked reading that second command. Both are now issued concurrently.
4. **A malformed frame desynchronised the stream.** The test declared a 5-byte length and sent 7
   bytes, leaving two in the pipe so every later header was read from the middle of the previous
   body. That is not a malformed *frame*, it is a corrupt *stream*, and the host is right to stop. The
   test now sends a frame bad only in its body, and a separate test asserts that an impossible length
   is refused rather than guessed at.

**Why a loopback socket and a token file, rather than a pipe.** Chrome will only talk to a process it
started, and the core is a long-lived app Chrome did not start. So the host is a relay and the core
listens. The port is ephemeral - a fixed one collides and is discoverable - and the address and token
go in a file only the current user can read: `0600` on POSIX, an explicit `icacls` DACL on Windows,
because `chmod` on Windows is a suggestion `os.stat` will not honour. A wrong token is refused in
constant time, and the test measures the file's real mode rather than trusting the code that set it.

**The done-when, tested for real.** The round-trip test starts the real `Bridge`, runs the real
`native_host.serve` over **real OS pipes**, sends a command from the core, reads the frame on the
"extension" side, answers it, and asserts the answer resolves the original call. Every hop is the
production one; only Chrome itself is replaced, because it is the one part that cannot be scripted.

**Wired, not merely written.** The Hub starts the bridge in `start()` and stops it in `stop()`, so
the code is reachable from the running app rather than a module nothing calls. A failure to bind is
logged and swallowed: a browser integration that cannot start must not stop Dracula answering
questions, and the tools then say "no browser connected", which is true in both cases. `doctor` gained
a *Browser extension* check that reads the same places Chrome does, and it was verified live - it
reported "not set up" with the exact command to fix it, rather than a green tick over an absent host.

**Measurements.** 3 new modules, 1 test file, 24 tests in it. **1726 passed, 24 skipped** in 67 s.
`ruff check src tests` clean. `python -m dracula --doctor` on this machine: **16 passed, 0 failed, 1
warning** - the warning being, correctly, that the extension is not installed yet. Code committed as
`0c554d1`.

**What T5.2 does not claim.** The bridge carries commands; the browser *tools* that would send them
still speak Playwright, so an agent does not yet drive a page through the extension. That is T5.3's
site-packs work. The host has never been launched by a real Chrome on this machine - the registry
entry is written only when someone runs `register`, and no test can press "load unpacked".
"""


def main() -> int:
    text = STATUS.read_text(encoding="utf-8")
    if MARKER in text:
        print("already recorded; nothing to do")
        return 0

    lines = text.splitlines(keepends=True)
    index = next((i for i, line in enumerate(lines) if line.startswith(ANCHOR_PREFIX)), None)
    if index is None:
        print("no '## Stage 5' heading to insert before", file=sys.stderr)
        return 1

    lines.insert(index, RECORD + "\n")
    STATUS.write_text("".join(lines), encoding="utf-8")

    after = STATUS.read_text(encoding="utf-8")
    if MARKER not in after:
        print("insertion did not take", file=sys.stderr)
        return 1
    print(f"inserted {len(RECORD)} characters before line {index + 1}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
