"""T2.5: the measurement has to be trustworthy before its numbers mean anything.

A benchmark is code like any other, and it is worse than most when it is wrong: a broken WER
reports a number that people quote in a status file and act on. So the tests here mostly check
the places where a metric lies quietly:

* **Insertions and deletions must both count.** A WER that counts only substitutions reports a
  lower rate than reality, always in the flattering direction.
* **Normalisation must match the packs'.** If WER folds the danda but the matcher does not, the
  benchmark is measuring a system nobody runs.
* **A synthetic clip must never pass itself off as a recording.** This is the honesty property
  of the whole task: if a missing recording silently synthesised, every number in the report
  would silently become a floor while still being labelled an accuracy.
* **Intent scoring must compare only what the clip asserts,** or every clip would have to pin
  every optional tool argument.

No model is loaded and no network is touched: the harness takes an injectable transcriber and
matcher, which is exactly why it takes them.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from dracula.dracula import eval as evals
from dracula.dracula import languages
from dracula.dracula.eval import corpus, harness, wer

# -- word error rate ------------------------------------------------------------------------------

def test_a_perfect_transcript_has_no_errors():
    counts = wer.counts("open chrome", "open chrome")
    assert counts.errors == 0
    assert counts.rate == 0.0


def test_case_and_punctuation_are_not_errors():
    """Normalisation is the packs' own, so "Chrome, open." and "chrome open" are the same."""
    assert wer.counts("Open Chrome.", "open chrome").rate == 0.0


def test_a_substitution_is_counted():
    counts = wer.counts("open chrome", "open crome")
    assert counts.substitutions == 1
    assert counts.deletions == counts.insertions == 0


def test_a_dropped_word_is_counted():
    counts = wer.counts("lock the screen", "lock screen")
    assert counts.deletions == 1
    assert counts.rate == pytest.approx(1 / 3)


def test_an_invented_word_is_counted():
    """Whisper hallucinating a word is an error, not a free pass."""
    counts = wer.counts("open chrome", "open chrome now")
    assert counts.insertions == 1
    assert counts.rate == pytest.approx(0.5)


def test_the_rate_is_total_edits_over_reference_words():
    counts = wer.counts("one two three four", "one too three")
    assert counts.errors == 2  # one substitution, one deletion
    assert counts.rate == pytest.approx(0.5)


def test_an_empty_reference_with_invented_speech_is_an_error():
    """Silence transcribed as words is a failure; scoring it 0.0 would hide hallucination."""
    assert wer.counts("", "thank you").rate == 1.0


def test_an_empty_reference_and_empty_hypothesis_is_perfect():
    assert wer.counts("", "").rate == 0.0


def test_devanagari_is_tokenised_as_words_not_letters():
    """The T2.1 defect in a new place: a matra-splitting tokeniser would count 4 errors here."""
    counts = wer.counts("स्क्रीन लॉक करो", "स्क्रीन लॉक करो")
    assert counts.reference_words == 3
    assert counts.errors == 0


def test_the_nukta_does_not_create_a_false_error():
    """ "आवाज़" written with a combining nukta and with a precomposed one is the same word."""
    assert wer.counts("आवाज़", "आवाज").rate == 0.0


def test_aggregate_sums_operations_rather_than_averaging_ratios():
    """A two-word clip must not weigh as much as a ten-word one in the headline number."""
    results = [wer.Counts(0, 0, 0, 2), wer.Counts(1, 0, 0, 8)]
    combined = wer.aggregate(results)
    assert combined.reference_words == 10
    assert combined.rate == pytest.approx(0.1)


# -- the manifest ---------------------------------------------------------------------------------

def test_the_shipped_manifest_loads_and_has_ten_clips():
    """The work order's bar: runs on a 10-clip sample."""
    clips = evals.load()
    assert len(clips) == 10


def test_the_sample_covers_both_languages():
    grouped = corpus.by_language(evals.load())
    assert set(grouped) == {"en", "hi"}
    assert len(grouped["hi"]) >= len(grouped["en"])


def test_every_shipped_clip_asserts_an_intent():
    """A clip that only checks words would let the packs rot without the benchmark noticing."""
    for clip in evals.load():
        assert clip.intent_tool, f"{clip.id} asserts no intent"


def test_a_synthetic_clip_must_name_a_voice():
    with pytest.raises(corpus.CorpusError, match="voice"):
        corpus._clip_from({"id": "x", "language": "hi", "text": "नमस्ते", "source": "synthetic"}, Path("."))


