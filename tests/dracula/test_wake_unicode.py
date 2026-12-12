"""T2.1: the wake word and the tokeniser across scripts.

The bug this covers is not subtle once seen: ``re``'s ``\\w`` and ``str.isalnum()`` both treat a
Devanagari vowel sign as a word boundary, because matras are category ``Mn``/``Mc``. So the
transcript "ड्रैकुला Chrome खोलो" tokenised to ``ड``, ``र``, ``क``, ``ल`` - every vowel sign
dropped - and the name matcher, a frozenset of Latin spellings, could never fire.

The wake tests below are the work order's own acceptance cases. The tokeniser tests exist
because those cases would pass on a lucky regex; these pin the property that makes them work.
"""

from __future__ import annotations

import pytest

from dracula import wake
from dracula.dracula import languages as lang
from dracula.dracula import text as textlib
from dracula.dracula.names import WakeNames

# -- the work order's acceptance cases --------------------------------------------------------------

@pytest.mark.parametrize(("heard", "command"), [
    ("ड्रैकुला Chrome खोलो", "Chrome खोलो"),
    ("Dracula क्रोम खोलो", "क्रोम खोलो"),
    ("Dracula open Chrome", "open Chrome"),
])
def test_the_three_required_transcripts_wake_and_extract_the_command(heard, command):
    """T2.1 verbatim: exactly these three, with exactly these commands."""
    assert wake.find_wake(heard) == (True, command)


def test_hinglish_mixed_script_is_the_default_case():
    """The spec's own example, "Dracula, Chrome kholo aur volume kam karo", split in two."""
    assert wake.find_wake("Dracula Chrome kholo aur volume kam karo") == (
        True, "Chrome kholo aur volume kam karo")


# -- the name may appear anywhere ---------------------------------------------------------------

@pytest.mark.parametrize(("heard", "command"), [
    ("Chrome खोलो ड्रैकुला", "Chrome खोलो"),          # name last
    ("Hey Dracula, खोलो Chrome", "खोलो Chrome"),      # greeting, mixed script
    ("अरे ड्रैकुला खोलो Chrome", "खोलो Chrome"),      # Devanagari greeting stripped
    # Trailing punctuation is stripped from the command, as the inherited behaviour already did.
    ("Can you Dracula open Notepad?", "Can you open Notepad"),
])
def test_the_name_anywhere_in_the_sentence(heard, command):
    assert wake.find_wake(heard) == (True, command)


@pytest.mark.parametrize("name", ["ड्रैकुला", "ड्राकुला", "ड्रेकुला", "ड्रॅक्युला", "Dracula", "drakula"])
def test_the_spellings_the_spec_lists_all_wake(name):
    """SPEC names these variants; a speaker gets whichever one the speech model picks."""
    assert wake.find_wake(f"{name} open Chrome") == (True, "open Chrome")


# -- and must not fire on ordinary speech ---------------------------------------------------------

@pytest.mark.parametrize("heard", [
    "क्रोम खोलो", "open Chrome", "service is down", "Travis, open the door",
    "the harvest was good this year", "मुझे सर्विस सेंटर जाना है",
])
def test_ordinary_speech_does_not_wake(heard):
    """A false wake is worse than a miss: it interrupts, and acts on words never addressed to it."""
    assert wake.find_wake(heard) == (False, "")


# -- the tokeniser, which is what actually broke --------------------------------------------------

def test_a_devanagari_word_stays_one_token():
    tokens = [t.text for t in textlib.words("ड्रैकुला Chrome खोलो")]
    assert tokens == ["ड्रैकुला", "Chrome", "खोलो"]


def test_the_old_regex_would_have_split_the_word():
    """Documents the defect rather than trusting that it stays fixed: \\w breaks a word at a matra."""
    import re

    assert re.findall(r"\w+", "ड्रैकुला") == ["ड", "र", "क", "ल"]
    assert len(textlib.words("ड्रैकुला")) == 1


