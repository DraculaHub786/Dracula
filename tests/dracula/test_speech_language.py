"""T2.2: the language reaches every speech engine, and the reply voice follows it.

The bug was five hard-coded ``"en"`` literals - an OpenAI form field, a Deepgram param, an
ElevenLabs field, an AssemblyAI field and a Riva ``language_code="en-US"`` - so a Hindi
utterance was sent to every engine asking for English. Nothing raised; the transcription came
back wrong, which reads exactly like a bad microphone.

These tests use a recording HTTP client, so they assert on the request that would go over the
wire rather than on a local variable. A stub returning a canned transcript proves the panel is
wired; checking the body proves what was asked for, which is the part that was wrong.
"""

from __future__ import annotations

from typing import Any

import pytest

from dracula import speech
from dracula.dracula import languages as lang


class RecordingResponse:
    def __init__(self, payload: dict[str, Any] | None = None, content: bytes = b"") -> None:
        self.status_code = 200
        self._payload = payload or {"text": "ok"}
        self.content = content

    def json(self) -> dict[str, Any]:
        return self._payload


class RecordingClient:
    """Stands in for httpx.Client and keeps every request so it can be inspected."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def post(self, url: str, **kwargs: Any) -> RecordingResponse:
        self.calls.append({"url": url, **kwargs})
        if url.endswith("/v2/upload"):
            return RecordingResponse({"upload_url": "https://example/uploaded.wav"})
        if url.endswith("/v2/transcript"):
            return RecordingResponse({"id": "tid"})
        if "/v1/listen" in url:
            # Deepgram nests the transcript; a flat {"text": ...} is what every other engine
            # returns and would let this stub accept a shape the real API does not send.
            return RecordingResponse({"results": {"channels": [{"alternatives": [{"transcript": "ok"}]}]}})
        return RecordingResponse({"text": "transcribed"})

    def get(self, url: str, **kwargs: Any) -> RecordingResponse:
        return RecordingResponse({"status": "completed", "text": "transcribed"})

    def close(self) -> None:
        pass

    def last(self) -> dict[str, Any]:
        return self.calls[-1]

    def transcript_body(self) -> dict[str, Any]:
        return next(c["json"] for c in self.calls if c["url"].endswith("/v2/transcript"))


def _settings(language: str = "auto") -> dict[str, Any]:
    return {"voice": {"language": language}, "privacy_mode": "hybrid"}


@pytest.fixture(autouse=True)
def _fake_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every engine reports a saved key, so none is skipped for want of one."""
    monkeypatch.setattr(speech.secrets, "get_key", lambda _name: "test-key")


def _pcm() -> Any:
    import numpy as np

    return np.zeros(1600, dtype=np.int16)


# -- what goes over the wire ----------------------------------------------------------------------

def test_openai_request_carries_hi():
    """The work order's own test: the outgoing request must say `hi`, not `en`."""
    client = RecordingClient()
    speech.transcribe(_pcm(), "openai", _settings("hi"), client=client)
    assert client.last()["data"]["language"] == "hi"


def test_openai_request_omits_language_to_detect():
    """An absent field is not the same as "en": omitting it is what lets Whisper detect."""
    client = RecordingClient()
    speech.transcribe(_pcm(), "openai", _settings("auto"), client=client)
    assert "language" not in client.last()["data"]


def test_deepgram_uses_a_detect_flag_rather_than_the_word_english():
    client = RecordingClient()
    speech.transcribe(_pcm(), "deepgram", _settings("auto"), client=client)
    params = client.last()["params"]
    assert params["detect_language"] == "true"
    assert "language" not in params


def test_deepgram_request_carries_hi():
    client = RecordingClient()
    speech.transcribe(_pcm(), "deepgram", _settings("hi"), client=client)
    assert client.last()["params"]["language"] == "hi"


def test_elevenlabs_request_carries_hi():
    client = RecordingClient()
    speech.transcribe(_pcm(), "elevenlabs", _settings("hi"), client=client)
    assert client.last()["data"]["language_code"] == "hi"


def test_assemblyai_asks_for_detection_when_no_language_is_chosen():
    client = RecordingClient()
    speech.transcribe(_pcm(), "assemblyai", _settings("auto"), client=client)
    body = client.transcript_body()
    assert body["language_detection"] is True
    assert "language_code" not in body


def test_assemblyai_request_carries_hi():
    client = RecordingClient()
    speech.transcribe(_pcm(), "assemblyai", _settings("hi"), client=client)
    assert client.transcript_body()["language_code"] == "hi"


def test_language_defaults_to_the_setting_when_the_caller_does_not_pass_one():
    """A caller not yet taught about languages still gets the user's choice."""
    client = RecordingClient()
    speech.transcribe(_pcm(), "openai", _settings("hi"), client=client)
    assert client.last()["data"]["language"] == "hi"


def test_an_english_only_model_name_forces_english_even_with_a_hindi_preference():
    """The engine cannot honour `hi` if the model it is running cannot either."""
    assert lang.engine_code("hi", "base.en") == "en"
    assert lang.engine_code("hi", "small") == "hi"


# -- the reply voice ------------------------------------------------------------------------------

def test_hindi_gets_a_hindi_voice():
    assert lang.edge_voice("hi").startswith("hi-IN-")


def test_marathi_has_its_own_voice_and_bhojpuri_falls_back_to_hindi():
    """Edge TTS has no Bhojpuri voice; the work order says to route it through the fallback chain."""
    assert lang.edge_voice("mr").startswith("mr-IN-")
    assert lang.edge_voice("bho").startswith("hi-IN-")


def test_english_is_unchanged():
    """The one thing T2.2 must not do is alter English behaviour."""
    assert lang.edge_voice("en") == "en-US-GuyNeural"
    assert lang.edge_voice("auto") == "en-US-GuyNeural"


def test_a_configured_voice_is_kept_only_when_its_language_matches():
    """Picking an English voice and then switching to Hindi should not read Hindi in English."""
    assert lang.edge_voice("hi", "hi-IN-SwaraNeural") == "hi-IN-SwaraNeural"
    assert lang.edge_voice("hi", "en-US-GuyNeural").startswith("hi-IN-")


def test_bcp47_is_what_riva_wants():
    assert lang.bcp47("hi") == "hi-IN"
    assert lang.bcp47("en") == "en-US"
    assert lang.bcp47("klingon") == "en-US"  # falls back rather than emitting a nonsense tag


def test_voice_hints_are_empty_for_english_so_default_selection_is_untouched():
    assert lang.voice_hints("en") == ()
    assert "hindi" in lang.voice_hints("hi")


def test_the_reply_language_comes_from_the_setting():
    assert speech._reply_language(_settings("hi")) == "hi"
    assert speech._reply_language(_settings("auto")) == "en"
    assert speech._reply_language({}) == "en"