def test_a_recorded_clip_must_name_its_audio():
    with pytest.raises(corpus.CorpusError, match="audio"):
        corpus._clip_from({"id": "x", "language": "hi", "text": "नमस्ते", "source": "recorded"}, Path("."))


def test_an_unknown_source_is_refused():
    with pytest.raises(corpus.CorpusError, match="source"):
        corpus._clip_from({"id": "x", "language": "hi", "text": "नमस्ते", "source": "vibes"}, Path("."))


def test_a_missing_recording_is_never_replaced_by_synthesis():
    """The honesty property: a recording that is gone must fail, not quietly become a robot."""
    clip = corpus.Clip(id="gone", language="hi", text="नमस्ते", source="recorded",
                       audio=Path("/nonexistent/never.wav"))
    with pytest.raises(corpus.CorpusError, match="recorded audio missing"):
        corpus.build_audio(clip)


def test_a_recorded_clip_must_name_its_speaker():
    """Consent is per speaker, so a clip without one cannot be checked against it."""
    with pytest.raises(corpus.CorpusError, match="speaker"):
        corpus._clip_from({"id": "x", "language": "hi", "text": "नमस्ते", "source": "recorded",
                           "audio": "x.wav", "condition": "quiet"}, Path("."))


def test_a_recorded_clip_must_name_its_condition():
    """Quiet and noisy answer different questions; a clip that omits it joins the wrong one."""
    with pytest.raises(corpus.CorpusError, match="condition"):
        corpus._clip_from({"id": "x", "language": "hi", "text": "नमस्ते", "source": "recorded",
                           "audio": "x.wav", "speaker": "s1"}, Path("."))


def test_an_unknown_condition_is_refused():
    with pytest.raises(corpus.CorpusError, match="condition"):
        corpus._clip_from({"id": "x", "language": "hi", "text": "नमस्ते", "source": "recorded",
                           "audio": "x.wav", "speaker": "s1", "condition": "windy"}, Path("."))


def test_recorded_audio_without_consent_stops_the_load(tmp_path: Path):
    """The work order's "get consent from every speaker", enforced rather than written down.

    A warning would be read once and forgotten; audio cannot be un-recorded once it exists, so
    the gate is a failure at the moment the corpus is used.
    """
    manifest = tmp_path / "m.yaml"
    manifest.write_text(
        "clips:\n"
        "  - {id: a, language: hi, text: x, source: recorded, audio: x.wav,\n"
        "     speaker: s9, condition: quiet}\n", encoding="utf-8")
    with pytest.raises(corpus.CorpusError, match="no consent"):
        corpus.load(manifest, recorded=tmp_path / "none.yaml",
                    consent=tmp_path / "none-consent.yaml")
    assert corpus.consented(tmp_path / "none-consent.yaml") == set()


def test_duplicate_clip_ids_are_refused(tmp_path: Path):
    manifest = tmp_path / "m.yaml"
    manifest.write_text(
        "clips:\n"
        "  - {id: a, language: hi, text: x, source: synthetic, voice: v}\n"
        "  - {id: a, language: hi, text: y, source: synthetic, voice: v}\n",
        encoding="utf-8")
    with pytest.raises(corpus.CorpusError, match="duplicate"):
        corpus.load(manifest)


# -- intent scoring --------------------------------------------------------------------------------

class _Match:
    """A stand-in for `nlu.Match`: scoring only needs `.tool` and `.args`."""

    def __init__(self, tool: str, args: dict) -> None:
        self.tool = tool
        self.args = args


def _clip(**overrides) -> corpus.Clip:
    base = {"id": "c", "language": "hi", "text": "गाना चलाओ", "source": "synthetic", "voice": "v",
            "intent_tool": "media_control"}
    base.update(overrides)
    return corpus.Clip(**base)


def test_a_matching_tool_and_args_scores_ok():
    result = harness.score_clip(_clip(intent_args={"action": "play_pause"}),
                                "गाना चलाओ", "hi", _Match("media_control", {"action": "play_pause"}))
    assert result.intent_ok is True


def test_the_wrong_tool_is_a_miss():
    result = harness.score_clip(_clip(), "गाना चलाओ", "hi", _Match("volume_set", {}))
    assert result.intent_ok is False
    assert "volume_set" in result.detail


def test_no_match_is_a_miss():
    result = harness.score_clip(_clip(), "गाना चलाओ", "hi", None)
    assert result.intent_ok is False
    assert result.detail == "no intent matched"


