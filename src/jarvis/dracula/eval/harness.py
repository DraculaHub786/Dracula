"""Run the corpus through the recogniser and score it (T2.5).

Two numbers per language, because either alone is misleading:

* **Word error rate** — did the recogniser hear the words?
* **Intent accuracy** — did the *product* do the right thing? A transcript can be slightly
  wrong and still match the right tool ("volume 50" heard as "volume fifty"), and it can be
  word-perfect and match nothing ("open chrome" when the packs expect "chrome kholo" for a
  Hindi session). The second is the one the user experiences.

The recognition path is the real one: clips are decoded to the same int16 16 kHz mono numpy
array the microphone produces, then handed to `wake.transcribe_detailed`. Nothing here
re-implements transcribing, because a benchmark that tests its own copy of the pipeline
measures the benchmark.

Scoring is deliberately per-language and never averaged across languages into one headline.
English and Hindi have different scripts, different model behaviour and different pack coverage;
a single blended number would hide the one that is failing.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .. import languages
from . import corpus, wer

SAMPLE_RATE = 16000


@dataclass
class ClipResult:
    """What happened for one clip."""

    clip: corpus.Clip
    heard: str
    detected_language: str
    counts: wer.Counts
    matched_tool: str = ""
    matched_args: dict[str, Any] = field(default_factory=dict)
    intent_ok: bool | None = None  # None when the clip asserts no intent
    detail: str = ""  # why the intent was wrong, or why the clip could not be scored


@dataclass
class LanguageReport:
    """One language's share of the run."""

    language: str
    results: list[ClipResult]

    @property
    def counts(self) -> wer.Counts:
        return wer.aggregate([r.counts for r in self.results])

    @property
    def scored_intents(self) -> list[ClipResult]:
        return [r for r in self.results if r.intent_ok is not None]

    @property
    def intent_accuracy(self) -> float | None:
        scored = self.scored_intents
        if not scored:
            return None
        return sum(1 for r in scored if r.intent_ok) / len(scored)

    @property
    def sources(self) -> set[str]:
        return {r.clip.source for r in self.results}


@dataclass
class Report:
    """The whole run."""

    clip_results: list[ClipResult]
    model: str
    by_language: dict[str, LanguageReport] = field(default_factory=dict)

    def languages(self) -> list[LanguageReport]:
        return [self.by_language[code] for code in sorted(self.by_language)]


def decode_audio(path: Path, rate: int = SAMPLE_RATE) -> Any:
    """Audio file → the int16 mono array the microphone would have produced.

    Decoded with PyAV directly rather than with ``faster_whisper.audio.decode_audio``. That
    helper in faster-whisper 1.2.1 calls ``av.open(..., metadata_errors="ignore")``, and PyAV
    removed that keyword by version 19 - so the helper raises ``TypeError`` before reading a
    single sample. Going straight to PyAV also means the resampling here is explicit: mono,
    16 kHz, int16, which is exactly what the microphone path produces and what
    ``wake.transcribe_detailed`` expects.

    A stream that decodes to nothing returns an empty array rather than raising, so the caller
    scores it as a total miss instead of crashing the whole run on one bad clip.
    """
    import av
    import numpy as np
    from av.audio.resampler import AudioResampler

    container = av.open(str(path))
    try:
        stream = container.streams.audio[0]
        resampler = AudioResampler(format="s16", layout="mono", rate=rate)
        chunks = []
        for frame in container.decode(stream):
            for out in resampler.resample(frame):
                chunks.append(out.to_ndarray().reshape(-1))
        if not chunks:
            return np.zeros(0, dtype=np.int16)
        return np.concatenate(chunks).astype(np.int16)
    finally:
        container.close()


def _args_match(expected: dict[str, Any], actual: dict[str, Any]) -> bool:
    """Whether `actual` satisfies `expected`.

    Only the keys the clip names are compared, so a clip can assert "this was a volume command"
    without pinning every optional field the tool accepts. Numbers are compared after coercion
    because a pack can deliver 50 and a manifest can write "50".
    """
    for key, want in expected.items():
        if key not in actual:
            return False
        got = actual[key]
        if isinstance(want, int | float) and isinstance(got, int | float):
            if float(want) != float(got):
                return False
        elif str(want).strip().lower() != str(got).strip().lower():
            return False
    return True


def score_clip(clip: corpus.Clip, heard: str, detected: str, match: Any) -> ClipResult:
    """Score one already-transcribed clip. Pure: no audio, no model, so it is testable."""
    result = ClipResult(clip=clip, heard=heard, detected_language=detected,
                        counts=wer.counts(clip.text, heard))
    if not clip.intent_tool:
        return result
    if match is None:
        result.intent_ok = False
        result.detail = "no intent matched"
        return result
    result.matched_tool = getattr(match, "tool", "")
    result.matched_args = dict(getattr(match, "args", {}) or {})
    if result.matched_tool != clip.intent_tool:
        result.intent_ok = False
        result.detail = f"tool was {result.matched_tool}, expected {clip.intent_tool}"
        return result
    if not _args_match(clip.intent_args, result.matched_args):
        result.intent_ok = False
        result.detail = f"args {result.matched_args} do not include {clip.intent_args}"
        return result
    result.intent_ok = True
    return result


