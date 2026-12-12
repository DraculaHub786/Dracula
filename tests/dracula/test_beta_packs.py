"""T2.6: the Marathi and Bhojpuri packs.

These tests prove the packs are *wired correctly* — every phrase matches the tool it claims,
every argument survives the tool's own model, both packs are labelled `beta`, and adding them
did not disturb Hindi. They do **not** prove the phrases are good Marathi or good Bhojpuri.
T2.6's own bar says a native speaker must review each pack, and that has not happened, so the
label is `beta` and the honesty sits in the row in STATUS.md rather than being implied here.

The most valuable test in this file is `test_hindi_still_wins_a_shared_marker_tie`. Adding two
Devanagari packs alphabetically before `hi.yaml` changed which pack `max()` returned for a tied
score, silently. That is the class of bug a data file should never be able to cause, and it is
asserted so it cannot come back.
"""

from __future__ import annotations

import pytest

from dracula import tools
from dracula.dracula import nlu
from dracula.dracula.nlu import detect

# -- the golden phrases ---------------------------------------------------------------------------
# (utterance, expected tool). The work order asks for at least 40 Marathi and 20 Bhojpuri.

MARATHI = [
    ("आवाज 50", "volume_set"),
    ("आवाज 30 टक्के", "volume_set"),
    ("आवाज 70 वर करा", "volume_set"),
    ("व्हॉल्यूम 40", "volume_set"),
    ("volume 60", "volume_set"),
    ("आवाज वाढवा", "volume_set"),
    ("आवाज वाढव", "volume_set"),
    ("आवाज जास्त करा", "volume_set"),
    ("volume vadha", "volume_set"),
    ("मोठा आवाज करा", "volume_set"),
    ("आवाज कमी करा", "volume_set"),
    ("आवाज कमी कर", "volume_set"),
    ("आवाज घटवा", "volume_set"),
    ("volume kami kara", "volume_set"),
    ("हळू करा", "volume_set"),
    ("आवाज बंद करा", "volume_set"),
    ("म्यूट करा", "volume_set"),
    ("mute kara", "volume_set"),
    ("आवाज चालू करा", "volume_set"),
    ("अनम्यूट करा", "volume_set"),
    ("गाणं लावा", "media_control"),
    ("गाणं सुरू करा", "media_control"),
    ("संगीत लावा", "media_control"),
    ("play kara", "media_control"),
    ("गाणं थांबवा", "media_control"),
    ("संगीत थांबवा", "media_control"),
    ("pause kara", "media_control"),
    ("पुढचं गाणं", "media_control"),
    ("पुढील गाणं", "media_control"),
    ("मागचं गाणं", "media_control"),
    ("मागील गाणं", "media_control"),
    ("स्क्रीन लॉक करा", "power_lock"),
    ("लॉक करा", "power_lock"),
    ("कंप्यूटर लॉक करा", "power_lock"),
    ("lock kara", "power_lock"),
    ("किती वाजले", "system_status"),
    ("वेळ काय आहे", "system_status"),
    ("बॅटरी", "system_status"),
    ("बॅटरी किती आहे", "system_status"),
    ("वेबसाइट example.com उघडा", "web_open"),
    ("साइट example.com उघडा", "web_open"),
    ("website example.com ughada", "web_open"),
    ("Chrome उघडा", "apps_open"),
    ("Chrome उघड", "apps_open"),
    ("Chrome सुरू करा", "apps_open"),
    ("Chrome ughada", "apps_open"),
    ("Chrome बंद करा", "window_close"),
    ("Chrome band kara", "window_close"),
    ("Chrome वर जा", "window_focus"),
    ("Chrome वर स्विच करा", "window_focus"),
    ("कोणत्या विंडो उघड्या आहेत", "windows_list"),
    ("विंडो दाखवा", "windows_list"),
    ("क्लिपबोर्ड मध्ये काय आहे", "clipboard_read"),
    ("क्लिपबोर्ड दाखवा", "clipboard_read"),
    ("clipboard dakhava", "clipboard_read"),
    ("hello कॉपी करा", "clipboard_write"),
    ("hello copy kara", "clipboard_write"),
    ("Notepad ॲप शोधा", "apps_search"),
    ("Notepad app shodha", "apps_search"),
    # `files_search` is the tool; `find_files` is the template id in the pack and in en/hi.
    ("report फाइल शोधा", "files_search"),
    ("report file shodha", "files_search"),
]