def test_a_wrong_argument_is_a_miss():
    """Right tool, wrong number is still a failure: "volume 40" must not pass as 50."""
    result = harness.score_clip(_clip(intent_tool="volume_set", intent_args={"percent": 50}),
                                "आवाज़ चालीस", "hi", _Match("volume_set", {"percent": 40}))
    assert result.intent_ok is False


def test_only_the_asserted_arguments_are_compared():
    """A clip must not have to pin every optional field the tool accepts."""
    result = harness.score_clip(_clip(intent_tool="apps_open", intent_args={"name": "chrome"}),
                                "क्रोम खोलो", "hi",
                                _Match("apps_open", {"name": "chrome", "wait": True, "timeout_s": 5}))
    assert result.intent_ok is True


def test_a_clip_without_an_intent_is_not_scored():
    result = harness.score_clip(_clip(intent_tool=""), "गाना चलाओ", "hi", None)
    assert result.intent_ok is None


# -- the run, without a model ---------------------------------------------------------------

def test_the_harness_runs_end_to_end_with_injected_recognition(tmp_path: Path):
    """The whole loop - manifest, audio, transcript, match, score, report - without a model."""
    pytest.importorskip("av")  # T0.7: decoding is optional when PyAV is not installed
    manifest = tmp_path / "m.yaml"
    audio = tmp_path / "clip.wav"
    # A tiny valid WAV so decode_audio has something real to read.
    import struct
    import wave

    with wave.open(str(audio), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(16000)
        out.writeframes(struct.pack("<1600h", *([0] * 1600)))
    manifest.write_text(
        f"clips:\n"
        f"  - {{id: c1, language: hi, text: 'गाना चलाओ', source: recorded, audio: {audio.name},\n"
        f"     speaker: s1, condition: quiet,\n"
        f"     intent_tool: media_control, intent_args: {{action: play_pause}}}}\n",
        encoding="utf-8")
    clips = _consented_load(manifest, tmp_path)

    seen: list[str] = []

    def transcriber(_pcm, _language, _model):
        return "गाना चलाओ", "hi"

    def matcher(text: str, language: str):
        seen.append(language)
        return _Match("media_control", {"action": "play_pause"})

    report = harness.run(clips, model="stub", transcriber=transcriber, matcher=matcher)
    assert len(report.clip_results) == 1
    assert report.clip_results[0].intent_ok is True
    assert report.by_language["hi"].intent_accuracy == 1.0
    assert seen == ["hi"]


def test_the_report_prints_both_metrics_and_the_caveat():
    result = evals.ClipResult(clip=_clip(intent_tool="media_control"), heard="गाना चलाओ",
                              detected_language="hi", counts=wer.counts("गाना चलाओ", "गाना चलाओ"),
                              matched_tool="media_control", intent_ok=True)
    report = evals.Report(clip_results=[result], model="base")
    report.by_language["hi"] = evals.LanguageReport(language="hi", results=[result])
    text = evals.format_report(report)
    assert "WER" in text and "intent" in text
    assert "floor" in text, "the report must carry its own caveat, not rely on a docstring"


def test_intent_accuracy_is_none_when_nothing_asserts_an_intent():
    result = evals.ClipResult(clip=_clip(intent_tool=""), heard="x", detected_language="hi",
                              counts=wer.Counts(0, 0, 0, 1))
    report = evals.LanguageReport(language="hi", results=[result])
    assert report.intent_accuracy is None


# -- the language the product actually uses -------------------------------------------------------

def _consented_load(manifest: Path, tmp_path: Path) -> list[corpus.Clip]:
    """`corpus.load` with a consent entry for the fixture speaker.

    Recorded clips now require a `speaker` and a `condition`, and a speaker requires consent -
    that is the T7.2 gate. A fixture that skipped it would be asserting a corpus state the
    loader refuses, which is the opposite of what these tests are for.
    """
    consent = tmp_path / "consent.yaml"
    consent.write_text("speakers:\n  - {speaker: s1, name: Test Speaker}\n", encoding="utf-8")
    return corpus.load(manifest, recorded=tmp_path / "recorded.yaml", consent=consent)


def _silent_wav(path: Path) -> Path:
    """A valid 0.1 s mono 16 kHz WAV, so decode_audio has something real to read."""
    import struct
    import wave

    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(16000)
        out.writeframes(struct.pack("<1600h", *([0] * 1600)))
    return path


def test_the_default_transcriber_uses_the_clips_language_not_auto(tmp_path: Path):
    """A finding from the first real run, pinned so it cannot come back.

    The harness originally passed ``language=None`` for every clip, so Whisper guessed. A Hindi
    utterance is full of English loanwords ("chrome", "volume"), so the guess was often English
    and Devanagari returned as phonetic Latin - "क्रोम खोलो" heard as "grom kolu", and one clip
    was detected as Hebrew. The run then reported a recognition failure the product does not
    have, because production passes the configured code (`WakeListener.request_language`).
    """
    audio = _silent_wav(tmp_path / "clip.wav")
    manifest = tmp_path / "m.yaml"
    manifest.write_text(
        f"clips:\n"
        f"  - {{id: c1, language: hi, text: 'गाना चलाओ', source: recorded, audio: {audio.name},\n"
        f"     speaker: s1, condition: noisy}}\n",
        encoding="utf-8")
    clips = _consented_load(manifest, tmp_path)

    seen: list[str | None] = []

    def transcriber(_pcm, language, _model):
        seen.append(language)
        return "x", "hi"

    harness.run(clips, model="stub", transcriber=transcriber, matcher=lambda t, lang: None)
    assert seen == ["hi"], "the clip's own language must reach the recogniser"

    seen.clear()
    harness.run(clips, model="stub", transcriber=transcriber, matcher=lambda t, lang: None,
                auto_language=True)
    assert seen == [None], "auto mode must be the explicit opt-in, not the default"


def test_each_clip_gets_the_model_production_would_load_for_it(tmp_path: Path):
    """The third finding, and the reason `--model` defaults to empty.

    One model for the whole run cannot be right for both languages: ``base.en`` is correct for
    English and cannot transcribe Hindi at all, while the Indic default (``medium`` since T7.4)
    is what production loads for Hindi. The harness therefore asks `languages.resolve_model` per
    clip, so the number it prints describes a configuration that actually happens.
    """
    audio = _silent_wav(tmp_path / "clip.wav")
    manifest = tmp_path / "m.yaml"
    manifest.write_text(
        f"clips:\n"
        f"  - {{id: en1, language: en, text: 'open chrome', source: recorded, audio: {audio.name},\n"
        f"     speaker: s1, condition: quiet}}\n"
        f"  - {{id: hi1, language: hi, text: 'गाना चलाओ', source: recorded, audio: {audio.name},\n"
        f"     speaker: s1, condition: quiet}}\n",
        encoding="utf-8")
    clips = _consented_load(manifest, tmp_path)

    models: list[str] = []

    def transcriber(_pcm, _language, model):
        models.append(model)
        return "x", ""

    report = harness.run(clips, transcriber=transcriber, matcher=lambda t, lang: None)
    # Deliberately not naming the Hindi model twice: the point is that the two languages got
    # *different* models, and the Hindi one is whatever T7.4 decided.
    assert models[0] == "base.en", "English must not be served by a multilingual model"
    assert models[1] != "base.en", "Hindi must not be served by an English-only model"
    assert languages.default_model("hi") in report.model


def test_production_refuses_a_base_model_for_indic():
    """The second finding: the harness must not measure a model the product never loads.

    `languages.resolve_model` swaps an English-only model for a multilingual one when the user
    picks Hindi. A benchmark that runs Hindi through English-only "base" reports a failure of a
    configuration that cannot occur - and base does fail it, emitting correct Hindi words in
    Arabic script.

    T7.4 changed *which* multilingual model is the default, from `small` to `medium`, after
    measuring both. This test therefore asserts the property rather than the name: whatever
    Indic default is chosen must not be English-only, and must be what `resolve_model` swaps to.
    """
    assert not languages.english_only(languages.default_model("hi"))
    assert languages.default_model("en") == "base.en"
    assert languages.resolve_model("hi", "base.en") == languages.default_model("hi")


def test_the_indic_default_is_the_model_t74_measured_as_best():
    """The decision itself, from `docs/eval_hi.md`, pinned where a change must confront it.

    `medium` measured 71.4% WER and 33% intent against `small`'s 78.6% and 17%. If someone
    later moves the default back to a smaller model for speed, this test asks them to say so
    deliberately rather than discover it in a bug report.
    """
    from dracula.dracula import languages

    assert languages.default_model("hi") == "medium"
    assert languages.default_model("mr") == "medium"
    assert languages.default_model("bho") == "medium"
