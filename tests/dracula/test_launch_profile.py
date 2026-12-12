"""T3.2: open the user's own Chrome on a chosen profile, and prove it politely.

The tool has two halves and only one is testable in the usual way. The *decision* - which profile,
whether it was a guess, whether a name is ambiguous - is pure and covered thoroughly. The *launch*
is a `subprocess.Popen` of a real browser, so it takes a fake launcher: a callable that records its
argv and returns a pid. That is the "test with a fake launcher" the work order asks for.

Three things are asserted structurally rather than by reading the code, because they are the parts
that would fail loudly in production and quietly in review:

1. **No debugging port.** The argv is inspected, not trusted. `--remote-debugging-port` is what
   would let Dracula drive the window, and the tool exists to *not* do that.
2. **Never kills Chrome.** Asserted by searching the module source for a terminate call, so a
   future edit cannot add one quietly.
3. **A duplicate profile name does not resolve.** Chrome allows two profiles to share a name, and
   the real machine has two called "Afjal". Picking the first would open the wrong browser.
"""

from __future__ import annotations

import asyncio
import inspect
import json
from pathlib import Path

import pytest

from dracula.dracula.browser import launch, profiles
from dracula.tools import profile_tools
from dracula.tools.registry import ToolError


def _root(tmp_path: Path, cache: dict, folders: tuple[str, ...] = ()) -> profiles.ChromeRoot:
    root = tmp_path / "User Data"
    root.mkdir()
    (root / "Local State").write_text(json.dumps({"profile": {"info_cache": cache}}), encoding="utf-8")
    for folder in folders:
        (root / folder).mkdir()
    found = profiles.discover(root)
    assert found is not None
    return found


@pytest.fixture()
def fake_chrome(tmp_path, monkeypatch):
    """A Chrome that exists, and a spawn that records instead of running."""
    exe = tmp_path / "chrome.exe"
    exe.write_bytes(b"")
    monkeypatch.setattr(launch, "chrome_executable", lambda: str(exe))
    calls: list[list[str]] = []

    def spawn(argv):
        calls.append(list(argv))
        return 4242

    return calls, spawn


# -- the command line -----------------------------------------------------------------------------

def test_the_argv_names_the_profile_and_never_a_debugging_port():
    plan = launch.build_plan("Profile 1", "https://kimi.moonshot.cn", executable="/x/chrome.exe")
    argv = plan.argv()
    print("\nargv:", argv)
    assert argv[0] == "/x/chrome.exe"
    assert "--profile-directory=Profile 1" in argv
    assert "https://kimi.moonshot.cn" in argv
    assert not any(a.startswith("--remote-debugging") for a in argv)


def test_a_url_that_looks_like_a_flag_stays_one_argument():
    """A list argv is what makes this true; a string command line would re-split it."""
    plan = launch.build_plan("Default", "https://example.com/?q=--remote-debugging-port=9222",
                             executable="/x/chrome.exe")
    argv = plan.argv()
    assert sum(a.startswith("--remote-debugging") for a in argv) == 0
    assert "https://example.com/?q=--remote-debugging-port=9222" in argv


def test_a_profile_directory_cannot_smuggle_an_extra_flag():
    for bad in ("", "  ", "-Default", "Profile 1 --remote-debugging-port=9222", "a=b", "Pro/file"):
        with pytest.raises(ValueError):
            launch.build_plan(bad, executable="/x/chrome.exe")


def test_a_space_in_the_profile_directory_is_allowed():
    """The guard must not break the real value. Chrome's second profile folder is literally
    "Profile 1", and an earlier version of the check rejected every profile with a space in it -
    the tests caught it, not a user."""
    plan = launch.build_plan("Profile 1", executable="/x/chrome.exe")
    assert "--profile-directory=Profile 1" in plan.argv()


def test_only_http_urls_are_accepted():
    for bad in ("file:///C:/Windows", "javascript:alert(1)", "chrome://settings", "kimi"):
        with pytest.raises(ValueError):
            launch.build_plan("Default", bad, executable="/x/chrome.exe")


def test_no_url_means_just_open_the_browser():
    argv = launch.build_plan("Default", executable="/x/chrome.exe").argv()
    assert argv == ["/x/chrome.exe", "--profile-directory=Default"]


def test_launch_refuses_when_chrome_is_not_installed():
    with pytest.raises(FileNotFoundError):
        launch.launch(launch.LaunchPlan("", "Default", ""))


def test_launch_uses_the_injected_launcher_and_reports_what_it_started(fake_chrome):
    calls, spawn = fake_chrome
    plan = launch.build_plan("Profile 1", "https://example.com")
    result = launch.launch(plan, spawn=spawn)
    assert len(calls) == 1
    assert result["pid"] == 4242
    assert result["profile"] == "Profile 1"
    assert result["url"] == "https://example.com"