@pytest.mark.parametrize(("raw", "expected"), [
    ("ज़", "ज"),              # nukta removed
    ("खोलो।", "खोलो."),       # danda becomes a full stop
    ("५०", "50"),             # Devanagari digits
    ("don\u2019t", "don't"),  # curly apostrophe
])
def test_normalise_folds_equivalent_forms(raw, expected):
    assert textlib.normalise(raw) == expected


def test_skeleton_is_the_consonant_frame():
    """"ड्रैकुला" and "ड्राकुला" are the same sound; the skeleton is what makes that comparable."""
    assert textlib.skeleton("ड्रैकुला") == textlib.skeleton("ड्राकुला")
    assert textlib.skeleton("ड्रैकुला") == "डरकल"
    assert textlib.skeleton("Dracula") == "dracula"


def test_normalise_phrase_is_unicode_aware():
    """It used to be ``[A-Za-z]+``, so a Devanagari alias could never be stored or matched."""
    assert wake.normalise_phrase("  ड्रैकुला,  Chrome! ") == "ड्रैकुला chrome"
    assert wake.normalise_phrase("  Jar,  Vis! ") == "jar vis"


# -- the name vocabulary -------------------------------------------------------------------------

def test_both_builtin_names_stay_accepted():
    """Switching the name to Dracula must not stop Jarvis working while the user still says the old one."""
    names = WakeNames.from_setting("Dracula")
    assert names.matches("Jarvis") and names.matches("Dracula")


def test_a_custom_name_is_accepted_alongside_the_builtins():
    names = WakeNames.from_setting("Nova")
    assert names.matches("nova") and names.matches("jarvis")


def test_the_default_dotted_name_cleans_to_a_joinable_word():
    """The default setting is "J.A.R.V.I.S"; the dots must not leave it unmatchable."""
    assert "jarvis" in WakeNames.from_setting("J.A.R.V.I.S").names


@pytest.mark.parametrize(("first", "second", "span"), [
    ("dra", "cula", 2), ("jar", "vis", 2), ("jar", "of", 0),
])
def test_a_name_split_across_two_words(first, second, span):
    assert WakeNames.from_setting("").split_span(first, second) == span


# -- language selection (T2.1's model half; T2.2 and T2.4 build on it) ----------------------------

@pytest.mark.parametrize(("model", "preference", "expected"), [
    ("base.en", "hi", "en"),      # an English-only model cannot be asked for Hindi
    ("small", "hi", "hi"),        # a multilingual one is told
    ("small", "auto", None),      # and may detect when nothing is preferred
    ("base.en", "auto", "en"),
])
def test_request_language_respects_what_the_model_can_accept(model, preference, expected):
    assert lang.request_language(model, preference) == expected


def test_switching_to_hindi_swaps_an_english_only_model():
    """Leaving base.en loaded for a Hindi user looks exactly like the wake word being broken."""
    assert lang.english_only("base.en")
    assert not lang.english_only(lang.resolve_model("hi", "base.en"))


def test_english_keeps_the_configured_model():
    assert lang.resolve_model("en", "base.en") == "base.en"


def test_reply_comes_back_in_the_language_that_was_spoken():
    """T2.4: the reply language follows the utterance, not only the setting."""
    assert lang.reply_language("en", "hi") == "hi"
    assert lang.reply_language("hi", "") == "hi"
    assert lang.reply_language("en", "fr") == "en"  # an unsupported detection falls back


def test_devanagari_script_narrows_to_indic_without_guessing():
    """Hindi, Marathi and Bhojpuri share a script; picking one wrongly would pick the wrong voice."""
    assert "hi" in lang.script_suggests("ड्रैकुला Chrome खोलो")
    assert lang.script_suggests("Dracula open Chrome") == ()


def test_an_unknown_language_code_falls_back_rather_than_raising():
    """A hand-edited settings file must not stop the assistant speaking."""
    assert lang.language("klingon").code == "en"
    assert lang.language("HI-in").code == "hi"