def run(clips: list[corpus.Clip], *, model: str = "", cache: Path = corpus.CLIPS_DIR,
        force: bool = False, progress: Callable[[str], None] | None = None,
        transcriber: Callable[[Any, str | None, str], tuple[str, str]] | None = None,
        matcher: Callable[[str, str], Any] | None = None,
        auto_language: bool = False) -> Report:
    """Transcribe and score every clip.

    The default transcriber is handed each clip's declared language, because that is what the
    product does: `WakeListener.request_language` passes the configured code to a multilingual
    model, and only asks the model to guess when the user has chosen "auto". Measuring with
    ``language=None`` on every clip would score a mode nobody runs - and it measured badly in a
    way that looks like a recognition failure but is not. A Hindi utterance is full of English
    loanwords ("chrome", "volume"), so Whisper's own language detector often picks English and
    then transcribes Devanagari phonetically as Latin: "क्रोम खोलो" came back as "Grom kolu",
    and "गाना चलाओ" was detected as Hebrew. None of that happens when the language is given.

    Set `auto_language=True` to measure the guessing mode on purpose. It is worth measuring (a
    user on "auto" gets exactly that behaviour) but it is a different question, so it is a
    different run rather than the default.

    **`model` is empty by default, and that is the point.** Empty means "the model the product
    would load for this clip's language" (`languages.resolve_model`): ``base.en`` for English,
    ``small`` for Hindi. Passing one fixed name for the whole run measures a configuration that
    cannot happen. Hindi through ``base`` gave correct words in Arabic script; Hindi through
    ``small`` gave "क्रों खोलो" for "क्रोम खोलो". Both are real model behaviour, neither is what
    a Hindi user gets, and choosing one as the headline would misreport the product.

    `transcriber` and `matcher` are injectable so the harness can be tested without a model or
    a pack: the defaults are the real ones. A transcriber receives the audio, the language to
    expect, and the model to use, in that order.
    """
    if transcriber is None or matcher is None:
        from ... import wake
        from .. import nlu

        if transcriber is None:
            def transcriber(pcm: Any, language: str | None, chosen: str) -> tuple[str, str]:  # type: ignore[misc]
                return wake.transcribe_detailed(_stt(chosen), pcm, language)
        if matcher is None:
            def matcher(text: str, language: str) -> Any:  # type: ignore[misc]
                return nlu.match_all(text, language)[0] if nlu.match_all(text, language) else None

    results: list[ClipResult] = []
    models_used: set[str] = set()
    for clip in clips:
        if progress is not None:
            progress(f"{clip.id} ({clip.language})")
        try:
            audio, synthesized = corpus.build_audio(clip, cache=cache, force=force)
        except corpus.CorpusError as exc:
            results.append(ClipResult(clip=clip, heard="", detected_language="", counts=wer.Counts(0, 0, 0, 0),
                                      detail=str(exc)))
            continue
        pcm = decode_audio(audio)
        # The language the recogniser is told to expect, decided here rather than inside the
        # default transcriber. Deciding it in one place is what makes `auto_language` mean the
        # same thing whether the transcriber is the real Whisper or a test double.
        asked = None if auto_language else clip.language
        # The model production would load for this clip. Not one model for the whole run:
        # `base.en` is right for English and cannot do Hindi at all, so a single name would
        # misreport one of the two languages whichever name was picked.
        chosen = languages.resolve_model(clip.language, model)
        models_used.add(chosen)
        heard, detected = transcriber(pcm, asked, chosen)
        # Match in the language that was asked for, falling back to what the model reported.
        # Not the other way round: the packs are keyed by language, and a clip labelled hi whose
        # audio was misdetected as en must still be matched the way the product matches it for a
        # Hindi user - otherwise the benchmark invents a failure the product never has.
        match = matcher(heard, detected or clip.language) if auto_language else matcher(heard, clip.language)
        result = score_clip(clip, heard, detected, match)
        if synthesized:
            result.detail = (result.detail + " " if result.detail else "") + "(audio was synthesised)"
        results.append(result)

    report = Report(clip_results=results, model=", ".join(sorted(models_used)) or model)
    for code, group in corpus.by_language(clips).items():
        wanted = {clip.id for clip in group}
        report.by_language[code] = LanguageReport(
            language=code, results=[r for r in results if r.clip.id in wanted])
    return report


_STT_CACHE: dict[str, Any] = {}


def _stt(model: str) -> Any:
    """One loaded model per process; loading Whisper is seconds and this loop is many clips."""
    if model not in _STT_CACHE:
        from faster_whisper import WhisperModel

        _STT_CACHE[model] = WhisperModel(model, device="cpu", compute_type="int8")
    return _STT_CACHE[model]


def format_report(report: Report) -> str:
    """A plain-text report. Plain text because it gets pasted into STATUS.md verbatim."""
    lines: list[str] = [f"model: {report.model}", ""]
    header = f"{'language':8}  {'clips':>5}  {'words':>5}  {'WER':>6}  {'intent':>6}  sources"
    lines.append(header)
    lines.append("-" * len(header))
    for language in report.languages():
        counts = language.counts
        accuracy = language.intent_accuracy
        lines.append(
            f"{language.language:8}  {len(language.results):>5}  {counts.reference_words:>5}  "
            f"{counts.rate:>6.1%}  {('n/a' if accuracy is None else f'{accuracy:.0%}'):>6}  "
            f"{', '.join(sorted(language.sources))}"
        )
    lines.append("")
    lines.append("per clip:")
    for result in report.clip_results:
        verdict = "" if result.intent_ok is None else ("ok" if result.intent_ok else "MISS")
        detail = f"  <- {result.detail}" if result.detail else ""
        lines.append(
            f"  {result.clip.id:22} {result.counts.rate:6.1%}  {verdict:4}  "
            f"heard: {result.heard!r}{detail}"
        )
    lines.append("")
    lines.append("A synthetic clip measures the pipeline, not a person speaking. Treat this as a")
    lines.append("floor. Real recordings are T7.2.")
    return "\n".join(lines)
