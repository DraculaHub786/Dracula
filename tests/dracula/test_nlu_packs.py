"""T2.3: the pack engine, and the phrases it must understand.

Two things are asserted here that a "does it match" test would miss.

**The tool a template names must be reachable.** The inherited fast path named `app_launch`,
`system_lock` and `system_sleep`, none of which exist. Nothing raised: the orchestrator
resolved nothing and the user's simple command quietly became a model turn. The same
parameterised check that guards `fast_path` guards the packs, so a template cannot drift
into naming a tool that is registered but not offered.

**The arguments must survive the tool's own pydantic model.** A rule that matches and then
fails validation at execution is not a working rule; it is a slower route to the model.

The phrase lists are the work order's "40 golden phrases per language", and the counts are
asserted so a truncated table is a failure rather than a quietly smaller vocabulary.
"""

from __future__ import annotations

import pytest

from dracula import tools
from dracula.core import nlu
from dracula.core.nlu import numbers
from dracula.core.nlu.pack import PackError, load_pack

# -- the golden phrases ---------------------------------------------------------------------------
# (utterance, expected tool). One entry per accepted way of saying something.

ENGLISH = [
    ("volume 50", "volume_set"),
    ("set volume to 30", "volume_set"),
    ("set the volume to 75", "volume_set"),
    ("volume to 20", "volume_set"),
    ("volume fifty", "volume_set"),
    ("volume up", "volume_set"),
    ("louder", "volume_set"),
    ("turn it up", "volume_set"),
    ("turn the volume up", "volume_set"),
    ("volume down", "volume_set"),
    ("quieter", "volume_set"),
    ("softer", "volume_set"),
    ("turn it down", "volume_set"),
    ("turn the volume down", "volume_set"),
    ("mute", "volume_set"),
    ("mute the sound", "volume_set"),
    ("silence", "volume_set"),
    ("unmute", "volume_set"),
    ("unmute the sound", "volume_set"),
    ("play", "media_control"),
    ("resume", "media_control"),
    ("unpause", "media_control"),
    ("play music", "media_control"),
    ("pause", "media_control"),
    ("pause music", "media_control"),
    ("pause the music", "media_control"),
    ("next track", "media_control"),
    ("next song", "media_control"),
    ("skip", "media_control"),
    ("skip song", "media_control"),
    ("previous track", "media_control"),
    ("previous song", "media_control"),
    ("last song", "media_control"),
    ("go back a track", "media_control"),
    ("stop music", "media_control"),
    ("stop playback", "media_control"),
    ("stop playing", "media_control"),
    ("lock", "power_lock"),
    ("lock the screen", "power_lock"),
    ("lock the computer", "power_lock"),
    ("lock my screen", "power_lock"),
    ("lock the pc", "power_lock"),
    ("what's the time", "system_status"),
    ("what is the time", "system_status"),
    ("what time is it", "system_status"),
    ("battery", "system_status"),
    ("battery status", "system_status"),
    ("how much battery", "system_status"),
    ("system status", "system_status"),
    ("open website example.com", "web_open"),
    ("open the website example.com", "web_open"),
    ("open site example.com", "web_open"),
    ("open the site example.com", "web_open"),
    ("go to the website example.com", "web_open"),
    ("open notepad", "apps_open"),
    ("launch spotify", "apps_open"),
    ("start calculator", "apps_open"),
    ("close notepad", "window_close"),
    ("close the notepad window", "window_close"),
    ("switch to chrome", "window_focus"),
    ("focus chrome", "window_focus"),
    ("go to chrome", "window_focus"),
    ("list windows", "windows_list"),
    ("what windows are open", "windows_list"),
    ("show windows", "windows_list"),
    ("which windows are open", "windows_list"),
    ("what's on my clipboard", "clipboard_read"),
    ("what is on my clipboard", "clipboard_read"),
    ("what's in my clipboard", "clipboard_read"),
    ("show clipboard", "clipboard_read"),
    ("read clipboard", "clipboard_read"),
    ("paste", "clipboard_read"),
    ("copy hello world", "clipboard_write"),
    ("copy this text", "clipboard_write"),
    ("put hello on the clipboard", "clipboard_write"),
    ("find app notepad", "apps_search"),
    ("search apps for spotify", "apps_search"),
    ("is notepad installed", "apps_search"),
    ("find report", "files_search"),
    ("find file report", "files_search"),
    ("search files for report", "files_search"),
    ("search for file report", "files_search"),
]

