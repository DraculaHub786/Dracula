"""Open the user's own Chrome on a chosen profile (T3.2).

`web_open` opens a URL in whatever browser the OS picks. This opens *Chrome*, on a *named profile*,
so the user's own sign-ins are there. Everything it needs to decide that - which profiles exist,
which one "default" means - comes from `dracula.browser.profiles`; everything it does - an argv
with no debugging port - comes from `dracula.browser.launch`. This module is the tool wrapper:
argument validation, the ambiguity message, and an honest report of what happened.
"""

from __future__ import annotations

import asyncio

from pydantic import Field

from ..dracula.browser import launch, profiles
from ..policy import Tier
from .registry import Args, ToolError, tool


class LaunchProfileArgs(Args):
    profile: str = Field(
        "", max_length=80,
        description="Profile name or folder, e.g. 'Work' or 'Profile 1'. Leave empty for the default profile.",
    )
    url: str = Field(
        "", max_length=2000,
        description="Optional http(s) address to open. A search query belongs in a search URL, not here.",
    )


def choose_profile(root: profiles.ChromeRoot, wanted: str) -> tuple[profiles.Profile, bool]:
    """The profile the user meant, and whether it had to be guessed.

    Resolution order is the whole point of T3.1 being careful, and each step is a different
    outcome rather than a preference:

    1. An exact folder (`Profile 1`) or a unique display name resolves, and is not a guess.
    2. A **duplicate** display name does not resolve at all. Chrome allows two profiles to share a
       name - this machine has two called "Afjal" - and picking the first would open the wrong
       browser with nothing to show for it. The caller has to ask.
    3. No name means "the default". T3.1's reader flags that as ambiguous when several profiles
       exist. The best candidate is still returned, because refusing to act would be worse, but
       `ambiguous` travels out so the reply can name the profile it actually opened.
    """
    name = wanted.strip()
    if name:
        by_dir = root.by_directory(name)
        if by_dir is not None:
            if not by_dir.available:
                raise ToolError(f"The Chrome profile “{name}” no longer exists on disk.")
            return by_dir, False
        matches = root.all_named(name)
        if len(matches) == 1 and matches[0].available:
            return matches[0], False
        if len(matches) > 1:
            folders = ", ".join(p.directory for p in matches)
            raise ToolError(f"There is more than one Chrome profile called “{name}” ({folders}). "
                            "Ask which folder to open.")
        raise ToolError(f"No Chrome profile matches “{name}”. Installed profiles: "
                        + ", ".join(p.label for p in profiles.launchable(root)))
    chosen, ambiguous = profiles.resolve_default(root)
    if chosen is None:
        raise ToolError("Chrome has no usable profiles on this machine.")
    return chosen, ambiguous


def launch_profile_sync(a: LaunchProfileArgs) -> dict:
    """Do the work off the event loop: reading disk, then starting a process."""
    roots = profiles.find_roots()
    if not roots:
        raise ToolError("Chrome does not appear to be installed, or its profile folder could not be found.")
    chosen, ambiguous = choose_profile(roots[0], a.profile)
    try:
        plan = launch.build_plan(chosen.directory, a.url)
    except ValueError as exc:
        raise ToolError(str(exc)) from exc
    try:
        result = launch.launch(plan)
    except FileNotFoundError as exc:
        raise ToolError("Chrome is installed but its program file could not be found.") from exc
    return {
        "profile": chosen.name,
        "directory": chosen.directory,
        "url": result["url"],
        "guessed": ambiguous,
        # Chrome hands a URL to an already-running browser and exits, so a pid proves a process
        # started, not that a window appeared. Saying which one we mean keeps the reply honest.
        "note": ("Chrome was already running, so this opened a window in it."
                 if ambiguous else "Chrome was started on this profile."),
    }


@tool("browser_launch_profile",
      "Open the user's own Google Chrome on one of their profiles, optionally at a URL. "
      "This starts the real Chrome with their sign-ins; it does not control the page.",
      LaunchProfileArgs, Tier.T1,
      summary=lambda a: ("Open Chrome profile “" + a.profile + "”" if a.profile else "Open Chrome")
                        + (f" at {a.url}" if a.url else ""))
async def browser_launch_profile(a: LaunchProfileArgs) -> dict:
    return await asyncio.to_thread(launch_profile_sync, a)
