"""T7.1: push-to-talk is a state machine, so test the machine.

Hold-to-talk is easy to write in a way that looks right and is not: a listener that fires on every
poll opens the microphone twenty times a second; one that ignores the release never sends anything;
one that accepts a 40 ms tap sends room noise to the recogniser. None of that is observable through
a real keyboard, which is why `PushToTalk.poll` takes `(down, now)` and returns an action.

The chord parser is tested for the same reason: a chord the user typed as "ctrl" alone would open
the microphone every time they pressed ctrl to copy, and that has to be refused when the setting is
written rather than discovered in use.
"""

from __future__ import annotations

import pytest

from dracula.dracula import keystate, ptt

# -- the state machine ----------------------------------------------------------------------------

def test_pressing_opens_the_microphone_once():
    machine = ptt.PushToTalk()
    assert machine.poll(True, 0.0) == ptt.Transition("started")
    assert machine.held is True


def test_still_held_reports_nothing():
    """Twenty polls a second must not be twenty starts - that would reopen the mic repeatedly."""
    machine = ptt.PushToTalk()
    machine.poll(True, 0.0)
    for tick in range(1, 40):
        assert machine.poll(True, tick * 0.05) is None


def test_releasing_after_a_real_hold_finishes():
    machine = ptt.PushToTalk()
    machine.poll(True, 0.0)
    done = machine.poll(False, 1.5)
    assert done is not None
    assert done.action == "finished"
    assert done.held_s == pytest.approx(1.5)
    assert machine.held is False


def test_a_tap_is_too_short_to_be_an_utterance():
    """A bumped chord sends room noise, and a recogniser will sometimes turn that into words."""
    machine = ptt.PushToTalk()
    machine.poll(True, 0.0)
    done = machine.poll(False, 0.08)
    assert done is not None
    assert done.action == "too_short"
    assert machine.held is False


def test_a_hold_exactly_at_the_minimum_counts():
    machine = ptt.PushToTalk(min_hold_s=0.25)
    machine.poll(True, 0.0)
    assert machine.poll(False, 0.25) == ptt.Transition("finished", 0.25)


def test_releasing_without_pressing_reports_nothing():
    machine = ptt.PushToTalk()
    assert machine.poll(False, 0.0) is None


def test_a_second_hold_after_a_finished_one_starts_again():
    machine = ptt.PushToTalk()
    machine.poll(True, 0.0)
    machine.poll(False, 1.0)
    assert machine.poll(True, 2.0).action == "started"


def test_held_for_reports_the_running_time():
    machine = ptt.PushToTalk()
    assert machine.held_for(5.0) == 0.0
    machine.poll(True, 4.0)
    assert machine.held_for(5.5) == pytest.approx(1.5)


def test_reset_forgets_an_open_hold():
    """Switching the setting off mid-hold must not leave a hold running from a stale timestamp."""
    machine = ptt.PushToTalk()
    machine.poll(True, 0.0)
    machine.reset()
    assert machine.held is False
    assert machine.poll(True, 100.0).action == "started"


def test_a_negative_minimum_hold_is_refused():
    with pytest.raises(ValueError, match="cannot be negative"):
        ptt.PushToTalk(min_hold_s=-1)


# -- the chord ------------------------------------------------------------------------------------

def test_a_modifier_plus_space_parses():
    assert keystate.parse("Ctrl + Space") == frozenset({"ctrl", "space"})


def test_aliases_and_case_are_folded():
    assert keystate.parse("CONTROL+shift+D") == frozenset({"ctrl", "shift", "d"})


def test_modifiers_only_are_refused():
    """ctrl alone is how a person copies text; the microphone must not open for that."""
    with pytest.raises(keystate.ChordError, match="only modifier"):
        keystate.parse("ctrl")


def test_an_empty_chord_is_refused():
    with pytest.raises(keystate.ChordError, match="cannot be empty"):
        keystate.parse("   ")


def test_an_unknown_key_is_named():
    with pytest.raises(keystate.ChordError, match="unknown key"):
        keystate.parse("ctrl+banana")


def test_a_repeated_key_is_refused():
    with pytest.raises(keystate.ChordError, match="same key twice"):
        keystate.parse("ctrl+ctrl")


def test_describe_puts_modifiers_first():
    assert keystate.describe(frozenset({"space", "shift", "ctrl"})) == "ctrl+shift+space"


def test_a_bare_key_is_allowed_because_holding_f12_is_harmless():
    """A key with no modifier is fine when nothing else uses it. f13 is not in the table - the
    function keys stop at f12 - which is why this names f12 rather than something that looks
    more exotic."""
    assert keystate.parse("f12") == frozenset({"f12"})
    assert keystate.codes_for(frozenset({"f12"})) == (0x7B,)


def test_codes_match_the_win32_table():
    """The table is data, not a platform call, so this is checkable on any runner."""
    assert keystate.codes_for(frozenset({"ctrl", "space"})) == (0x11, 0x20)


def test_codes_are_in_a_stable_order():
    """Polling order is irrelevant, but a set would make the tuple unstable and the test flaky."""
    assert keystate.codes_for(frozenset({"space", "ctrl"})) == keystate.codes_for(frozenset({"ctrl", "space"}))
