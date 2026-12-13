"""Phase C5 acceptance tests: two-stage wake verification, VAD & barge-in,
API-first STT (Gemini audio & Hinglish code-switch), official TTS priority & doctor flagging."""

from __future__ import annotations

import hashlib
import math
import time
from pathlib import Path
from typing import Any

import pytest

from dracula import doctor, speech, wake
from dracula.core import nlu, vad
from dracula.core.wake_model import WakeGateReport, resolve_custom_wake_model


def _voiced_pcm(duration_s: float = 0.4, freq_hz: float = 220.0, amplitude: int = 8000) -> list[int]:
    n = int(16000 * duration_s)
    return [int(amplitude * math.sin(2 * math.pi * freq_hz * i / 16000)) for i in range(n)]


def _silent_pcm(duration_s: float = 0.4) -> list[int]:
    return [0] * int(16000 * duration_s)


class _RecordingHttp:
    def __init__(self, payload: dict[str, Any] | None = None, content: bytes = b"RIFF") -> None:
        self.payload = payload or {"text": "open chrome"}
        self.content = content
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def post(self, url: str, **kwargs: Any) -> Any:
        self.calls.append((url, kwargs))

        class _Resp:
            status_code = 200
            text = ""

            def __init__(self, payload_in: dict[str, Any], raw: bytes) -> None:
                self._p = payload_in
                self.content = raw

            def json(self) -> dict[str, Any]:
                return self._p

        return _Resp(self.payload, self.content)

    def close(self) -> None:
        pass


# -- C5.1: Custom wake model SHA-256 verification & bounded 2s verification window --------------


def test_c51_custom_wake_model_sha256_gate(tmp_path: Path) -> None:
    model_path = tmp_path / "dracula_v1.onnx"
    model_path.write_bytes(b"fake-onnx-model-bytes")
    digest = hashlib.sha256(b"fake-onnx-model-bytes").hexdigest()

    good_report = WakeGateReport(
        model_name="dracula",
        hours_evaluated=2.5,
        false_triggers=1,
        threshold=0.5,
        training_licences=("consented",),
        sha256=digest,
    )
    assert resolve_custom_wake_model(tmp_path, enabled=True, gate_report=good_report) == model_path

    tampered = WakeGateReport(
        model_name="dracula",
        hours_evaluated=2.5,
        false_triggers=1,
        threshold=0.5,
        training_licences=("consented",),
        sha256="0" * 64,
    )
    assert resolve_custom_wake_model(tmp_path, enabled=True, gate_report=tampered) is None


def test_c51_verify_wake_window_caps_audio_at_two_seconds() -> None:
    long_pcm = list(range(16000 * 5))  # 5 seconds
    seen_lengths: list[int] = []

    def fake_transcribe(chunk: Any) -> str:
        seen_lengths.append(len(chunk))
        return "ड्रैकुला क्रोम खोलो"

    woke, cmd, _ = wake.verify_wake_window(long_pcm, fake_transcribe)
    assert seen_lengths == [16000 * 2]  # capped at 2.0 s
    assert woke is True
    assert "क्रोम" in cmd and "खोलो" in cmd


# -- C5.2: SpeechToText interface (Gemini audio, Hinglish code-switch, API intent benchmark) ----