HINDI = [
    ("आवाज़ 50", "volume_set"),
    ("आवाज 50", "volume_set"),
    ("वॉल्यूम 30", "volume_set"),
    ("आवाज़ 40 प्रतिशत", "volume_set"),
    ("volume 60", "volume_set"),
    ("आवाज़ को 25 करो", "volume_set"),
    ("आवाज़ 80 पर करो", "volume_set"),
    ("आवाज़ बढ़ाओ", "volume_set"),
    ("आवाज़ बढ़ा दो", "volume_set"),
    ("आवाज बढ़ाओ", "volume_set"),
    ("volume badhao", "volume_set"),
    ("आवाज़ तेज़ करो", "volume_set"),
    ("ज़ोर करो", "volume_set"),
    ("आवाज़ कम करो", "volume_set"),
    ("आवाज़ कम कर दो", "volume_set"),
    ("आवाज कम करो", "volume_set"),
    ("volume kam karo", "volume_set"),
    ("volume कम करो", "volume_set"),
    ("आवाज़ धीमी करो", "volume_set"),
    ("म्यूट करो", "volume_set"),
    ("आवाज़ बंद करो", "volume_set"),
    ("आवाज बंद करो", "volume_set"),
    ("mute karo", "volume_set"),
    ("आवाज़ चालू करो", "volume_set"),
    ("आवाज चालू करो", "volume_set"),
    ("अनम्यूट करो", "volume_set"),
    ("unmute karo", "volume_set"),
    ("चलाओ", "media_control"),
    ("गाना चलाओ", "media_control"),
    ("gaana chalao", "media_control"),
    ("gana chalao", "media_control"),
    ("संगीत चलाओ", "media_control"),
    ("play karo", "media_control"),
    ("गाना शुरू करो", "media_control"),
    ("गाना रोको", "media_control"),
    ("संगीत रोको", "media_control"),
    ("pause karo", "media_control"),
    ("गाना रोक दो", "media_control"),
    ("अगला गाना", "media_control"),
    ("अगला गाना चलाओ", "media_control"),
    ("next गाना", "media_control"),
    ("अगला ट्रैक", "media_control"),
    ("पिछला गाना", "media_control"),
    ("पिछला गाना चलाओ", "media_control"),
    ("previous गाना", "media_control"),
    ("पिछला ट्रैक", "media_control"),
    ("स्क्रीन लॉक करो", "power_lock"),
    ("लॉक करो", "power_lock"),
    ("कंप्यूटर लॉक करो", "power_lock"),
    ("lock karo", "power_lock"),
    ("screen lock karo", "power_lock"),
    ("स्क्रीन बंद करो", "power_lock"),
    ("कितना बजा है", "system_status"),
    ("समय क्या है", "system_status"),
    ("बैटरी", "system_status"),
    ("बैटरी कितनी है", "system_status"),
    ("सिस्टम स्टेटस", "system_status"),
    ("time kya hai", "system_status"),
    ("वेबसाइट example.com खोलो", "web_open"),
    ("वेबसाइट example.com खोल दो", "web_open"),
    ("साइट example.com खोलो", "web_open"),
    ("website example.com kholo", "web_open"),
    ("Chrome खोलो", "apps_open"),
    ("Chrome खोल दो", "apps_open"),
    ("Chrome चालू करो", "apps_open"),
    ("Chrome kholo", "apps_open"),
    ("Chrome खोलिए", "apps_open"),
    ("Chrome बंद करो", "window_close"),
    ("Chrome बंद कर दो", "window_close"),
    ("Chrome band karo", "window_close"),
    ("Chrome पर जाओ", "window_focus"),
    ("Chrome पर स्विच करो", "window_focus"),
    ("Chrome पर आओ", "window_focus"),
    ("कौन सी विंडो खुली हैं", "windows_list"),
    ("विंडो दिखाओ", "windows_list"),
    ("खुली विंडो दिखाओ", "windows_list"),
    ("कौन से विंडो खुले हैं", "windows_list"),
    ("क्लिपबोर्ड में क्या है", "clipboard_read"),
    ("क्लिपबोर्ड दिखाओ", "clipboard_read"),
    ("क्लिपबोर्ड पढ़ो", "clipboard_read"),
    ("clipboard dikhao", "clipboard_read"),
    ("hello कॉपी करो", "clipboard_write"),
    ("hello क्लिपबोर्ड में डालो", "clipboard_write"),
    ("hello copy karo", "clipboard_write"),
    ("Notepad ऐप ढूंढो", "apps_search"),
    ("Notepad ऐप खोजो", "apps_search"),
    ("Notepad app dhoondo", "apps_search"),
    ("Notepad इंस्टॉल है क्या", "apps_search"),
    ("report फाइल ढूंढो", "files_search"),
    ("report फाइल खोजो", "files_search"),
    ("report file dhoondo", "files_search"),
    ("report खोजो", "files_search"),
]


