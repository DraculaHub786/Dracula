"""T4.1: `speech.play` reports the reply as sound, from the audio it is playing.

The orb's `speaking` state is only honest if the level it shows comes from the bytes being sent to
the speaker. `play` is the single choke point every spoken word passes through - the cloud voice and
the Windows voice both land here - so the contract that matters is: start, a level per window, end,
in that order, and playback still happens exactly once.

These tests replace `host.play_wav` with a recorder. No speaker is required, which is also why the
gateway's observer can be tested on a build machine with no audio device.
"""

from __future__ import annotations

import io
import math
import wave
from array import array

import pytest

from dracula import host, speech


def wav_of(samples: list[float], rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        frames = array("h")
        frames.extend(int(max(-1.0, min(1.0, value)) * 32767) for value in samples)
        handle.writeframes(frames.tobytes())
    return buf.getvalue()


def tone(seconds: float, amplitude: float) -> list[float]:
    rate = 16000
    return [amplitude * math.sin(2 * math.pi * 220 * i / rate) for i in range(int(seconds * rate))]


@pytest.fixture
def recorder(monkeypatch: pytest.MonkeyPatch):
    """Capture (a) what the observer was told and (b) what was sent to the audio device."""
    played: list[bytes] = []
    reports: list[tuple[bool, float]] = []

    monkeypatch.setattr(host, "play_wav", lambda data: played.append(data))
    monkeypatch.setattr(speech, "LEVEL_RATE_HZ", 60.0, raising=False)  # keep the test under a second
    try:
        yield played, reports
    finally:
        speech.set_play_observer(None)


def test_play_reports_start_levels_and_end(recorder):
    played, reports = recorder
    speech.set_play_observer(lambda active, level: reports.append((active, level)))
    clip = wav_of(tone(0.3, 0.8))
    speech.play(clip)

    assert played == [clip], "the clip must reach the device exactly once"
    assert reports, "the observer must be told something"
    assert reports[0][0] is True, "the first report is the start of the clip"
    assert reports[-1] == (False, 0.0), "the last report ends the clip and zeroes the level"
    assert all(active for active, _ in reports[:-1]), "everything before the end is while it plays"
    # The levels are the clip's own, so a tone at 0.8 amplitude must show real movement, not zeroes.
    assert max(level for _, level in reports) > 0.5


def test_a_silent_clip_reports_silence_rather_than_fake_motion(recorder):
    played, reports = recorder
    speech.set_play_observer(lambda active, level: reports.append((active, level)))
    speech.play(wav_of([0.0] * 16000))

    assert played, "a silent clip is still played: silence is a valid thing to say"
    assert max(level for _, level in reports) == 0.0


def test_playback_continues_when_no_observer_is_installed(recorder):
    played, _reports = recorder
    speech.set_play_observer(None)
    clip = wav_of(tone(0.1, 0.6))
    speech.play(clip)
    assert played == [clip]


def test_an_unreadable_clip_still_plays(recorder):
    """A backend that returns something the envelope cannot parse must not silence the reply."""
    played, reports = recorder
    speech.set_play_observer(lambda active, level: reports.append((active, level)))
    speech.play(b"not a wav at all")
    assert played == [b"not a wav at all"], "the bytes are still handed to the audio device"
    assert reports == [(True, 0.0), (False, 0.0)]


def test_a_failing_observer_does_not_stop_playback(recorder):
    played, _reports = recorder

    def broken(active: bool, level: float) -> None:
        raise RuntimeError("the HUD socket is gone")

    speech.set_play_observer(broken)
    clip = wav_of(tone(0.1, 0.5))
    speech.play(clip)  # must not raise
    assert played == [clip]


def test_clearing_the_observer_stops_the_reports(recorder):
    _played, reports = recorder
    speech.set_play_observer(lambda active, level: reports.append((active, level)))
    speech.set_play_observer(None)
    speech.play(wav_of(tone(0.1, 0.5)))
    assert reports == []
