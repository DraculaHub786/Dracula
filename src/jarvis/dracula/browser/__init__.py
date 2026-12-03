"""Browser profile discovery for the user's own Chrome (T3.1).

Jarvis runs Playwright against its own profile under `data/browser`, which is why the everyday
browser is never touched (see `tools/browser.py`). When the user asks for *their* Chrome — "open
Chrome with my work account" — that is a different thing entirely: launch their installed Chrome
with `--profile-directory=<dir>`, no debugging port, no automation. This package is what reads
which profiles exist so that request can name one.
"""

from __future__ import annotations

from .profiles import (
    ChromeRoot,
    Profile,
    discover,
    find_roots,
    read_local_state,
    resolve_default,
)

__all__ = ["ChromeRoot", "Profile", "discover", "find_roots", "read_local_state", "resolve_default"]