def test_each_language_has_the_agreed_number_of_phrases():
    # The work order asks for at least 40 per language. Asserted so a truncated list is a
    # failure rather than a quietly thinner vocabulary.
    assert len(ENGLISH) >= 40
    assert len(HINDI) >= 40


@pytest.mark.parametrize("text,expected", ENGLISH)
def test_english_phrases_match(text, expected):
    found = nlu.match(text, "en")
    assert found is not None, f"{text!r} matched nothing"
    assert found.tool == expected, f"{text!r} matched {found.tool}, expected {expected}"


@pytest.mark.parametrize("text,expected", HINDI)
def test_hindi_phrases_match(text, expected):
    found = nlu.match(text, "hi")
    assert found is not None, f"{text!r} matched nothing"
    assert found.tool == expected, f"{text!r} matched {found.tool}, expected {expected}"


@pytest.mark.parametrize("text,expected", ENGLISH)
def test_english_arguments_validate(text, expected):
    """A matched call must survive the tool's own model, or it fails at execution."""
    found = nlu.match(text, "en")
    assert found is not None
    tools.REGISTRY[found.tool].validate(found.args)


@pytest.mark.parametrize("text,expected", HINDI)
def test_hindi_arguments_validate(text, expected):
    found = nlu.match(text, "hi")
    assert found is not None
    tools.REGISTRY[found.tool].validate(found.args)


# -- the wiring invariants ------------------------------------------------------------------------

EMITTED = sorted({tool for _, tool in ENGLISH + HINDI})


@pytest.mark.parametrize("name", EMITTED)
def test_every_emitted_tool_is_registered(name):
    assert name in tools.REGISTRY, f"a pack emits {name!r}, which is not registered"


@pytest.mark.parametrize("name", EMITTED)
def test_every_emitted_tool_is_offered(name):
    """A Restricted tool is never resolvable without a contract grant, so matching one is
    the same silent failure wearing a different hat."""
    assert name in tools.default_allowlist(), (
        f"a pack emits {name!r}, which is not in the allowlist and so can never resolve"
    )


def test_packs_load_with_both_languages():
    assert set(nlu.engine().languages) >= {"en", "hi"}


# -- mixed speech ---------------------------------------------------------------------------------

def test_mixed_speech_gives_two_intents():
    """The work order's own case: one sentence, two commands."""
    found = nlu.match_all("Chrome kholo aur volume kam karo", "hi")
    assert [m.tool for m in found] == ["apps_open", "volume_set"]
    assert found[0].args["name"] == "chrome"
    assert found[1].args["change"] == -10


