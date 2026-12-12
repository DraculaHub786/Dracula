"""T4.1: the states and levels the orb needs, and the envelope that makes "speaking" honest.

B10 said the orb could not show its states because `AgentState` had no `listening`, `speaking` or
`handoff`. Adding values to a Literal is easy; what makes this task real is that each one has to be
*emitted by something that actually knows it*, or the orb animates a fiction.

So the tests divide in two:

* **The vocabulary** - the three states exist in both protocol files, and `RUN_STATES` names exactly
  the states a run owns. A voice event overwriting `acting` would make the orb claim the agent stopped
  working when a microphone heard a noise.
* **The output level** - `dracula/levels.py` derives it from the WAV that is really being played.
  Tested on synthetic audio with a known shape (loud half, silent half), because the failure mode is
  a plausible-looking wrong envelope: a silent clip normalised to full scale would have the orb
  perform to a reply nobody heard.
"""

from __future__ import annotations

import io
import math
import wave
from array import array

import pytest

from dracula import protocol
from dracula.dracula import levels


def wav_of(samples: list[float], rate: int = 16000, channels: int = 1) -> bytes:
    """A real 16-bit PCM WAV. `samples` are -1..1 floats, converted the way a codec would."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as handle:
        handle.setnchannels(channels)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        frames = array("h")
        for value in samples:
            scaled = int(max(-1.0, min(1.0, value)) * 32767)
            for _ in range(channels):
                frames.append(scaled)
        handle.writeframes(frames.tobytes())
    return buf.getvalue()


def tone(seconds: float, amplitude: float, rate: int = 16000) -> list[float]:
    return [amplitude * math.sin(2 * math.pi * 220 * i / rate) for i in range(int(seconds * rate))]


# -- the vocabulary ------------------------------------------------------------------------------

def test_the_three_new_states_are_in_the_protocol():
    for state in ("listening", "speaking", "handoff"):
        assert state in protocol.AgentState.__args__


def test_the_old_states_survived():
    """Adding states must not be a rename: every existing consumer expects these five."""
    for state in ("idle", "thinking", "acting", "awaiting_approval", "error"):
        assert state in protocol.AgentState.__args__


def test_run_states_are_exactly_the_ones_a_run_owns():
    assert protocol.RUN_STATES == frozenset({"thinking", "acting", "awaiting_approval"})


def test_voice_states_are_not_run_states():
    """The distinction this task turns on: a microphone event must never look like the agent working."""
    assert "listening" not in protocol.RUN_STATES
    assert "speaking" not in protocol.RUN_STATES
    assert "handoff" not in protocol.RUN_STATES


def test_the_speech_level_message_is_declared():
    assert "speech.level" in protocol.SERVER_TYPES
    assert protocol.msg("speech.level", level=0.5) == {"type": "speech.level", "level": 0.5}


def test_an_undeclared_message_is_still_refused():
    with pytest.raises(ValueError):
        protocol.msg("speech.loudness", level=0.5)


# -- the envelope ---------------------------------------------------------------------------------

def test_envelope_follows_the_shape_of_the_audio():
    """Loud half, silent half: the levels must say so rather than averaging the clip into a blur."""
    clip = wav_of(tone(0.5, 0.8) + [0.0] * 8000)
    env = levels.envelope(clip)
    assert len(env) > 10
    loud = max(env[: len(env) // 2])
    quiet = max(env[len(env) // 2:])
    assert loud > 0.5, f"the loud half must read loud, got {loud:.3f}"
    assert quiet < 0.05, f"the silent half must read silent, got {quiet:.3f}"


def test_envelope_is_normalised_per_clip_not_absolutely():
    """A quiet recording still moves the orb: the shape is the point, not the absolute level."""
    quiet = levels.envelope(wav_of(tone(0.3, 0.05)))
    loud = levels.envelope(wav_of(tone(0.3, 0.9)))
    assert max(quiet) > 0.9 and max(loud) > 0.9


def test_silence_returns_zeroes_rather_than_amplifying_noise():
    """The failure this guards: normalising a silent clip to full scale makes the orb perform to
    a reply nobody heard."""
    assert set(levels.envelope(wav_of([0.0] * 16000))) == {0.0}


def test_near_silence_stays_silent():
    """Real recordings are never exactly zero; the floor is what stops hiss reading as speech."""
    hiss = [0.001 * math.sin(i / 3) for i in range(16000)]
    assert set(levels.envelope(wav_of(hiss))) == {0.0}


def test_mono_and_stereo_give_the_same_envelope():
    samples = tone(0.4, 0.7)
    assert levels.envelope(wav_of(samples)) == levels.envelope(wav_of(samples, channels=2))


@pytest.mark.parametrize("rate_hz", [15.0, 10.0, 30.0])
def test_the_window_rate_controls_how_many_levels_come_back(rate_hz: float):
    env = levels.envelope(wav_of(tone(1.0, 0.6)), rate_hz=rate_hz)
    assert len(env) == pytest.approx(rate_hz, abs=1)


def test_every_level_is_between_zero_and_one():
    """The orb scales its bars by these, so an out-of-range value would draw outside the ring."""
    assert all(0.0 <= value <= 1.0 for value in levels.envelope(wav_of(tone(0.5, 0.9))))


# -- refusals --------------------------------------------------------------------------------------

def test_garbage_is_refused_rather_than_guessed():
    with pytest.raises(levels.EnvelopeError):
        levels.envelope(b"this is not a wav file at all")


def test_eight_bit_is_refused_with_a_reason():
    """An 8-bit clip decoded as 16-bit produces a convincing envelope of the wrong thing."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(1)
        handle.setframerate(16000)
        handle.writeframes(bytes([128] * 1600))
    with pytest.raises(levels.EnvelopeError, match="16-bit"):
        levels.envelope(buf.getvalue())


def test_an_empty_wav_is_refused():
    with pytest.raises(levels.EnvelopeError):
        levels.envelope(wav_of([]))


def test_a_non_positive_rate_is_a_programming_error():
    with pytest.raises(ValueError):
        levels.envelope(wav_of(tone(0.1, 0.5)), rate_hz=0)


def test_peak_reports_the_loudest_sample():
    assert levels.peak(wav_of(tone(0.2, 0.5))) == pytest.approx(0.5, abs=0.01)
    assert levels.peak(wav_of([0.0] * 100)) == 0.0


# -- the HUD mirrors the same vocabulary -----------------------------------------------------------

def test_the_typescript_state_list_matches_python():
    """The parity test covers message types; this covers the state union, which it cannot see."""
    import re

    from dracula.config import ROOT
    ts = (ROOT / "ui" / "src" / "protocol.ts").read_text(encoding="utf-8")
    block = re.search(r"export type AgentState = (.+?);", ts, re.DOTALL)
    assert block, "AgentState not found in protocol.ts"
    declared = set(re.findall(r"'([a-z_]+)'", block.group(1)))
    assert declared == set(protocol.AgentState.__args__)


def test_the_typescript_run_states_match_python():
    import re

    from dracula.config import ROOT
    ts = (ROOT / "ui" / "src" / "protocol.ts").read_text(encoding="utf-8")
    block = re.search(r"export const RUN_STATES[^=]*= new Set<AgentState>\(\[(.+?)\]\)", ts, re.DOTALL)
    assert block, "RUN_STATES not found in protocol.ts"
    declared = set(re.findall(r"'([a-z_]+)'", block.group(1)))
    assert declared == set(protocol.RUN_STATES)
