"""Word error rate, computed the standard way (T2.5).

WER is ``(substitutions + deletions + insertions) / reference words``. It is not "percentage of
wrong words": an inserted word costs as much as a dropped one, because a transcript with extra
words is as unusable to the pack matcher as one missing them. This matters - a metric that
counts only substitutions reports a *lower* error rate than reality, and reality is the number
that decides whether Hindi is good enough to ship.

Two deliberate choices:

* **Normalisation happens before counting.** Case, punctuation, the danda, Devanagari digits and
  the nukta are folded by `dracula.text.normalise`, the same function the NLU packs use.
  Measuring against a different normalisation than the matcher uses would measure a system
  nobody runs.
* **The counts are returned, not just the ratio.** "WER 0.20" hides whether the errors were
  insertions (Whisper hallucinating) or deletions (Whisper dropping words), and those point at
  completely different fixes. `Counts` carries all four numbers.
"""

from __future__ import annotations

from dataclasses import dataclass

from .. import text as textlib


def tokens(text: str) -> list[str]:
    """The words of `text` in the form WER counts them: folded, lower-case, no punctuation."""
    return [token.lower for token in textlib.words(textlib.normalise(text or ""))]


@dataclass(frozen=True)
class Counts:
    """Edit operations between a reference and a hypothesis."""

    substitutions: int
    deletions: int
    insertions: int
    reference_words: int

    @property
    def errors(self) -> int:
        return self.substitutions + self.deletions + self.insertions

    @property
    def rate(self) -> float:
        """WER in [0, inf). A perfect transcript is 0.0.

        An empty reference divides by zero. It is a broken clip, not a perfect one: a hypothesis
        invented for silence is an error, so that case is 1.0 rather than 0.0.
        """
        if self.reference_words == 0:
            return 0.0 if self.insertions == 0 else 1.0
        return self.errors / self.reference_words


def counts(reference: str, hypothesis: str) -> Counts:
    """Align two transcripts and count substitutions, deletions and insertions."""
    ref, hyp = tokens(reference), tokens(hypothesis)
    # Levenshtein over tokens, with a backtrace so each step is known to be *which* edit.
    height, width = len(ref) + 1, len(hyp) + 1
    distance = [[0] * width for _ in range(height)]
    for i in range(height):
        distance[i][0] = i
    for j in range(width):
        distance[0][j] = j
    for i in range(1, height):
        for j in range(1, width):
            cost = 0 if ref[i - 1] == hyp[j - 1] else 1
            distance[i][j] = min(
                distance[i - 1][j - 1] + cost,  # substitute, or match
                distance[i - 1][j] + 1,         # a reference word was dropped
                distance[i][j - 1] + 1,         # a word was invented
            )
    substitutions = deletions = insertions = 0
    i, j = len(ref), len(hyp)
    while i > 0 or j > 0:
        if i > 0 and j > 0 and ref[i - 1] == hyp[j - 1]:
            i, j = i - 1, j - 1
        elif i > 0 and j > 0 and distance[i][j] == distance[i - 1][j - 1] + 1:
            substitutions += 1
            i, j = i - 1, j - 1
        elif i > 0 and distance[i][j] == distance[i - 1][j] + 1:
            deletions += 1
            i -= 1
        else:
            insertions += 1
            j -= 1
    return Counts(substitutions, deletions, insertions, len(ref))


def aggregate(results: list[Counts]) -> Counts:
    """Corpus-level counts: sum the operations, not the per-clip ratios.

    Averaging per-clip WER would weight a three-word clip as heavily as a twelve-word one, so
    one badly-heard short phrase could dominate the headline number.
    """
    return Counts(
        substitutions=sum(c.substitutions for c in results),
        deletions=sum(c.deletions for c in results),
        insertions=sum(c.insertions for c in results),
        reference_words=sum(c.reference_words for c in results),
    )
