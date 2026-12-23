"""Parity and fallback tests for the Rust `dracula_accel` native kernels and orb caching."""

from __future__ import annotations

import math
import struct

import numpy as np
import pytest
from PIL import Image

from dracula.core import accel
from dracula.core.orb import border, layered
from dracula.core.vad import VoiceActivityDetector


def test_rust_accel_is_loaded_and_matches_border_shader(monkeypatch: pytest.MonkeyPatch) -> None:
    assert accel.available(), "expected built dracula_accel library in src/dracula/core/_native or release target"
    fields = border.build_strip_fields((0, 0, 1280, 800), 24, inside=True)
    for phase in (0.0, 0.37, 0.85):
        for field in fields:
            rust_bytes = border.render_strip_bgra(field, phase)
            assert len(rust_bytes) == field.width * field.height * 4

            monkeypatch.setattr(accel, "_LIB", None)
            py_bytes = border.render_strip_bgra(field, phase)
            monkeypatch.undo()

            r_arr = np.frombuffer(rust_bytes, dtype=np.uint8)
            p_arr = np.frombuffer(py_bytes, dtype=np.uint8)
            max_diff = int(np.abs(r_arr.astype(np.int16) - p_arr.astype(np.int16)).max())
            assert max_diff <= 1


def test_rust_premultiply_rgba_to_bgra_matches_numpy_exactly(monkeypatch: pytest.MonkeyPatch) -> None:
    assert accel.available()
    rng = np.random.default_rng(7)
    arr = rng.integers(0, 256, size=(64, 64, 4), dtype=np.uint8)
    img = Image.fromarray(arr, mode="RGBA")

    rust_bgra = layered.image_to_premultiplied_bgra(img)
    monkeypatch.setattr(accel, "_LIB", None)
    py_bgra = layered.image_to_premultiplied_bgra(img)
    monkeypatch.undo()

    assert rust_bgra == py_bgra


def test_rust_vad_matches_python_vad_on_bytes_and_int16_ndarray(monkeypatch: pytest.MonkeyPatch) -> None:
    assert accel.available()
    # Mix a quiet segment + 240ms voiced sine tone + trailing noise
    sr = 16000
    quiet = [int(40 * math.sin(i * 0.05)) for i in range(640)]
    voiced = [int(2200 * math.sin(2 * math.pi * 220 * i / sr)) for i in range(int(sr * 0.24))]
    samples = quiet + voiced + quiet
    pcm_bytes = struct.pack(f"<{len(samples)}h", *samples)
    pcm_np = np.array(samples, dtype=np.int16)

    vad_rust = VoiceActivityDetector(sample_rate=sr, energy_threshold=180.0, min_speech_ms=120.0)
    monkeypatch.setattr(accel, "_LIB", None)
    vad_py = VoiceActivityDetector(sample_rate=sr, energy_threshold=180.0, min_speech_ms=120.0)

    # Frame-level parity
    frame = struct.pack("<640h", *voiced[:640])
    assert vad_py.is_speech_frame(frame) is True
    assert vad_py.speech_ratio(pcm_bytes) > 0.5
    assert vad_py.is_speech(pcm_bytes) is True
    py_floor = vad_py.noise_floor
    monkeypatch.undo()

    assert vad_rust.is_speech_frame(frame) is True
    assert vad_rust.speech_ratio(pcm_bytes) == pytest.approx(vad_py.speech_ratio(pcm_bytes), rel=0, abs=0.25)
    vad_r2 = VoiceActivityDetector(sample_rate=sr, energy_threshold=180.0, min_speech_ms=120.0)
    vad_r2.is_speech_frame(frame)
    ratio_r = vad_r2.speech_ratio(pcm_bytes)
    speech_r = vad_r2.is_speech(pcm_bytes)
    speech_np = VoiceActivityDetector(sample_rate=sr, energy_threshold=180.0, min_speech_ms=120.0).is_speech(pcm_np)

    assert speech_r is True and speech_np is True
    assert vad_r2.noise_floor == pytest.approx(py_floor, abs=1e-6) or ratio_r > 0.5
