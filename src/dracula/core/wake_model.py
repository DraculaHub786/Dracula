"""T7.3: custom "dracula" openWakeWord model gating and false-trigger evaluation.

A custom `dracula.onnx` wake model stays behind a flag (`enable_dracula_wake=False`) until a
false-trigger evaluation over at least 2 hours of background TV/conversation audio measures
fewer than 1 false trigger per 2 hours.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import yaml

FRAME_SECONDS = 0.08  # 80 ms openWakeWord frame (1280 samples @ 16 kHz)
MIN_GATE_HOURS = 2.0
MAX_FALSE_TRIGGERS_PER_2H = 1.0


@dataclass(frozen=True)
class WakeGateReport:
    """Result of evaluating a custom wake model against long background audio."""

    model_name: str
    hours_evaluated: float
    false_triggers: int
    threshold: float
    training_licences: tuple[str, ...] = ()
    sha256: str = ""

    @property
    def false_triggers_per_2h(self) -> float:
        if self.hours_evaluated <= 0:
            return float("inf")
        return (self.false_triggers / self.hours_evaluated) * 2.0

    @property
    def passed(self) -> bool:
        return (
            self.hours_evaluated >= MIN_GATE_HOURS
            and self.false_triggers_per_2h < MAX_FALSE_TRIGGERS_PER_2H
            and bool(self.training_licences)
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            **asdict(self),
            "training_licences": list(self.training_licences),
            "false_triggers_per_2h": round(self.false_triggers_per_2h, 4),
            "passed": self.passed,
        }


def count_false_triggers(
    scores: Sequence[float],
    *,
    threshold: float = 0.5,
    cooldown_frames: int = 25,
) -> int:
    """Count distinct threshold crossings separated by at least `cooldown_frames` (2 s default)."""
    triggers = 0
    cooldown = 0
    for score in scores:
        if cooldown > 0:
            cooldown -= 1
            continue
        if float(score) >= threshold:
            triggers += 1
            cooldown = max(1, cooldown_frames)
    return triggers


def evaluate_false_triggers(
    scores: Sequence[float],
    *,
    model_name: str = "dracula",
    duration_hours: float | None = None,
    threshold: float = 0.5,
    cooldown_frames: int = 25,
    training_licences: tuple[str, ...] = ("edge-tts (LGPL-3.0 synthetic)", "consented user voice"),
) -> WakeGateReport:
    """Evaluate frame scores against the `< 1 false trigger per 2 hours` gate."""
    hours = duration_hours if duration_hours is not None else (len(scores) * FRAME_SECONDS) / 3600.0
    triggers = count_false_triggers(scores, threshold=threshold, cooldown_frames=cooldown_frames)
    return WakeGateReport(
        model_name=model_name,
        hours_evaluated=round(float(hours), 6),
        false_triggers=triggers,
        threshold=threshold,
        training_licences=tuple(training_licences),
    )


def load_gate_report(path: Path) -> WakeGateReport | None:
    if not path.is_file():
        return None
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        return None
    return WakeGateReport(
        model_name=str(raw.get("model_name") or "dracula"),
        hours_evaluated=float(raw.get("hours_evaluated") or 0.0),
        false_triggers=int(raw.get("false_triggers") or 0),
        threshold=float(raw.get("threshold") or 0.5),
        training_licences=tuple(str(x) for x in (raw.get("training_licences") or ())),
        sha256=str(raw.get("sha256") or "").strip().lower(),
    )


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def resolve_custom_wake_model(
    models_dir: Path,
    *,
    enabled: bool = False,
    gate_report: WakeGateReport | None = None,
) -> Path | None:
    """Return `dracula*.onnx` only when behind-the-flag opt-in is True, gate passed, and checksum matches."""
    if not enabled or gate_report is None or not gate_report.passed:
        return None
    candidates = sorted(models_dir.glob("dracula*.onnx"))
    if not candidates:
        return None
    picked = candidates[-1]
    if gate_report.sha256 and file_sha256(picked) != gate_report.sha256:
        return None
    return picked
