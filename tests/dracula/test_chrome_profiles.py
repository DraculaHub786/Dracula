"""T3.1: reading which Chrome profiles exist, and which one is "mine".

The input is a JSON file Chrome owns and rewrites. Three things about it are easy to get wrong
in opposite directions, and each has a test here:

- Trusting `info_cache` alone offers a profile whose folder was deleted. Launching it makes
  Chrome *create* a blank profile, so the user asks for their work account and gets an empty
  browser. `available` is decided by the folder.
- Reading the file as the platform default encoding turns a Hindi or accented profile name into
  mojibake on Windows, which then never matches what the user said.
- Treating the folder named `Default` as "the profile I use" is a guess, and the work order says
  to ask rather than guess when there is more than one.

The fixtures are written by the tests rather than committed, so what each test depends on is
visible in the test that depends on it.
"""

from __future__ import annotations

import json
from pathlib import Path

from dracula.dracula.browser import profiles


def _root(tmp_path: Path, cache: dict, folders: tuple[str, ...] = (), last_used: str | None = None) -> Path:
    """Build a user-data directory: a `Local State` and whichever profile folders exist."""
    root = tmp_path / "User Data"
    root.mkdir()
    state: dict = {"profile": {"info_cache": cache}}
    if last_used:
        state["profile"]["last_used"] = last_used
    (root / "Local State").write_text(json.dumps(state), encoding="utf-8")
    for folder in folders:
        (root / folder).mkdir()
    return root


# -- reading the file -----------------------------------------------------------------------------

def test_a_missing_local_state_is_none_not_an_error(tmp_path):
    """No Chrome installed is a normal answer, not a crash."""
    assert profiles.read_local_state(tmp_path) is None


def test_malformed_json_is_none(tmp_path):
    """Chrome rewrites this file while running; a half-written read must not raise."""
    (tmp_path / "Local State").write_text('{"profile": {"info_ca', encoding="utf-8")
    assert profiles.read_local_state(tmp_path) is None


def test_a_json_array_is_not_accepted(tmp_path):
    """Valid JSON that is not the shape Chrome writes is still unusable."""
    (tmp_path / "Local State").write_text("[1, 2, 3]", encoding="utf-8")
    assert profiles.read_local_state(tmp_path) is None


def test_profile_names_are_read_as_utf8(tmp_path):
    """A Devanagari profile name must survive the read. On Windows the default codec is cp1252,
    which turns this into mojibake that can never match what the user said."""
    root = _root(tmp_path, {"Default": {"name": "काम"}}, folders=("Default",))
    found = profiles.discover(root)
    assert found is not None
    assert found.by_directory("Default").name == "काम"


# -- discovery ------------------------------------------------------------------------------------

def test_profiles_come_from_info_cache_with_their_names(tmp_path):
    root = _root(tmp_path, {"Default": {"name": "Personal"}, "Profile 1": {"name": "Work"}},
                 folders=("Default", "Profile 1"))
    found = profiles.discover(root)
    assert found is not None
    assert {p.directory for p in found.profiles} == {"Default", "Profile 1"}
    assert found.by_name("work").directory == "Profile 1"


def test_a_profile_whose_folder_is_gone_is_marked_unavailable(tmp_path):
    """The first trap: `info_cache` lists a profile chrome://settings already deleted.

    It stays in the list, because the caller may want to say "that profile no longer exists"
    rather than "no such profile"; but it is not `available`, so it cannot be launched into a
    blank new profile by accident.
    """
    root = _root(tmp_path, {"Default": {"name": "Personal"}, "Profile 1": {"name": "Gone"}},
                 folders=("Default",))
    found = profiles.discover(root)
    assert found is not None
    assert found.by_directory("Profile 1").available is False
    assert [p.directory for p in profiles.launchable(found)] == ["Default"]


def test_by_name_never_returns_an_unavailable_profile(tmp_path):
    """Naming a deleted profile must not resolve, or Chrome would create an empty one."""
    root = _root(tmp_path, {"Default": {"name": "Personal"}, "Profile 1": {"name": "Gone"}},
                 folders=("Default",))
    found = profiles.discover(root)
    assert found.by_name("Gone") is None


def test_two_profiles_with_the_same_name_are_not_silently_one(tmp_path):
    """Chrome does not require unique display names, and this project's own machine has two
    profiles called "Afjal" (`Default` and `Profile 5`).

    Returning the first match would open the wrong browser with no indication. `by_name` returns
    None so the caller has to ask or use a confirmation it stored, and `all_named` exposes both
    so it can offer them.
    """
    root = _root(tmp_path, {"Default": {"name": "Afjal"}, "Profile 5": {"name": "Afjal"}},
                 folders=("Default", "Profile 5"))
    found = profiles.discover(root)
    assert found.by_name("Afjal") is None
    assert {p.directory for p in found.all_named("Afjal")} == {"Default", "Profile 5"}


def test_a_unique_name_still_resolves_through_all_named(tmp_path):
    """The duplicate rule must not break the ordinary case."""
    root = _root(tmp_path, {"Default": {"name": "Personal"}, "Profile 1": {"name": "Work"}},
                 folders=("Default", "Profile 1"))
    found = profiles.discover(root)
    assert found.by_name("Work").directory == "Profile 1"
    assert found.all_named("Work") == (found.by_directory("Profile 1"),)


