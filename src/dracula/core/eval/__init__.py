"""Measuring how well the speech path actually works (T2.5).

The package exists so the measurement is testable. `scripts/eval_stt.py` is the entry point the
work order names, and it is deliberately thin: it parses arguments, calls `harness.run`, prints
`harness.format_report`. Everything that could be wrong - the word error rate, the manifest
rules, the intent comparison - lives here, where a test can reach it without a microphone or a
model.

    from dracula.dracula import eval as evals
    report = evals.run(evals.load_corpus(), model="base")
    print(evals.format_report(report))
"""

from __future__ import annotations

from .corpus import MANIFEST, Clip, CorpusError, build_audio, by_language, load
from .harness import ClipResult, LanguageReport, Report, format_report, run, score_clip
from .wer import Counts, aggregate, counts, tokens

__all__ = [
    "MANIFEST",
    "Clip",
    "ClipResult",
    "CorpusError",
    "Counts",
    "LanguageReport",
    "Report",
    "aggregate",
    "build_audio",
    "by_language",
    "counts",
    "format_report",
    "load",
    "run",
    "score_clip",
    "tokens",
]