BHOJPURI = [
    ("आवाज 50", "volume_set"),
    ("आवाज 30 प्रतिशत", "volume_set"),
    ("आवाज 70 करीं", "volume_set"),
    ("volume 60", "volume_set"),
    ("आवाज बढ़ाईं", "volume_set"),
    ("आवाज तेज करीं", "volume_set"),
    ("आवाज कम करीं", "volume_set"),
    ("आवाज घटाईं", "volume_set"),
    ("volume kam karIN", "volume_set"),
    ("आवाज बंद करीं", "volume_set"),
    ("म्यूट करीं", "volume_set"),
    ("आवाज चालू करीं", "volume_set"),
    ("गाना चलाईं", "media_control"),
    ("संगीत चलाईं", "media_control"),
    ("play करीं", "media_control"),
    ("गाना रोकीं", "media_control"),
    ("pause करीं", "media_control"),
    ("अगिला गाना", "media_control"),
    ("पछिला गाना", "media_control"),
    ("स्क्रीन लॉक करीं", "power_lock"),
    ("लॉक करीं", "power_lock"),
    ("केतना बजल बा", "system_status"),
    ("समय का बा", "system_status"),
    ("बैटरी", "system_status"),
    ("वेबसाइट example.com खोलीं", "web_open"),
    ("Chrome खोलीं", "apps_open"),
    ("Chrome चालू करीं", "apps_open"),
    ("Chrome बंद करीं", "window_close"),
    ("कवन विंडो खुलल बा", "windows_list"),
    ("क्लिपबोर्ड में का बा", "clipboard_read"),
    ("hello कॉपी करीं", "clipboard_write"),
    ("Notepad ऐप खोजीं", "apps_search"),
    ("report फाइल खोजीं", "files_search"),
]


def test_each_beta_pack_meets_the_agreed_phrase_count():
    """The work order's bar: at least 40 Marathi phrases, at least 20 Bhojpuri."""
    assert len(MARATHI) >= 40
    assert len(BHOJPURI) >= 20


@pytest.mark.parametrize("text,expected", MARATHI)
def test_marathi_phrases_match(text, expected):
    found = nlu.match(text, "mr")
    assert found is not None, f"{text!r} matched nothing in Marathi"
    assert found.tool == expected, f"{text!r} matched {found.tool}, expected {expected}"


@pytest.mark.parametrize("text,expected", BHOJPURI)
def test_bhojpuri_phrases_match(text, expected):
    found = nlu.match(text, "bho")
    assert found is not None, f"{text!r} matched nothing in Bhojpuri"
    assert found.tool == expected, f"{text!r} matched {found.tool}, expected {expected}"


@pytest.mark.parametrize("text,expected", MARATHI + BHOJPURI)
def test_beta_arguments_validate(text, expected):
    """A match that fails the tool's own model is not a working rule."""
    found = nlu.match(text, "mr") or nlu.match(text, "bho")
    assert found is not None
    tools.REGISTRY[found.tool].validate(found.args)


# -- the label, which is the point of the task ----------------------------------------------------

def test_both_new_packs_are_labelled_beta():
    """T2.6 requires `status: beta` until a native speaker reviews each pack.

    Asserted rather than trusted to the YAML, because flipping the label to `stable` without a
    review would turn an honest caveat into a false claim, and that is exactly the kind of
    change that slips through in a hurry.
    """
    packs = nlu.engine().packs
    assert packs["mr"].status == "beta"
    assert packs["bho"].status == "beta"


def test_the_shipped_packs_are_stable():
    """The two languages that were actually exercised are not beta."""
    packs = nlu.engine().packs
    assert packs["en"].status == "stable"
    assert packs["hi"].status == "stable"


def test_an_unknown_status_is_refused(tmp_path):
    path = tmp_path / "xx.yaml"
    path.write_text(
        "language: xx\nstatus: experimental\ntemplates:\n"
        "  - {id: a, tool: power_lock, patterns: ['lock'], spoken: 'Locking.'}\n",
        encoding="utf-8")
    with pytest.raises(nlu.PackError, match="status"):
        nlu.load_pack(path, tools.default_allowlist())


# -- adding the packs must not disturb Hindi ------------------------------------------------------

def test_all_four_packs_load():
    assert set(nlu.engine().languages) == {"bho", "en", "hi", "mr"}


def test_hindi_still_wins_a_shared_marker_tie():
    """A finding from adding two Devanagari packs.

    Packs load in filename order, so `bho.yaml` sorts before `hi.yaml`. "play karo" carries one
    marker in each of en, hi and (historically) nothing else - but any utterance where Hindi and
    Bhojpuri score equally would have started resolving to Bhojpuri purely because `max()`
    returned the first maximum. The tie order in `nlu/detect.py` is what makes that impossible,
    and this is the assertion that keeps it honest.
    """
    detection = nlu.identify("play karo")
    assert detection.language == "hi", (
        f"Hindi lost a tie to {detection.language!r} - the detector's tie order is not applied")


def test_a_plain_hindi_command_is_still_hindi():
    assert nlu.identify("Chrome खोलो").language == "hi"


def test_marathi_is_detected_from_its_own_grammar():
    """करा not करो, आहे not है - the markers that make Marathi findable at all."""
    assert nlu.identify("Chrome उघडा आणि आवाज कमी करा").language == "mr"


def test_bhojpuri_is_detected_from_ba():
    """बा is the most reliable Bhojpuri signal against Hindi's है."""
    assert nlu.identify("समय का बा").language == "bho"


def test_a_beta_pack_never_wins_a_tie_against_hindi():
    """Structural: the tie order is data, so assert the order itself, not one example."""
    assert detect._tie_rank("hi") < detect._tie_rank("mr")
    assert detect._tie_rank("hi") < detect._tie_rank("bho")
    assert detect._tie_rank("en") < detect._tie_rank("bho")
