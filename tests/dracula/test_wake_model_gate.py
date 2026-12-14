# path: tests/dracula/test_wake_model_gate.py
"""T7.3: custom 'dracula' wake model stays gated until <1 false trigger per 2 hours."""

from __future__ import annotations

from pathlib import Path

import yaml

from dracula import wake
from dracula.core.wake_model import (
    evaluate_false_triggers,
    load_gate_report,
    resolve_custom_wake_model,
)


def test_t73_gate_rejects_short_or_noisy_runs_and_passes_clean_2h_run(tmp_path: Path) -> None:
    models_dir = tmp_path / "wake"
    models_dir.mkdir()
    custom = models_dir / "dracula_v1.onnx"
    custom.write_bytes(b"onnx-placeholder")

    # Disabled by default -> refused
    clean_2h = evaluate_false_triggers([0.05] * 100, duration_hours=2.5, threshold=0.5)
    assert clean_2h.passed is True
    assert resolve_custom_wake_model(models_dir, enabled=False, gate_report=clean_2h) is None

    # Under 2 hours -> refused even when zero false triggers
    short_run = evaluate_false_triggers([0.05] * 100, duration_hours=1.5, threshold=0.5)
    assert short_run.passed is False
    assert resolve_custom_wake_model(models_dir, enabled=True, gate_report=short_run) is None

    # 1 false trigger in 2 hours (= 1.0/2h, not < 1.0) -> refused
    noisy_scores = [0.05] * 10 + [0.85, 0.86] + [0.05] * 40
    noisy = evaluate_false_triggers(noisy_scores, duration_hours=2.0, threshold=0.5, cooldown_frames=10)
    assert noisy.false_triggers == 1
    assert noisy.passed is False
    assert resolve_custom_wake_model(models_dir, enabled=True, gate_report=noisy) is None

    # 1 false trigger over 2.5 hours (= 0.8/2h < 1.0) -> passes
    clean_long = evaluate_false_triggers(noisy_scores, duration_hours=2.5, threshold=0.5, cooldown_frames=10)
    assert clean_long.passed is True
    assert resolve_custom_wake_model(models_dir, enabled=True, gate_report=clean_long) == custom

    # Without training licences recorded -> refused
    unlicensed = evaluate_false_triggers([0.0] * 10, duration_hours=2.5, training_licences=())
    assert unlicensed.passed is False


def test_t73_wake_model_files_respects_gate_report(tmp_path: Path, monkeypatch) -> None:
    models_dir = tmp_path / "wake"
    models_dir.mkdir()
    (models_dir / "melspectrogram.onnx").write_bytes(b"m")
    (models_dir / "embedding_model.onnx").write_bytes(b"e")
    (models_dir / "hey_jarvis_v0.1.onnx").write_bytes(b"j")
    custom = models_dir / "dracula_v1.onnx"
    custom.write_bytes(b"d")

    monkeypatch.setattr(wake, "MODELS_DIR", models_dir)
    gate_path = tmp_path / "wake_gate.yaml"

    # No gate report -> refuses both un-gated dracula_v1 and implicit hey_jarvis default
    assert wake._model_files(enable_dracula_model=True, gate_report_path=gate_path) is None
    # Explicit opt-in alias loads hey_jarvis fallback cleanly
    selected, _, _ = wake._model_files(enable_dracula_model=True, gate_report_path=gate_path, include_jarvis_alias=True)
    assert selected.name.startswith("hey_jarvis")

    # Passing gate report -> selects dracula_v1.onnx
    gate_path.write_text(yaml.safe_dump({
        "model_name": "dracula",
        "hours_evaluated": 2.5,
        "false_triggers": 0,
        "threshold": 0.5,
        "training_licences": ["edge-tts"],
    }), encoding="utf-8")
    assert load_gate_report(gate_path).passed is True
    selected2, _, _ = wake._model_files(enable_dracula_model=True, gate_report_path=gate_path)
    assert selected2 == custom
