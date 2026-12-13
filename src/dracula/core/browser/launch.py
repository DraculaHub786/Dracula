"""Starting the user's own Chrome on a chosen profile (T3.2).

This is not `tools/browser.py`. That runs Playwright against a profile Dracula owns under
`data/browser`, and its whole point is that the everyday browser is never touched. Here the user
has asked for *their* Chrome - their sign-ins, their extensions, their history - and the only
correct thing to do is start the real application and get out of the way.

**No debugging port.** `--remote-debugging-port` is what would let Dracula drive the window, and it
is refused for two reasons: Chrome 136 and later ignore it on the default data directory anyway
(so it would silently do nothing), and attaching a debugger to the browser holding all of someone's
sessions is a capability the work order does not grant. The contract for this task is "launch and
navigate", and the gate refuses a click or a type on the same utterance.

**Never kill Chrome.** There is no code path here that terminates a process, and none should be
added. Chrome is almost always already running, and killing it to relaunch with a flag would close
every tab the user has open.

**What already-running Chrome means for the caller.** Launching `chrome.exe --profile-directory=X
<url>` while Chrome is running does not start a second browser: the new process hands the request
to the existing one and exits, usually in well under a second, with status 0. So the child's exit
code says nothing about whether the window opened, and waiting on it is not a verification. The
T3.2 done-check says the verifier uses the window title or process instead, which is why `launch()`
returns a record of what was started rather than a success claim.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

# Flags that must never appear on a command line built here. Checked rather than commented,
# because a future edit that adds one of these would otherwise be invisible in review.
FORBIDDEN_PREFIXES: frozenset[str] = frozenset({
    "--remote-debugging-port",
    "--remote-debugging-pipe",
    "--remote-allow-origins",
    "--disable-web-security",
})


@dataclass(frozen=True)
class LaunchPlan:
    """Exactly what will be executed: an argv, and nothing else."""

    executable: str
    directory: str  # value for --profile-directory
    url: str  # "" when the user only asked to open the browser

    def argv(self) -> list[str]:
        """The command line, as a list and never a string (SEC-7).

        A list means a URL containing spaces or `&` cannot be re-split into extra arguments, and
        a URL that begins with `-` cannot become a flag.
        """
        args = [self.executable, f"--profile-directory={self.directory}"]
        if self.url:
            # Chrome opens a window for a URL regardless; asking explicitly keeps the intent
            # visible in the log line, and costs nothing.
            args.append("--new-window")
            args.append(self.url)
        return args


def build_plan(directory: str, url: str = "", executable: str = "") -> LaunchPlan:
    """Assemble a launch plan, refusing anything that would be unsafe to run.

    `directory` comes from `profiles.Profile.directory`, which came from Chrome's own file, so in
    practice it is `Default` or `Profile N`. It is still validated: a value reaching here from a
    model, a config file or a test must not be able to smuggle a second flag into argv.
    """
    cleaned = (directory or "").strip()
    # A space must be allowed: Chrome's own folder name for a second profile is literally
    # "Profile 1". What cannot be allowed is a leading dash (it would become a flag), a quote or
    # path separator (it could break out of the argument), `=` (it would look like
    # `--flag=value`), or a control character (a newline would split the argv in a log reader).
    forbidden = set("\"'\\/=\x00\n\r\t")
    if not cleaned or cleaned.startswith("-") or forbidden & set(cleaned):
        raise ValueError(f"not a usable profile directory: {directory!r}")
    if url and not url.lower().startswith(("http://", "https://")):
        raise ValueError(f"only http(s) URLs can be launched: {url!r}")
    plan = LaunchPlan(executable or chrome_executable(), cleaned, url)
    for arg in plan.argv():
        if arg.split("=", 1)[0] in FORBIDDEN_PREFIXES:
            raise ValueError(f"refusing to launch with {arg.split('=', 1)[0]}")
    return plan


def chrome_executable() -> str:
    """The installed Chrome binary, or "" when there is none.

    Resolved at call time rather than import time, so a user who installs Chrome later does not
    have to restart the assistant.
    """
    candidates: list[Path] = []
    if sys.platform == "win32":
        for env in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
            base = os.environ.get(env)
            if base:
                candidates.append(Path(base) / "Google" / "Chrome" / "Application" / "chrome.exe")
    elif sys.platform == "darwin":
        candidates.append(Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"))
    else:
        for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
            found = _which(name)
            if found:
                candidates.append(found)
    for path in candidates:
        if path.is_file():
            return str(path)
    return ""


def _which(name: str) -> Path | None:
    for folder in (os.environ.get("PATH") or "").split(os.pathsep):
        if not folder:
            continue
        candidate = Path(folder) / name
        if candidate.is_file():
            return candidate
    return None


Spawn = Callable[[Sequence[str]], int]
"""Starts a process and returns its pid. Injected so tests use a fake launcher."""


def _spawn(argv: Sequence[str]) -> int:
    """Start Chrome and return its pid without waiting for it.

    Not waiting is deliberate. When Chrome is already running, the process started here hands the
    URL to the running browser and exits at once, so its status says nothing about whether a window
    appeared - and reading a healthy hand-off as a failure would be worse than not looking. A new
    process group keeps the child from sharing our console, so Ctrl-C on the assistant does not
    take the user's browser with it.
    """
    kwargs: dict = {"close_fds": True}
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        kwargs["start_new_session"] = True
    proc = subprocess.Popen(list(argv), **kwargs)
    return proc.pid


def launch(plan: LaunchPlan, spawn: Spawn | None = None) -> dict:
    """Run the plan and return what was started.

    The return value is a record, not a claim. `pid` means a process was created; it does not mean
    a window appeared, because when Chrome is already running it will have been the existing
    browser that drew it. The tool reports that distinction rather than asserting success.
    """
    if not plan.executable:
        raise FileNotFoundError("Chrome is not installed, or could not be found.")
    argv = plan.argv()
    log.info("launching Chrome: %s", " ".join(argv))
    pid = (spawn or _spawn)(argv)
    return {"profile": plan.directory, "url": plan.url, "pid": pid, "argv": argv}
