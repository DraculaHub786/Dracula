"""T3.4: the flagship sentence, end to end, in text mode.

"Dracula, open Chrome with default account and search kimi."

This is the stage's gate, so the test goes through the layers production uses rather than
testing them again separately: wake strips the name, the pack engine parses the rest, the
contract is built from the user's own words, the gate checks the tool against it, and the tool
runs against a fake launcher.

What the work order asks to be true, and why each one needs a test rather than a reading:

* **Contract effects are launch and navigate only.** If the contract also granted `click` or
  `type`, the gate would stop being a boundary. Asserted on the contract built from the sentence.
* **Exactly one launch call.** Two would mean the sentence was split into two commands and Chrome
  was started twice - the failure mode the pack comment describes, where `and` splits first.
* **Click and type are refused.** This is the sentence's real security property: a page reached
  by this launch cannot be clicked through on the same utterance.

The fake launcher is the same shape T3.2's tests use. Nothing here opens a browser.
"""

from __future__ import annotations

import asyncio

import pytest

from dracula import tools
from dracula.dracula.browser import aliases, launch, profiles
from dracula.dracula.contract import build_contract
from dracula.dracula.gate import check
from dracula.dracula.nlu.engine import Engine
from dracula.dracula.nlu.pack import load_all
from dracula.tools import profile_tools
from dracula.tools.registry import OFFERED
from dracula.wake import find_wake

SENTENCE = "Dracula, open Chrome with default account and search kimi"


@pytest.fixture(scope="module")
def engine() -> Engine:
    return Engine(load_all(OFFERED))


@pytest.fixture()
def fake_chrome(tmp_path, monkeypatch):
    exe = tmp_path / "chrome.exe"
    exe.write_bytes(b"")
    monkeypatch.setattr(launch, "chrome_executable", lambda: str(exe))
    calls: list[list[str]] = []

    def spawn(argv):
        calls.append(list(argv))
        return 4242

    monkeypatch.setattr(launch, "_spawn", spawn)
    return calls


def _chrome_tree(tmp_path, monkeypatch) -> None:
    """Two profiles, so "default account" has to mean something rather than being the only one."""
    root = tmp_path / "User Data"
    root.mkdir()
    import json
    (root / "Local State").write_text(json.dumps({"profile": {"info_cache": {
        "Default": {"name": "Afjal"},
        "Profile 1": {"name": "Work"},
    }}}), encoding="utf-8")
    (root / "Default").mkdir()
    (root / "Profile 1").mkdir()
    found = profiles.discover(root)
    monkeypatch.setattr(profiles, "find_roots", lambda: [found])


# -- the sentence is understood as one command -----------------------------------------------

def test_the_wake_word_is_stripped_and_the_request_survives():
    woke, request = find_wake(SENTENCE)
    assert woke is True
    assert request.strip().lower() == "open chrome with default account and search kimi"


def test_the_sentence_is_exactly_one_command(engine):
    """Two matches would start Chrome twice; zero would send it to the model."""
    found = engine.match_all("open chrome with default account and search kimi")
    print(f"\nmatches: {[(m.tool, m.args) for m in found]}")
    assert len(found) == 1
    assert found[0].tool == "browser_launch_profile"


def test_the_site_argument_is_a_name_not_a_domain(engine):
    """The pack must not carry hostnames: T3.3 put them in the table."""
    found = engine.match_all("open chrome with default account and search kimi")
    assert found[0].args["site"] == "kimi"
    assert "." not in found[0].args["site"]


# -- the contract grants launch and navigate, and nothing more --------------------------------

def test_the_contract_allows_navigation_and_not_clicking():
    contract = build_contract(SENTENCE)
    print(f"\neffects: {sorted(contract.allowed_effects)}")
    assert "navigate" in contract.allowed_effects
    assert "click" not in contract.allowed_effects
    assert "type" not in contract.allowed_effects


def test_the_gate_lets_the_launch_through():
    contract = build_contract(SENTENCE)
    verdict = check(contract, "browser_launch_profile", tools.effects_for("browser_launch_profile"))
    assert verdict.allowed, verdict.reason