def test_mixed_speech_returns_none_from_match_because_the_caller_runs_one_tool():
    """`match` answers only for a single command.

    The orchestrator executes one fast-path tool and returns, so answering a two-command
    utterance would silently drop the second command. Declining sends it to the model, which
    can run both.
    """
    assert nlu.match("Chrome kholo aur volume kam karo", "hi") is None
    assert len(nlu.match_all("Chrome kholo aur volume kam karo", "hi")) == 2


def test_connector_is_not_swallowed_into_an_app_name():
    """Regression: greedy text slots turned "open chrome and mute" into one app named
    "chrome and mute"."""
    found = nlu.match_all("open chrome and mute", "en")
    assert [m.tool for m in found] == ["apps_open", "volume_set"]
    assert found[0].args["name"] == "chrome"
    assert found[1].args["mute"] is True


def test_a_name_containing_a_connector_still_matches_whole():
    """The split must lose when only one half is a command, or every app with "and" in its
    name would be unreachable."""
    found = nlu.match("open rock and roll", "en")
    assert found is not None
    assert found.tool == "apps_open"
    assert found.args["name"] == "rock and roll"


def test_an_unresolvable_second_half_is_a_known_wart_not_a_dropped_command():
    """When the split fails but the whole phrase still parses, the whole phrase wins.

    This is a deliberate trade, and the alternatives are both worse. Rejecting every phrase
    containing a connector would make a real app name like "Rock and Roll" unreachable, which
    is the silent-breakage class this whole file exists to prevent. Accepting it costs one
    wasted `apps_open` call with a nonsense name, which fails harmlessly on the machine and
    then falls through to the model - the same destination as a rejection, one step later.

    Asserted so the trade is visible rather than implied: if a later change starts dropping
    the second clause instead, this test says so.
    """
    found = nlu.match_all("open chrome and please do something odd", "en")
    assert len(found) == 1
    assert found[0].tool == "apps_open"
    # The name is nonsense, which is the point: it will not resolve to an app, and the
    # orchestrator's fast-path failure path sends the whole utterance to the model.
    assert "please" in found[0].args["name"]


# -- Hinglish and language routing ----------------------------------------------------------------

def test_hinglish_is_understood_in_an_english_session():
    """ "volume kam karo" is Hindi in Latin letters inside an otherwise English session."""
    found = nlu.match("volume kam karo", "en")
    assert found is not None
    assert found.tool == "volume_set"
    assert found.args["change"] == -10


def test_an_english_command_is_understood_in_a_hindi_session():
    """Hinglish is the default mode, so the other pack is tried rather than returning nothing."""
    found = nlu.match("open notepad", "hi")
    assert found is not None
    assert found.tool == "apps_open"


def test_devanagari_digits_are_read_as_numbers():
    found = nlu.match("आवाज़ ५०", "hi")
    assert found is not None
    assert found.args["percent"] == 50


def test_the_trailing_danda_does_not_prevent_a_match():
    found = nlu.match("Chrome खोलो।", "hi")
    assert found is not None
    assert found.tool == "apps_open"


def test_a_nukta_spelling_of_a_word_still_matches():
    """The pack and the utterance must normalise identically; a combining nukta and a
    precomposed character render the same and used to compare unequal."""
    assert nlu.match("आवाज\u093c 50", "hi") is not None


# -- T7.4: the spellings a recogniser actually returns ------------------------------------------
# These are not invented phrasings. Each is a transcript the Hindi clips in eval/manifest.yaml
# produced on a real Whisper model, recorded after the model sweep showed a *correct*
# recognition scoring as "no intent matched". They live in the tests as well as in the pack so
# that deleting a loanword spelling fails a test instead of quietly moving a working command
# back onto the model.
#
# The finding in one sentence: `medium` heard "volume kam karo" as "वाल्यूम कम करो" - every
# word right, in Devanagari - and the pack only carried the Latin form.

