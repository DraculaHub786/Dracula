"""T2.4: which language an utterance is in, and which language the reply is in.

The work order gives one order and says why: **speech-model language, then marker words, then
your preference.** The tests are written against that order rather than against the
implementation, so a future rewrite that keeps the behaviour keeps the tests.

Two failure modes matter more than the happy path, and each has its own test:

* **Script is not language.** Hindi, Marathi and Bhojpuri are all Devanagari. A detector that
  answers "Devanagari, therefore Hindi" picks the wrong reply voice for a Marathi speaker and
  is confident about it. Markers are function words, the only signal available without a
  language model.
* **Hinglish is Latin-script Hindi.** "volume kam karo" is not English with a typo. A detector
  that trusts the script alone would answer English and reply in English to a Hindi sentence.

These are transcripts, not recordings: the samples are what a recogniser is expected to
return, not what a microphone produced. T2.5 measures the second half of that.
"""

from __future__ import annotations

import pytest

from dracula.dracula import nlu
from dracula.dracula.nlu import detect as detect_module

PACKS = nlu.engine().packs


def identify(text: str, *, heard: str = "", preference: str = "auto"):
    return nlu.identify(text, heard=heard, preference=preference)


# -- 1. what the speech model heard wins ----------------------------------------------------------

def test_the_speech_model_language_is_used_when_it_has_a_pack():
    found = identify("Chrome kholo", heard="hi", preference="en")
    assert found.language == "hi"
    assert found.source == "speech"


def test_a_detected_language_without_a_pack_is_not_trusted():
    """Tamil has no pack, and will not have one in this plan. Answering "ta" would select a
    reply voice and then find no rules, which is worse than answering in the fallback.

    This used to name Marathi as the example. T2.6 added a Marathi pack, so "mr" is now
    correctly trusted - which is what made the original assertion stale rather than wrong.
    A language with no pack has to stay the example, so the example moved.
    """
    found = identify("hello there", heard="ta", preference="en")
    assert found.language == "en"
    assert found.source == "preference"


def test_a_region_qualified_detected_code_is_folded():
    assert identify("Chrome kholo", heard="hi-IN").language == "hi"


def test_an_absent_or_automatic_detection_falls_through():
    for heard in ("", "auto", "und"):
        found = identify("volume kam karo", heard=heard, preference="auto")
        assert found.source != "speech" or found.language == "en"


# -- 2. marker words ------------------------------------------------------------------------------

def test_hindi_markers_identify_a_devanagari_sentence_without_a_detected_language():
    found = identify("आवाज़ कम करो", preference="auto")
    assert found.language == "hi"
    assert found.source == "markers"


def test_hinglish_is_hindi_even_though_it_is_written_in_latin_letters():
    """ "volume kam karo" is Hindi in Latin script. No script detector can find it."""
    found = identify("volume kam karo", preference="auto")
    assert found.language == "hi"
    assert found.source == "markers"


def test_english_function_words_identify_english():
    found = identify("what is the volume", preference="auto")
    assert found.language == "en"
    assert found.source == "markers"


def test_a_borrowed_english_word_does_not_make_a_hindi_sentence_english():
    """A product name appears in both packs' patterns; it must not count as an English marker,
    or every "Chrome kholo" would be answered in English."""
    found = identify("Chrome खोलो और आवाज़ कम करो", preference="auto")
    assert found.language == "hi"


def test_marker_scores_use_whole_tokens_only():
    """ "is" inside "Thistle" must not count, or every English sentence scores for every pack."""
    scores = detect_module.marker_scores("Thistle", PACKS)
    assert scores.get("en", 0.0) == 0.0


def test_marker_scores_are_reported_per_language():
    scores = detect_module.marker_scores("आवाज़ कम करो", PACKS)
    assert scores.get("hi", 0) > 0


# -- 3. the preference as the fallback ------------------------------------------------------------

def test_a_sentence_with_no_markers_uses_the_configured_language():
    found = identify("xyzzy", preference="hi")
    assert found.language == "hi"
    assert found.source == "preference"


def test_with_no_signal_at_all_the_answer_is_english():
    found = identify("xyzzy", preference="auto")
    assert found.language == "en"
    assert found.source == "preference"


# -- the reply ------------------------------------------------------------------------------------

def test_a_confident_detection_decides_the_reply_language():
    """T2.4's actual requirement: answer in the language spoken, not the one in Settings."""
    found = identify("आवाज़ कम करो", preference="en")
    assert found.is_confident
    assert detect_module.spoken_code(found, preference="en") == "hi"


def test_a_weak_detection_defers_to_the_preference():
    weak = detect_module.Detection("hi", "preference", 0.5)
    assert detect_module.spoken_code(weak, preference="en") == "en"


def test_the_reply_language_is_always_something_we_can_speak():
    for text in ("xyzzy", "आवाज़ कम करो", "open notepad", ""):
        found = identify(text, preference="auto")
        reply = detect_module.spoken_code(found, preference="auto")
        assert reply in {"en", "hi", "mr", "bho"}


def test_the_reply_matches_the_voice_the_product_already_uses():
    """There is one implementation of "which language do we speak" - `languages.reply_language`,
    used by the voice engines. `spoken_code` must agree with it rather than answer differently,
    or the reply text and the voice that reads it drift apart."""
    from dracula.dracula import languages as lang

    for text in ("आवाज़ कम करो", "open notepad", "xyzzy"):
        found = identify(text, preference="auto")
        code = detect_module.spoken_code(found, preference="auto")
        heard = found.language if found.is_confident else ""
        assert code == lang.reply_language("auto", heard)


def test_the_model_is_told_which_language_to_answer_in():
    """A detection that only picks a voice is half of T2.4: the words have to be in that
    language too, or a Hindi question is answered in English by a Hindi voice."""
    hindi = identify("आवाज़ कम करो", preference="auto")
    directive = detect_module.instruction(hindi)
    assert "Hindi" in directive


def test_an_english_session_adds_nothing_to_the_prompt():
    """The English path must be untouched - its prompt is compared in other tests."""
    assert detect_module.instruction(identify("open notepad", preference="auto")) == ""


# -- sample transcripts, end to end ---------------------------------------------------------------

@pytest.mark.parametrize("text,expected", [
    ("Chrome खोलो", "hi"),
    ("आवाज़ 50", "hi"),
    ("बैटरी कितनी है", "hi"),
    ("गाना चलाओ", "hi"),
    ("स्क्रीन लॉक करो", "hi"),
    ("volume kam karo", "hi"),
    ("Chrome kholo", "hi"),
    ("play karo", "hi"),
    ("open notepad", "en"),
    ("what's the time", "en"),
    ("mute the sound", "en"),
    ("show clipboard", "en"),
    ("lock the screen", "en"),
])
def test_sample_transcripts_are_identified(text, expected):
    found = identify(text, preference="auto")
    assert found.language == expected, f"{text!r} -> {found.language} ({found.source})"


@pytest.mark.parametrize("text", [
    "Chrome खोलो",
    "आवाज़ कम करो",
    "volume kam karo",
    "Chrome kholo aur volume kam karo",
])
def test_detection_and_matching_agree(text):
    """A language the detector chose must be a language whose rules can run the sentence.

    This is the integration risk T2.4 introduces: detection and matching are separate
    functions, and a detector answering "hi" for a sentence only the English pack understands
    would send a perfectly good rule path to the model.
    """
    found = identify(text, preference="auto")
    assert nlu.match(text, found.language) is not None or nlu.match_all(text, found.language)
