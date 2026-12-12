"""T7.3: measure false triggers per 2 hours for a custom `dracula.onnx` openWakeWord model."""

from __future__ import annotations

import argparse
from pathlib import Path

import yaml

from dracula.dracula.wake_model import evaluate_false_triggers


def evaluate_wav(wav_path: Path, model_path: Path, *, threshold: float = 0.5) -> dict:
    import wave

    import numpy as np
    from openwakeword.model import Model

    with wave.open(str(wav_path), "rb") as wf:
        if wf.getframerate() != 16000 or wf.getnchannels() != 1:
            raise ValueError("WAV must be 16 kHz mono PCM.")
        pcm = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16)

    duration_hours = len(pcm) / 16000.0 / 3600.0
    model = Model(wakeword_models=[str(model_path)], inference_framework="onnx")
    key = model_path.stem
    scores: list[float] = []
    for i in range(0, len(pcm) - 1280 + 1, 1280):
        pred = model.predict(pcm[i : i + 1280])
        scores.append(float(pred.get(key, max(pred.values(), default=0.0))))

    report = evaluate_false_triggers(
        scores,
        model_name=key,
        duration_hours=duration_hours,
        threshold=threshold,
    )
    return report.to_dict()


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate false triggers/2h for custom dracula wake model")
    parser.add_argument("wav", type=Path, help="Long TV/conversation recording (16 kHz mono WAV)")
    parser.add_argument("model", type=Path, help="Path to dracula.onnx")
    parser.add_argument("--threshold", type=float, default=0.5)
    parser.add_argument("--out", type=Path, default=Path("eval/wake_gate.yaml"))
    args = parser.parse_args()

    result = evaluate_wav(args.wav, args.model, threshold=args.threshold)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(yaml.safe_dump(result, sort_keys=False), encoding="utf-8")
    print(yaml.safe_dump(result, sort_keys=False))
    return 0 if result["passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