@pytest.mark.parametrize("text,expected", [
    ("वाल्यूम कम करो", "volume_set"),   # medium, hinglish-volume
    ("वॉल्यूम कम करो", "volume_set"),   # the nukta spelling of the same loanword
    ("वाल्युम कम करो", "volume_set"),   # no long ū
    ("वाल्यूम बढ़ाओ", "volume_set"),
    ("क्रों खोलो", "apps_open"),        # medium and small both drop the medial vowel
])
def test_a_recogniser_loanword_spelling_still_matches(text, expected):
    """A Hindi-forced recogniser writes English loanwords in Devanagari. The pack must accept it."""
    found = nlu.match(text, "hi")
    assert found is not None, f"{text!r} matched nothing - a real transcript shape"
    assert found.tool == expected, f"{text!r} matched {found.tool}, expected {expected}"


def test_the_loanword_spelling_keeps_the_direction_of_the_change():
    """Down stays down whichever alphabet it arrives in.

    The cost of accepting more spellings is the risk of accepting the wrong one, so the
    direction is asserted rather than assumed: "कम" (less) must not match volume_up just
    because the noun now matches both templates.
    """
    down = nlu.match("वाल्यूम कम करो", "hi")
    assert down is not None and down.args.get("change") == -10
    up = nlu.match("वाल्यूम बढ़ाओ", "hi")
    assert up is not None and up.args.get("change") == 10


# -- numbers --------------------------------------------------------------------------------------

@pytest.mark.parametrize("word,expected", [
    ("50", 50), ("fifty", 50), ("zero", 0), ("hundred", 100), ("twenty-five", 25), ("twenty five", 25),
])
def test_english_numbers(word, expected):
    assert numbers.parse(word, "en") == expected


@pytest.mark.parametrize("word,expected", [
    ("50", 50), ("पचास", 50), ("पाँच", 5), ("पांच", 5), ("सौ", 100), ("निन्यानवे", 99),
])
def test_hindi_numbers(word, expected):
    assert numbers.parse(word, "hi") == expected


def test_a_number_outside_the_claimed_range_is_not_parsed():
    """0-100 is what the tables cover. Pretending otherwise would silently produce a wrong
    value rather than deferring to the model."""
    assert numbers.parse("999", "en") is None
    assert numbers.parse("banana", "en") is None


def test_resolve_tokens_separates_numbers_from_words():
    found, rest = numbers.resolve_tokens(["volume", "fifty", "percent"], "en")
    assert found == [50]
    assert rest == ["volume", "percent"]


# -- a broken pack fails loudly at load -----------------------------------------------------------

def _write_pack(tmp_path, body: str):
    path = tmp_path / "xx.yaml"
    path.write_text(body, encoding="utf-8")
    return path


def test_a_template_naming_an_unoffered_tool_is_refused(tmp_path):
    """The exact bug the fast path shipped: a name that resolves to nothing at run time."""
    path = _write_pack(tmp_path, """
language: xx
templates:
  - id: bad
    tool: app_launch
    patterns: ["launch {app}"]
    slots: {app: {type: text}}
    spoken: "Launching."
""")
    with pytest.raises(PackError, match="not an offered tool"):
        load_pack(path, tools.default_allowlist())


def test_an_undeclared_slot_is_refused(tmp_path):
    path = _write_pack(tmp_path, """
language: xx
templates:
  - id: bad
    tool: apps_open
    patterns: ["open {app}"]
    spoken: "Opening."
""")
    with pytest.raises(PackError, match="undeclared slots"):
        load_pack(path, tools.default_allowlist())


def test_a_declared_slot_that_no_pattern_uses_is_refused(tmp_path):
    path = _write_pack(tmp_path, """
language: xx
templates:
  - id: bad
    tool: apps_open
    patterns: ["open notepad"]
    slots: {app: {type: text, arg: name}}
    spoken: "Opening."
""")
    with pytest.raises(PackError, match="declared but never used"):
        load_pack(path, tools.default_allowlist())


def test_a_missing_language_is_refused(tmp_path):
    path = _write_pack(tmp_path, """
templates:
  - id: ok
    tool: apps_open
    patterns: ["open {app}"]
    slots: {app: {type: text, arg: name}}
    spoken: "Opening."
""")
    with pytest.raises(PackError, match="missing `language`"):
        load_pack(path, tools.default_allowlist())
