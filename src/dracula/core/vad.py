"""Voice Activity Detection (Silero / WebRTC when installed, spectral/energy/ZCR fallback) (C5.4)."""

from __future__ import annotations

import importlib.util
import math
from typing import Any, Literal

from . import accel

VadBackend = Literal["silero", "webrtcvad", "spectral"]


def _as_floats(pcm: Any) -> list[float]:
    if pcm is None:
        return []
    if isinstance(pcm, bytes | bytearray):
        import struct

        n = len(pcm) // 2
        if n == 0:
            return []
        return [float(x) for x in struct.unpack(f"<{n}h", pcm[: n * 2])]
    try:
        return [float(x) for x in pcm]
    except TypeError:
        return []


class VoiceActivityDetector:
    """Gates silent/noisy chunks before any STT call runs and detects barge-in speech."""

    def __init__(
        self,
        *,
        sample_rate: int = 16000,
        energy_threshold: float = 180.0,
        min_speech_ms: float = 120.0,
        prefer_backend: str = "auto",
    ) -> None:
        self.sample_rate = max(8000, sample_rate)
        self.energy_threshold = float(energy_threshold)
        self.min_speech_ms = float(min_speech_ms)
        self.noise_floor = energy_threshold * 0.4
        self.backend: VadBackend = self._pick_backend(prefer_backend)

    @staticmethod
    def _pick_backend(prefer: str) -> VadBackend:
        if prefer in ("silero", "webrtcvad", "spectral"):
            if prefer == "silero" and importlib.util.find_spec("silero_vad") is not None:
                return "silero"
            if prefer == "webrtcvad" and importlib.util.find_spec("webrtcvad") is not None:
                return "webrtcvad"
            return "spectral"
        if importlib.util.find_spec("silero_vad") is not None:
            return "silero"
        if importlib.util.find_spec("webrtcvad") is not None:
            return "webrtcvad"
        return "spectral"

    def frame_energy_and_zcr(self, samples: list[float]) -> tuple[float, float]:
        """Compute RMS amplitude (int16 scale) and zero-crossing rate (0..1)."""
        n = len(samples)
        if n == 0:
            return 0.0, 0.0
        sq = 0.0
        crossings = 0
        prev_pos = samples[0] >= 0.0
        for s in samples:
            sq += s * s
            cur_pos = s >= 0.0
            if cur_pos != prev_pos:
                crossings += 1
                prev_pos = cur_pos
        rms = math.sqrt(sq / n)
        zcr = crossings / max(1, n - 1)
        return rms, zcr

    def is_speech_frame(self, pcm_frame: Any) -> bool:
        """Fast per-frame check used during streaming wake & barge-in detection."""
        fast = accel.vad_rms_zcr_i16(pcm_frame)
        if fast is not None:
            rms, zcr = fast
        else:
            samples = _as_floats(pcm_frame)
            if not samples:
                return False
            rms, zcr = self.frame_energy_and_zcr(samples)
        threshold = max(self.energy_threshold, self.noise_floor * 2.2)
        # Voice typically spans 0.002 <= ZCR <= 0.68 (wide enough for crisp English fricatives).
        active = rms >= threshold and 0.002 <= zcr <= 0.68
        if not active and rms > 0.0:
            self.noise_floor += (rms - self.noise_floor) * 0.05
        return active

    def speech_ratio(self, pcm: Any) -> float:
        """Fraction of 40 ms windows inside `pcm` that contain speech energy."""
        win = max(160, int(self.sample_rate * 0.04))
        fast = accel.vad_count_speech_i16(
            pcm, win=win, energy_threshold=self.energy_threshold, noise_floor=self.noise_floor,
        )
        if fast is not None:
            voiced, total, new_nf = fast
            self.noise_floor = new_nf
            return voiced / max(1, total)
        samples = _as_floats(pcm)
        if len(samples) < win:
            return 1.0 if self.is_speech_frame(samples) else 0.0
        total = 0
        voiced = 0
        for start in range(0, len(samples) - win + 1, win):
            total += 1
            if self.is_speech_frame(samples[start : start + win]):
                voiced += 1
        return voiced / max(1, total)

    def is_speech(self, pcm: Any) -> bool:
        """Return True only when voiced audio exceeds `min_speech_ms` across `pcm`."""
        win = max(160, int(self.sample_rate * 0.04))
        min_windows = max(1, math.ceil(self.min_speech_ms / 40.0))
        fast = accel.vad_count_speech_i16(
            pcm, win=win, energy_threshold=self.energy_threshold, noise_floor=self.noise_floor,
        )
        if fast is not None:
            voiced, _total, new_nf = fast
            self.noise_floor = new_nf
            return voiced >= min_windows
        samples = _as_floats(pcm)
        if not samples:
            return False
        if len(samples) < win:
            return self.is_speech_frame(samples)
        voiced = sum(
            1
            for start in range(0, len(samples) - win + 1, win)
            if self.is_speech_frame(samples[start : start + win])
        )
        return voiced >= min_windows