def test_non_profile_folders_in_the_cache_are_ignored(tmp_path):
    """`info_cache` can carry bookkeeping keys. They are not launchable profiles."""
    root = _root(tmp_path, {"Default": {"name": "Personal"}, "Guest Profile": {"name": "Guest"},
                            "System Profile": {"name": "System"}}, folders=("Default",))
    found = profiles.discover(root)
    assert [p.directory for p in found.profiles] == ["Default"]


def test_a_missing_name_falls_back_to_the_folder(tmp_path):
    root = _root(tmp_path, {"Default": {}}, folders=("Default",))
    found = profiles.discover(root)
    assert found.by_directory("Default").name == "Default"


def test_no_local_state_but_a_default_folder_still_finds_chrome(tmp_path):
    """A fresh Chrome may not have written `Local State` yet, but it has made `Default`."""
    root = tmp_path / "User Data"
    (root / "Default").mkdir(parents=True)
    found = profiles.discover(root)
    assert found is not None
    assert [p.directory for p in found.profiles] == ["Default"]


def test_a_directory_without_chrome_is_none(tmp_path):
    root = tmp_path / "User Data"
    root.mkdir()
    assert profiles.discover(root) is None


def test_a_nonexistent_root_is_none(tmp_path):
    assert profiles.discover(tmp_path / "nope") is None


def test_available_profiles_sort_before_unavailable_ones(tmp_path):
    """The first thing a caller shows a person should be something they can actually open."""
    root = _root(tmp_path, {"Default": {"name": "Personal"}, "Profile 1": {"name": "Gone"}},
                 folders=("Default",))
    found = profiles.discover(root)
    assert found.profiles[0].available is True
    assert found.profiles[-1].available is False


def test_last_used_can_name_a_profile_the_cache_omits(tmp_path):
    """A cache reset must not hide the profile Chrome itself says it used last."""
    root = _root(tmp_path, {"Default": {"name": "Personal"}}, folders=("Default", "Profile 1"),
                 last_used="Profile 1")
    found = profiles.discover(root)
    assert found.by_directory("Profile 1") is not None
    assert found.by_directory("Profile 1").available is True


def test_last_used_pointing_at_a_missing_folder_adds_nothing(tmp_path):
    root = _root(tmp_path, {"Default": {"name": "Personal"}}, folders=("Default",),
                 last_used="Profile 9")
    found = profiles.discover(root)
    assert found.by_directory("Profile 9") is None


# -- which one is "mine" --------------------------------------------------------------------------

def test_one_profile_is_never_ambiguous(tmp_path):
    root = _root(tmp_path, {"Default": {"name": "Personal"}}, folders=("Default",))
    found = profiles.discover(root)
    chosen, ambiguous = profiles.resolve_default(found)
    assert chosen.directory == "Default"
    assert ambiguous is False


def test_several_profiles_are_ambiguous_even_when_one_is_called_default(tmp_path):
    """The work order says ask when ambiguous. `Default` is the first-created folder, not the
    chosen profile, so preferring it is still a guess - and the caller is told it is one."""
    root = _root(tmp_path, {"Default": {"name": "Personal"}, "Profile 1": {"name": "Work"}},
                 folders=("Default", "Profile 1"))
    found = profiles.discover(root)
    chosen, ambiguous = profiles.resolve_default(found)
    assert chosen.directory == "Default"  # the best single guess
    assert ambiguous is True  # ...and the caller must confirm it


def test_no_launchable_profile_resolves_to_nothing(tmp_path):
    root = _root(tmp_path, {"Profile 1": {"name": "Gone"}}, folders=())
    found = profiles.discover(root)
    assert profiles.resolve_default(found) == (None, False)


def test_ambiguous_without_a_default_folder_still_picks_one(tmp_path):
    """Profiles can be renamed. With no `Default`, one is picked and flagged, not refused."""
    root = tmp_path / "User Data"
    (root / "Profile 1").mkdir(parents=True)
    (root / "Profile 2").mkdir()
    (root / "Local State").write_text(json.dumps(
        {"profile": {"info_cache": {"Profile 1": {"name": "A"}, "Profile 2": {"name": "B"}}}}),
        encoding="utf-8")
    found = profiles.discover(root)
    chosen, ambiguous = profiles.resolve_default(found)
    assert chosen is not None
    assert ambiguous is True


# -- labels ---------------------------------------------------------------------------------------

def test_label_shows_the_folder_only_when_it_adds_something():
    assert profiles.Profile("Default", "Default").label == "Default"
    assert profiles.Profile("Profile 1", "Work").label == "Work (Profile 1)"


def test_lookup_is_case_insensitive():
    """The user says "work", Windows may store "Work", and neither should need exact case."""
    root = profiles.ChromeRoot(Path("/x"), (profiles.Profile("Profile 1", "Work"),))
    assert root.by_name("WORK") is not None
    assert root.by_directory("profile 1") is not None