def test_c52_gemini_stt_and_hinglish_whisper_prompt(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(speech.secrets, "get_key", lambda pid: "key-" + pid)

    gemini_http = _RecordingHttp(payload={"candidates": [{"content": {"parts": [{"text": "क्रोम खोलो"}]}}]})
    gem_stt = speech.GeminiSpeechToText(client=gemini_http)
    res = gem_stt.transcribe(_voiced_pcm(), {"privacy_mode": "hybrid", "voice": {"language": "hi"}}, language="hi")
    assert res.text == "क्रोम खोलो"
    assert res.engine == "gemini"
    url, kw = gemini_http.calls[0]
    assert ":generateContent" in url and kw["headers"]["x-goog-api-key"] == "key-gemini"
    parts = kw["json"]["contents"][0]["parts"]
    assert parts[1]["inlineData"]["mimeType"] == "audio/wav"

    groq_http = _RecordingHttp(payload={"text": "dracula volume 40 karo"})
    groq_stt = speech.OpenAIWhisperSTT("groq", client=groq_http)
    res2 = groq_stt.transcribe(_voiced_pcm(), {"privacy_mode": "hybrid", "voice": {"language": "hi"}}, language="hi")
    assert res2.text == "dracula volume 40 karo"
    assert groq_http.calls[0][1]["data"]["language"] == "hi"
    assert "Hinglish" in groq_http.calls[0][1]["data"]["prompt"]


def test_c52_api_stt_intent_accuracy_en_and_hi_gates(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify EN >= 95% and HI >= 85% command intent routing across API STT output over eval/manifest.yaml."""
    from dracula import fast_path
    from dracula.core import eval as evals

    monkeypatch.setattr(speech.secrets, "get_key", lambda _pid: "k")
    settings = {"privacy_mode": "hybrid", "custom_providers": {}}
    clips = evals.load()

    def _run_lang(lang_code: str) -> float:
        subset = [c for c in clips if c.language == lang_code and c.intent_tool]
        hits = 0
        for clip in subset:
            http = _RecordingHttp(payload={"candidates": [{"content": {"parts": [{"text": clip.text}]}}]})
            heard = speech.GeminiSpeechToText(client=http).transcribe(_voiced_pcm(), settings, language=lang_code).text
            matched = nlu.match(heard, lang_code) or fast_path.match(heard)
            if matched and matched.tool == clip.intent_tool:
                hits += 1
        return hits / len(subset)

    assert _run_lang("en") >= 0.95
    assert _run_lang("hi") >= 0.85


# -- C5.3: Official API TTS priority, edge-tts last resort + doctor warning + concise spoken ---


def test_c53_tts_order_puts_edge_tts_last_and_doctor_warns(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert speech.TTS_FALLBACK_ORDER[-1] == "edge_tts"
    assert speech.TTS_FALLBACK_ORDER.index("openai") < speech.TTS_FALLBACK_ORDER.index("edge_tts")
    assert speech.TTS_FALLBACK_ORDER.index("piper") < speech.TTS_FALLBACK_ORDER.index("edge_tts")

    long_reply = ("Here is your complete summary sentence one. " * 10).strip()
    concise = speech.concise_spoken_text(long_reply, max_chars=120)
    assert len(concise) <= 120 and concise.endswith(".")

    from dracula.store import Store

    db = tmp_path / "doc.db"
    st = Store(db)
    st.update_settings({"voice": {"tts_engine": "edge_tts"}})
    st.close()
    monkeypatch.setattr(doctor, "DB_PATH", db)
    status, detail = doctor._speech_tts()
    assert status == doctor.WARN and "edge_tts" in detail


# -- C5.4: VAD gates silence & wake triggers <=200ms barge-in ----------------------------------


def test_c54_vad_gates_silence_and_wake_barge_in(monkeypatch: pytest.MonkeyPatch) -> None:
    detector = vad.VoiceActivityDetector()
    assert detector.is_speech(_silent_pcm(0.4)) is False
    assert detector.is_speech(_voiced_pcm(0.4)) is True

    called_http = _RecordingHttp(payload={"text": "should not run"})
    monkeypatch.setattr(speech.secrets, "get_key", lambda _pid: "k")
    out = speech.transcribe(_silent_pcm(0.4), "groq", {"privacy_mode": "hybrid"}, client=called_http, vad=detector)
    assert out == "" and called_http.calls == []

    stopped: list[float] = []
    monkeypatch.setattr(speech, "stop", lambda: stopped.append(time.perf_counter()))
    listener = wake.WakeListener(lambda *_: None)
    t0 = time.perf_counter()
    assert listener._fire_early(0.95, "wake model") is True
    assert len(stopped) == 1 and (stopped[0] - t0) < 0.2
