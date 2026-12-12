"""Which Chrome profiles exist, and which one "default" means (T3.1).

Chrome keeps a `Local State` file at the root of its user-data directory. Inside it,
`profile.info_cache` maps a profile *directory* (`Default`, `Profile 1`, `Profile 2`) to a
display name the person chose ("Work", "Personal"). That map is the whole discovery problem,
and it has three traps that a naive `json.load` walks into:

1. **`info_cache` outlives the folder.** Deleting a profile from chrome://settings removes the
   directory but the entry can survive, so the map lists profiles that cannot be launched.
   Launching `--profile-directory=Profile 2` for a missing folder makes Chrome silently create
   a new empty profile - the user asked for their work account and got a blank one.
2. **"Default" is the folder name, not the meaning.** The folder called `Default` is whichever
   profile was made first, not whichever the user actually uses.
3. **`Local State` is written by a running Chrome and can be read mid-write.** A JSON parse
   error must not take down the app.

This module is pure: it takes a filesystem root and returns what was found. It never launches
anything and never writes. T3.2 does the launching, and it needs an answer from here that does
not include a profile whose folder is gone.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger(__name__)

# Chrome's own folder name for the first profile. It is a directory, not a synonym for "the one
# you use" - see `resolve_default`.
DEFAULT_DIR = "Default"


def _looks_like_profile_dir(name: str) -> bool:
    """Profile folders are `Default` or `Profile N`. Anything else is bookkeeping, not a profile."""
    if name == DEFAULT_DIR:
        return True
    return name.startswith("Profile ") and name.removeprefix("Profile ").strip().isdigit()


@dataclass(frozen=True)
class Profile:
    """One profile Chrome knows about."""

    directory: str  # what `--profile-directory=` takes, e.g. "Profile 1"
    name: str  # the display name the user chose, or a fallback
    available: bool = True  # whether the folder exists on disk right now

    @property
    def label(self) -> str:
        """What to show a person: the name, and the folder when they differ."""
        return self.name if self.name == self.directory else f"{self.name} ({self.directory})"


@dataclass(frozen=True)
class ChromeRoot:
    """A Chrome user-data directory and the profiles inside it."""

    path: Path
    profiles: tuple[Profile, ...] = field(default_factory=tuple)

    def by_directory(self, directory: str) -> Profile | None:
        wanted = directory.strip().lower()
        for profile in self.profiles:
            if profile.directory.lower() == wanted:
                return profile
        return None

    def all_named(self, name: str) -> tuple[Profile, ...]:
        """Every launchable profile with this display name, case-insensitively.

        Chrome does not require display names to be unique, and on real machines they are not:
        this project's own machine has two profiles named "Afjal", in `Default` and `Profile 5`,
        because one was made during setup and one was made later from the same Google account.
        A lookup that returns the first match silently picks one of two different browsers.
        """
        wanted = name.strip().lower()
        return tuple(p for p in self.profiles if p.available and p.name.lower() == wanted)

    def by_name(self, name: str) -> Profile | None:
        """The one launchable profile with this display name, or None if none *or several*.

        None for several as well as for none is deliberate. The caller then has to ask, or use a
        confirmation it already stored; continuing with the first match would open `Default` when
        the user meant `Profile 5`, and nothing would say so.

        Naming a deleted profile also resolves to None - Chrome would otherwise create a blank
        profile for a missing folder.
        """
        matches = self.all_named(name)
        return matches[0] if len(matches) == 1 else None


def _user_data_dirs() -> list[Path]:
    """Where Chrome keeps its user-data directory, per platform, most likely first.

    Chrome Stable, Beta and Dev share the same profile root on Windows; Chromium has its own.
    """
    home = Path.home()
    if sys.platform == "win32":
        local = Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local")
        return [local / "Google" / "Chrome" / "User Data",
                local / "Google" / "Chrome Beta" / "User Data",
                local / "Chromium" / "User Data"]
    if sys.platform == "darwin":
        support = home / "Library" / "Application Support"
        return [support / "Google" / "Chrome", support / "Chromium"]
    config = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    return [config / "google-chrome", config / "chromium"]


def find_roots() -> list[ChromeRoot]:
    """Every Chrome user-data directory that has at least one profile."""
    found: list[ChromeRoot] = []
    for path in _user_data_dirs():
        root = discover(path)
        if root is not None:
            found.append(root)
    return found


def read_local_state(root: Path) -> dict | None:
    """Parse `Local State`, or None when it is missing or unreadable.

    Returns None rather than raising: a missing file means "no Chrome here", and a malformed one
    means Chrome wrote it mid-read or the user edited it. Neither should stop the assistant from
    starting - it should mean "I could not find your Chrome profiles", which the caller can say.

    The encoding is pinned to utf-8 because Chrome writes it that way; on Windows the default
    would be cp1252, which turns a profile name containing an accent or Devanagari into mojibake
    that then fails to match what the user said.
    """
    state = root / "Local State"
    try:
        raw = state.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError as exc:
        log.warning("could not read %s: %s", state, exc)
        return None
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        log.debug("Local State at %s was not valid JSON: %s", state, exc)
        return None
    return data if isinstance(data, dict) else None


def discover(root: Path) -> ChromeRoot | None:
    """Read one user-data directory into a `ChromeRoot`, or None if there is nothing there.

    `available` is decided by the *folder*, not by `info_cache` - the first trap above. Trusting
    the cache alone offers profiles that launch into a blank new profile, which looks like a bug
    in the assistant rather than a stale entry in Chrome's file.
    """
    if not root.is_dir():
        return None
    data = read_local_state(root)
    profiles: list[Profile] = []
    info = (data.get("profile") or {}) if data else {}
    cache = info.get("info_cache") or {}
    if isinstance(cache, dict):
        for directory, entry in cache.items():
            if not isinstance(directory, str) or not _looks_like_profile_dir(directory):
                continue
            shown = str((entry or {}).get("name") or "").strip() if isinstance(entry, dict) else ""
            profiles.append(Profile(directory, shown or directory, available=(root / directory).is_dir()))
    last_used = info.get("last_used")
    if isinstance(last_used, str) and last_used and all(p.directory != last_used for p in profiles):
        # Chrome can remember a profile the cache omits (a cache reset, or one added by an
        # older Chrome). Its folder existing is what makes it real.
        if (root / last_used).is_dir():
            profiles.append(Profile(last_used, last_used))
    if not profiles:
        # No readable cache, but a Default folder is enough to know Chrome lives here.
        if not (root / DEFAULT_DIR).is_dir():
            return None
        profiles.append(Profile(DEFAULT_DIR, DEFAULT_DIR))
    profiles.sort(key=lambda p: (not p.available, p.directory != DEFAULT_DIR, p.directory))
    return ChromeRoot(root, tuple(profiles))


def resolve_default(root: ChromeRoot) -> tuple[Profile | None, bool]:
    """Which profile "my default" means, and whether that needed a guess.

    The second value is `ambiguous`, which is why this returns a tuple. The work order says:
    "'Default' means last used or marked default, confirmed once and remembered. Ask when
    ambiguous."

    One launchable profile is never ambiguous, whatever it is called. Several are, unless only
    one exists - and the folder named `Default` is a candidate rather than an answer, because it
    is the first-created profile, not the chosen one.
    """
    available = [p for p in root.profiles if p.available]
    if not available:
        return None, False
    if len(available) == 1:
        return available[0], False
    named = root.by_directory(DEFAULT_DIR)
    if named is not None and named.available:
        return named, True
    return available[0], True


def launchable(root: ChromeRoot) -> tuple[Profile, ...]:
    """Profiles whose folder exists: the only ones worth offering or launching."""
    return tuple(p for p in root.profiles if p.available)