@pytest.mark.parametrize("tool_name", ["browser_click", "browser_type", "ui_click", "ui_type"])
def test_the_gate_refuses_clicking_and_typing_on_the_same_sentence(tool_name):
    """The security property of this sentence: reading what opens needs a new request."""
    contract = build_contract(SENTENCE)
    verdict = check(contract, tool_name, tools.effects_for(tool_name))
    assert not verdict.allowed
    assert verdict.exceeded_contract
    print(f"\n{tool_name}: {verdict.reason}")


def test_saying_click_does_allow_clicking():
    """The refusal above is about this sentence, not a blanket ban - the gate is not over-strict."""
    contract = build_contract("open chrome and click the first result")
    assert "click" in contract.allowed_effects
    assert check(contract, "browser_click", tools.effects_for("browser_click")).allowed


# -- the tool does one launch, at the right place ---------------------------------------------

def test_the_whole_sentence_launches_chrome_once_at_kimi(tmp_path, monkeypatch, fake_chrome):
    _chrome_tree(tmp_path, monkeypatch)
    found = Engine(load_all(OFFERED)).match_all("open chrome with default account and search kimi")
    args = profile_tools.LaunchProfileArgs(**found[0].args)

    result = profile_tools.launch_profile_sync(args)

    assert len(fake_chrome) == 1, "T3.4: exactly one launch call"
    argv = fake_chrome[0]
    print(f"\nargv: {argv}")
    assert "--profile-directory=Default" in argv
    assert "https://kimi.moonshot.cn" in argv
    assert result["directory"] == "Default"
    assert not any(a.startswith("--remote-debugging") for a in argv)


def test_the_default_sentence_does_not_have_to_pick_a_profile(tmp_path, monkeypatch, fake_chrome):
    """`guessed` is False because the sentence said "default", so nothing needed choosing.

    With two profiles and no words to go on, T3.1's reader would report ambiguity. Saying
    "default account" settles it - which is the whole point of that phrase existing in the pack.
    """
    _chrome_tree(tmp_path, monkeypatch)
    args = profile_tools.LaunchProfileArgs(profile="default account", site="kimi")
    result = profile_tools.launch_profile_sync(args)
    assert result["guessed"] is False


def test_naming_a_profile_opens_that_one(tmp_path, monkeypatch, fake_chrome):
    _chrome_tree(tmp_path, monkeypatch)
    profile_tools.launch_profile_sync(profile_tools.LaunchProfileArgs(profile="Work"))
    assert "--profile-directory=Profile 1" in fake_chrome[0]


def test_an_unknown_site_is_refused_rather_than_guessed(tmp_path, monkeypatch, fake_chrome):
    _chrome_tree(tmp_path, monkeypatch)
    with pytest.raises(Exception) as caught:
        profile_tools.launch_profile_sync(profile_tools.LaunchProfileArgs(site="notarealsite"))
    assert "do not know" in str(caught.value)
    assert fake_chrome == [], "nothing may be launched for a site we cannot resolve"


def test_a_remembered_alias_wins_end_to_end(tmp_path, monkeypatch, fake_chrome):
    """Confirmed once, remembered, and then used - the T3.3 promise reaching the launch."""
    from dracula.memory import MemoryStore

    _chrome_tree(tmp_path, monkeypatch)
    memory = MemoryStore(tmp_path / "memory.db")
    try:
        aliases.remember(memory, "kimi", "https://kimi.internal.test")
        profile_tools.launch_profile_sync(
            profile_tools.LaunchProfileArgs(site="kimi"), memory=memory)
        assert "https://kimi.internal.test" in fake_chrome[0]
    finally:
        memory.close()


# -- nothing here is a stub --------------------------------------------------------------------

def test_the_tool_the_pack_names_is_reachable():
    """A pack naming an unreachable tool is the silent-failure class T2.3 exists to stop."""
    assert tools.resolve("browser_launch_profile") is not None
    assert "browser_launch_profile" in OFFERED


def test_the_async_tool_returns_the_same_thing(tmp_path, monkeypatch, fake_chrome):
    """The async wrapper must not be a second implementation with its own behaviour."""
    _chrome_tree(tmp_path, monkeypatch)
    result = asyncio.run(profile_tools.browser_launch_profile(
        profile_tools.LaunchProfileArgs(profile="default account", site="kimi")))
    assert result["url"] == "https://kimi.moonshot.cn"
    assert len(fake_chrome) == 1