def test_the_module_never_terminates_a_process():
    """T3.2 says never kill Chrome. Asserted against the source so a later edit is caught."""
    source = inspect.getsource(launch)
    for forbidden in (".kill(", ".terminate(", "taskkill", "os.kill"):
        assert forbidden not in source, forbidden


# -- choosing the profile -------------------------------------------------------------------------

def test_no_name_opens_the_default_and_flags_it_as_a_guess(tmp_path):
    root = _root(tmp_path, {"Default": {"name": "Personal"}, "Profile 1": {"name": "Work"}},
                 ("Default", "Profile 1"))
    chosen, ambiguous = profile_tools.choose_profile(root, "")
    assert chosen.directory == "Default"
    assert ambiguous is True


def test_a_unique_name_resolves_and_is_not_a_guess(tmp_path):
    root = _root(tmp_path, {"Default": {"name": "Personal"}, "Profile 1": {"name": "Work"}},
                 ("Default", "Profile 1"))
    chosen, ambiguous = profile_tools.choose_profile(root, "Work")
    assert chosen.directory == "Profile 1"
    assert ambiguous is False


def test_a_duplicate_name_is_refused_rather_than_picked(tmp_path):
    """The case the real machine has: two profiles both called "Afjal"."""
    root = _root(tmp_path, {"Default": {"name": "Afjal"}, "Profile 5": {"name": "Afjal"}},
                 ("Default", "Profile 5"))
    with pytest.raises(ToolError) as caught:
        profile_tools.choose_profile(root, "Afjal")
    assert "more than one" in str(caught.value)
    assert "Profile 5" in str(caught.value)


def test_a_folder_name_always_works_even_when_the_display_name_is_duplicated(tmp_path):
    """The escape hatch the error message points at: name the folder instead."""
    root = _root(tmp_path, {"Default": {"name": "Afjal"}, "Profile 5": {"name": "Afjal"}},
                 ("Default", "Profile 5"))
    chosen, ambiguous = profile_tools.choose_profile(root, "Profile 5")
    assert chosen.directory == "Profile 5"
    assert ambiguous is False


def test_a_deleted_profile_is_refused(tmp_path):
    root = _root(tmp_path, {"Default": {"name": "Personal"}, "Profile 1": {"name": "Gone"}}, ("Default",))
    with pytest.raises(ToolError) as caught:
        profile_tools.choose_profile(root, "Gone")
    message = str(caught.value).lower()
    assert "no longer exists" in message or "no chrome profile matches" in message


def test_an_unknown_name_lists_what_is_available(tmp_path):
    root = _root(tmp_path, {"Default": {"name": "Personal"}, "Profile 1": {"name": "Work"}},
                 ("Default", "Profile 1"))
    with pytest.raises(ToolError) as caught:
        profile_tools.choose_profile(root, "Nonsense")
    message = str(caught.value)
    assert "Personal" in message and "Work" in message


# -- the tool -------------------------------------------------------------------------------------

def test_the_tool_launches_once_and_reports_the_profile(tmp_path, monkeypatch, fake_chrome):
    calls, spawn = fake_chrome
    root = _root(tmp_path, {"Default": {"name": "Personal"}, "Profile 1": {"name": "Work"}},
                 ("Default", "Profile 1"))
    monkeypatch.setattr(profiles, "find_roots", lambda: [root])
    monkeypatch.setattr(launch, "_spawn", spawn)

    result = asyncio.run(profile_tools.browser_launch_profile(
        profile_tools.LaunchProfileArgs(profile="Work", url="https://kimi.moonshot.cn")))

    assert len(calls) == 1, "T3.4: exactly one launch call"
    assert result["directory"] == "Profile 1"
    assert result["guessed"] is False
    assert result["url"] == "https://kimi.moonshot.cn"


def test_the_tool_refuses_when_chrome_is_absent(tmp_path, monkeypatch):
    monkeypatch.setattr(profiles, "find_roots", list)
    with pytest.raises(ToolError) as caught:
        asyncio.run(profile_tools.browser_launch_profile(profile_tools.LaunchProfileArgs()))
    assert "not appear to be installed" in str(caught.value)


def test_the_tool_rejects_a_bad_url_before_starting_anything(tmp_path, monkeypatch, fake_chrome):
    calls, spawn = fake_chrome
    root = _root(tmp_path, {"Default": {"name": "Personal"}}, ("Default",))
    monkeypatch.setattr(profiles, "find_roots", lambda: [root])
    monkeypatch.setattr(launch, "_spawn", spawn)
    with pytest.raises(ToolError):
        asyncio.run(profile_tools.browser_launch_profile(
            profile_tools.LaunchProfileArgs(url="file:///C:/Windows/System32")))
    assert calls == [], "nothing may be started when the URL is refused"


def test_the_tool_is_offered_and_declares_only_navigate():
    from dracula import tools
    assert tools.resolve("browser_launch_profile") is not None
    assert tools.effects_for("browser_launch_profile") == frozenset({"read", "navigate"})
