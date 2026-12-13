"""An output level from the audio that is actually playing (T4.1).

The orb's `speaking` state needs a level, and the honest source of one is the WAV being played, not
a sine wave invented for the animation. `speech.play` already holds those bytes, so the envelope is
computed from them: one RMS value per window, normalised to 0..1.

Why a separate module rather than a few lines in `gateway.py`: this is the part that can be wrong in
an interesting way - a silent reply, a clip whose whole energy sits in one syllable, a WAV with a
width this does not understand - and a pure function over bytes can be tested on all three without a
speaker. The gateway keeps only the scheduling.
"""

from __future__ import annotations

import io
import wave
from array import array

# Windows per second of audio. 15 is a little under one per display frame: enough for the orb to
# look like sound, few enough that a one-sentence reply does not flood the socket.
LEVEL_RATE_HZ = 15.0
# Below this the clip is treated as silent, so the noise floor of a quiet recording is not amplified
# into a performance.
SILENCE_FLOOR = 0.02


class EnvelopeError(ValueError):
    """The bytes are not a WAV this can read."""


def _decode(wav: bytes) -> tuple[array, int, int]:
    """(samples, sample rate, channels) from a 16-bit PCM WAV. Raises EnvelopeError otherwise."""
    try:
        with wave.open(io.BytesIO(wav), "rb") as handle:
            channels = handle.getnchannels()
            width = handle.getsampwidth()
            rate = handle.getframerate()
            frames = handle.readframes(handle.getnframes())
    except (wave.Error, EOFError) as exc:
        raise EnvelopeError(f"not a readable WAV: {exc}") from exc
    if width != 2:
        # 8-bit and 24-bit clips exist; converting them is a codec's job, and guessing would produce
        # a convincing-looking envelope of the wrong thing.
        raise EnvelopeError(f"only 16-bit PCM is supported, got {width * 8}-bit")
    if not frames:
        raise EnvelopeError("the WAV contains no samples")
    samples = array("h")
    samples.frombytes(frames)
    return samples, rate, channels


def envelope(wav: bytes, rate_hz: float = LEVEL_RATE_HZ) -> list[float]:
    """One normalised level per window of the clip, in play order.

    Normalisation is per clip, not absolute: the purpose is to show the shape of the speech, so a
    quiet recording still moves the orb. A clip that is silent throughout returns all zeroes rather
    than amplifying noise into a performance.
    """
    if rate_hz <= 0:
        raise ValueError("rate_hz must be positive")
    samples, rate, channels = _decode(wav)
    frames = len(samples) // channels
    if frames == 0:
        raise EnvelopeError("the WAV contains no frames")
    window = max(1, int(rate / rate_hz))
    levels: list[float] = []
    for start in range(0, frames, window):
        end = min(start + window, frames)
        total = 0.0
        for index in range(start * channels, end * channels):
            value = samples[index] / 32768.0
            total += value * value
        levels.append((total / ((end - start) * channels)) ** 0.5)
    loudest = max(levels)
    if loudest < SILENCE_FLOOR:
        return [0.0] * len(levels)
    return [min(1.0, level / loudest) for level in levels]


def peak(wav: bytes) -> float:
    """The loudest sample, 0..1. Tells "played" apart from "played but silent"."""
    samples, _rate, _channels = _decode(wav)
    return max((abs(value) / 32768.0 for value in samples), default=0.0)
