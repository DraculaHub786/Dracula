"""Speech engines with universal fallback chains (FR-V8, expanded).

Every STT and TTS engine falls back to the next in the chain if it fails. Free engines (edge-tts,
Groq free tier, Google Cloud free tier, Azure free tier) are preferred over paid ones.

STT fallback chain: chosen engine → Groq (free 2000 req/day) → AssemblyAI → Google Cloud (60 min/mo free)
                    → Azure (5 hr/mo free) → local Whisper (always works).
TTS fallback chain: chosen engine → edge-tts (free, no key, 400+ voices) → Piper (local, neural)
                    → Groq PlayAI → Windows voice (always works).

Keys: model providers reuse their existing keys. Deepgram and ElevenLabs keys are in the vault.
edge-tts needs NO key. Piper needs no key (local ONNX models).
"""

from __future__ import annotations

import base64
import io
import logging
import os
import re
import threading
import wave
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import httpx2 as httpx

from . import secrets
from .config import all_specs
from .core import languages as lang
from .providers import catalog

log = logging.getLogger(__name__)

SAMPLE_RATE = 16000
TIMEOUT_S = 20.0
# How often a level is reported while speaking. Matches dracula.levels.LEVEL_RATE_HZ.
LEVEL_RATE_HZ = 15.0
VOICESTUDIO_URL = os.environ.get("VOICESTUDIO_URL", "http://127.0.0.1:3900")


@dataclass(frozen=True)
class Engine:
    id: str
    label: str
    kind: str  # local | openai | deepgram | elevenlabs | riva | voicestudio | unavailable
    model: str = ""
    voice: str = ""
    note: str = ""


STT_ENGINES: tuple[Engine, ...] = (
    Engine("auto", "Automatic (best ready key, else local)", "auto",
           note="Wake stays local; commands use Gemini/Groq/etc. when a key is saved, otherwise local Whisper."),
    Engine("local", "On this computer (Whisper base)", "local", note="Private. Small model; can mishear accents."),
    Engine("gemini", "Google Gemini · Audio STT", "gemini", "",
           note="Uses your Gemini API key; supports Hindi, English & Hinglish."),
    Engine("groq", "Groq · Whisper large v3 turbo", "openai", "whisper-large-v3-turbo",
           note="FREE: 2,000 req/day. Fast and accurate."),
    Engine("openai", "OpenAI · GPT-4o mini transcribe", "openai", "gpt-4o-mini-transcribe"),
    Engine("deepgram", "Deepgram · Nova 3", "deepgram", "nova-3",
           note="$200 free credit on signup. Key: deepgram"),
    Engine("elevenlabs", "ElevenLabs · Scribe", "elevenlabs", "scribe_v1",
           note="Key: elevenlabs"),
    Engine("assemblyai", "AssemblyAI · Best", "assemblyai", "best",
           note="Free tier available. Key: assemblyai"),
    Engine("google_cloud", "Google Cloud Speech", "google_cloud", "latest_long",
           note="FREE: 60 min/month. Key: google_cloud"),
    Engine("azure", "Azure Speech", "azure", "",
           note="FREE: 5 hours/month. Key: azure_speech"),
    Engine("nvidia", "NVIDIA · Parakeet TDT 0.6B v2", "riva", "parakeet-tdt-0.6b-v2",
           note="Uses your NVIDIA key. English, with punctuation; about half a second per request."),
    Engine("voicestudio", "VoiceStudio · OmniVoice (local, 646 languages)", "voicestudio", "",
           note="FREE: fully local, multilingual. No key needed. Install VoiceStudio separately."),
)
# NVIDIA hosts speech models behind gRPC (Riva), each addressed by a function id rather than a model name.
# Another hosted NVIDIA speech model can be used by putting its function id in the engine's model field.
NVIDIA_SPEECH_HOST = "grpc.nvcf.nvidia.com:443"
NVIDIA_STT_FUNCTIONS = {"parakeet-tdt-0.6b-v2": "d3fe9151-442b-4204-a70d-5fcc597fd610"}
TTS_ENGINES: tuple[Engine, ...] = (
    Engine("system", "Windows voice (on this computer)", "local", note="Private and instant."),
    Engine("piper", "Piper TTS (local neural voice)", "piper", "en_US-lessac-medium", "",
           note="FREE: local ONNX, fast, natural. No key needed."),
    Engine("openai", "OpenAI · GPT-4o mini TTS", "openai", "gpt-4o-mini-tts", "onyx"),
    Engine("groq", "Groq · PlayAI TTS (free tier)", "openai", "playai-tts", "Fritz-PlayAI",
           note="FREE: same limits as STT."),
    Engine("deepgram", "Deepgram · Aura 2", "deepgram", "aura-2-orion-en",
           note="$200 free credit. Key: deepgram"),
    Engine("elevenlabs", "ElevenLabs · Flash v2.5", "elevenlabs", "eleven_flash_v2_5", "JBFqnCBsd6RMkjVDRZzb",
           note="Key: elevenlabs"),
    Engine("nvidia", "NVIDIA Magpie TTS (gRPC only, not HTTP)", "unavailable"),
    Engine("voicestudio", "VoiceStudio · OmniVoice TTS (local, voice cloning)", "voicestudio", "",
           note="FREE: fully local. No key needed. Install VoiceStudio separately."),
    Engine("edge_tts", "Microsoft Edge TTS (unofficial last resort)", "edge_tts", "", "en-US-GuyNeural",
           note="Unofficial web endpoint; used only as last resort when no API/local voice is available."),
)

STT_FALLBACK_ORDER = ["gemini", "groq", "nvidia", "voicestudio", "deepgram", "openai", "assemblyai", "google_cloud", "azure", "elevenlabs", "local"]
# C5.3: official API keys / local neural voices first; unofficial edge_tts strictly last resort.
TTS_FALLBACK_ORDER = ["openai", "elevenlabs", "deepgram", "groq", "piper", "voicestudio", "system", "edge_tts"]


@dataclass(frozen=True)
class STTResult:
    text: str
    language: str = ""
    engine: str = ""
    model: str = ""


class SpeechToText(Protocol):
    id: str

    def transcribe(self, pcm: Any, settings: dict[str, Any], *, language: str = "", model: str = "") -> STTResult: ...


class TextToSpeech(Protocol):
    id: str

    def synthesize(self, text: str, settings: dict[str, Any], *, model: str = "", voice: str = "",
                   reply_language: str = "") -> bytes: ...


def concise_spoken_text(text: str, max_chars: int = 240) -> str:
    """Keep spoken replies short so detailed output lives on the HUD/card (C5.3)."""
    clean = " ".join((text or "").split())
    if len(clean) <= max_chars:
        return clean
    cutoff = clean.rfind(". ", 0, max_chars)
    if cutoff >= 40:
        return clean[: cutoff + 1]
    space = clean.rfind(" ", 0, max_chars - 1)
    return (clean[:space] if space > 40 else clean[: max_chars - 1]).rstrip(" ,;:-") + "…"


def _engine(engines: tuple[Engine, ...], engine_id: str, settings: dict[str, Any]) -> tuple[Engine, str] | None:
    """The engine and its base URL. Custom OpenAI-compatible endpoints are accepted by their provider id."""
    for engine in engines:
        if engine.id == engine_id:
            base = next((s.base_url or "" for s in all_specs(settings) if s.id == engine_id), "")
            return engine, base
    for spec in all_specs(settings):
        if spec.id == engine_id and spec.kind == "openai" and spec.base_url:
            return Engine(spec.id, spec.label, "openai"), spec.base_url
    return None


def catalogue(settings: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """What the Settings screen offers, and which engines have a key saved."""
    cloud_ok = settings.get("privacy_mode") != "local"

    def rows(engines: tuple[Engine, ...]) -> list[dict[str, Any]]:
        out = [{"id": e.id, "label": e.label, "note": e.note, "model": e.model, "voice": e.voice,
                "ready": e.kind in ("auto", "local", "voicestudio") or (e.kind != "unavailable" and cloud_ok and secrets.has_key(e.id)),
                "selectable": e.kind != "unavailable"} for e in engines]
        known = {e.id for e in engines}
        for spec in all_specs(settings):
            if spec.id not in known and spec.id in (settings.get("custom_providers") or {}):
                out.append({"id": spec.id, "label": f"{spec.label} (custom endpoint)", "note": "OpenAI-compatible audio API",
                            "model": "", "voice": "", "selectable": True,
                            "ready": (spec.local or cloud_ok) and (not spec.needs_key or secrets.has_key(spec.id))})
        return out

    return {"stt": rows(STT_ENGINES), "tts": rows(TTS_ENGINES)}


def to_wav(pcm: Any, rate: int = SAMPLE_RATE) -> bytes:
    """int16 mono samples (bytes, numpy array, or int sequence) → a WAV file in memory."""
    if isinstance(pcm, bytes | bytearray):
        data: bytes | bytearray = pcm
    elif hasattr(pcm, "astype"):
        data = pcm.astype("<i2").tobytes()
    else:
        import struct

        data = struct.pack(f"<{len(pcm)}h", *(int(x) for x in pcm))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(data)
    return buf.getvalue()


def _check(response: Any, what: str) -> Any:
    if response.status_code >= 400:
        raise RuntimeError(f"{what} failed ({response.status_code}): {secrets.redact(response.text[:200])}")
    return response


_riva_lock = threading.Lock()
_riva_services: dict[tuple[str, str], Any] = {}  # (function id, key) -> a connected service, kept warm


def _transcribe_riva(pcm: Any, key: str, model: str, language: str = "") -> str:
    """One utterance through NVIDIA's hosted speech service (gRPC)."""
    if not key:
        raise RuntimeError("no key saved for nvidia")
    function_id = NVIDIA_STT_FUNCTIONS.get(model, model)
    if not re.fullmatch(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", function_id):
        raise RuntimeError(f"unknown NVIDIA speech model: {model}")
    try:
        import riva.client
        from riva.client.proto import riva_asr_pb2
    except ImportError as exc:
        raise RuntimeError("the NVIDIA speech client is not installed (uv sync)") from exc
    with _riva_lock:
        service = _riva_services.get((function_id, key))
        if service is None:
            auth = riva.client.Auth(uri=NVIDIA_SPEECH_HOST, use_ssl=True, metadata_args=[
                ["function-id", function_id], ["authorization", f"Bearer {key}"]])
            service = _riva_services[(function_id, key)] = riva.client.ASRService(auth)
    # Riva has no "detect" setting, so an unset language stays at the measured English default
    # rather than being omitted: T2.2 must not change English behaviour. A chosen language is
    # sent as a region-qualified tag, which is what makes a Hindi request carry `hi-IN` instead
    # of the `en-US` that used to go out for every utterance.
    config = riva.client.RecognitionConfig(
        encoding=riva.client.AudioEncoding.LINEAR_PCM, sample_rate_hertz=SAMPLE_RATE, audio_channel_count=1,
        max_alternatives=1, enable_automatic_punctuation=True,
        language_code=lang.bcp47(language) if language else "en-US")
    audio = pcm if isinstance(pcm, bytes | bytearray) else pcm.astype("<i2").tobytes()
    try:
        response = service.stub.Recognize(riva_asr_pb2.RecognizeRequest(config=config, audio=bytes(audio)),
                                          metadata=service.auth.get_auth_metadata(), timeout=TIMEOUT_S)
    except Exception as exc:
        with _riva_lock:
            _riva_services.pop((function_id, key), None)  # reconnect next time
        details = getattr(exc, "details", None)  # gRPC errors carry the server's own message here
        detail = (details() if callable(details) else "") or str(exc)
        raise RuntimeError(f"NVIDIA transcription failed: {secrets.redact(str(detail))[:200]}") from exc
    return " ".join(r.alternatives[0].transcript.strip() for r in response.results if r.alternatives).strip()


_REAL_HTTPX_CLIENT = httpx.Client
_stt_http_lock = threading.Lock()
_stt_http_client: Any = None


def _shared_stt_client(client: Any = None) -> tuple[Any, bool]:
    """Return `(client, should_close)` reusing a persistent keep-alive TLS pool unless mocked."""
    if client is not None:
        return client, False
    if httpx.Client is not _REAL_HTTPX_CLIENT:
        return httpx.Client(timeout=TIMEOUT_S), True
    global _stt_http_client
    with _stt_http_lock:
        if _stt_http_client is None or getattr(_stt_http_client, "is_closed", False):
            _stt_http_client = _REAL_HTTPX_CLIENT(timeout=TIMEOUT_S)
        return _stt_http_client, False


def _transcribe_voicestudio(pcm: Any, model: str = "", client: Any = None) -> str:
    """Local VoiceStudio transcription — OpenAI-compatible endpoint, no auth on loopback."""
    wav = to_wav(pcm)
    url = VOICESTUDIO_URL.rstrip("/") + "/v1/audio/transcriptions"
    http, should_close = _shared_stt_client(client)
    try:
        data: dict[str, Any] = {"response_format": "json"}
        if model:
            data["model"] = model
        r = _check(http.post(url, files={"file": ("request.wav", wav, "audio/wav")}, data=data),
                   "VoiceStudio transcription")
        return str(r.json().get("text", "")).strip()
    finally:
        if should_close:
            http.close()


def _synthesize_voicestudio(text: str, model: str = "", voice: str = "", client: Any = None) -> bytes:
    """Local VoiceStudio speech synthesis — OpenAI-compatible endpoint, no auth on loopback."""
    url = VOICESTUDIO_URL.rstrip("/") + "/v1/audio/speech"
    body: dict[str, Any] = {"input": text, "response_format": "wav"}
    if model:
        body["model"] = model
    if voice:
        body["voice"] = voice
    http, should_close = _shared_stt_client(client)
    try:
        r = _check(http.post(url, json=body), "VoiceStudio speech")
        return bytes(r.content)
    finally:
        if should_close:
            http.close()


def _trim_silence_pcm(pcm: Any) -> Any:
    """Trim leading/trailing silence and gently normalize quiet laptop mic speech without boosting static."""
    try:
        import numpy as np

        from .voiceprint import trim

        trimmed = trim(pcm) if len(pcm) >= SAMPLE_RATE // 4 else pcm
        if len(trimmed) < SAMPLE_RATE // 4:
            trimmed = pcm
        arr = np.asarray(trimmed, dtype=np.float32)
        if arr.size == 0:
            return trimmed
        arr = arr - float(arr.mean())
        p995 = float(np.percentile(np.abs(arr), 99.5))
        if p995 < 1.0:
            return np.zeros_like(arr, dtype=np.int16)
        scale = max(700.0, p995)
        return np.clip(arr / scale * 18000.0, -32000.0, 32000.0).astype(np.int16)
    except Exception:
        return pcm


def resolve_stt_engine(engine_id: str, settings: dict[str, Any]) -> str:
    """Resolve `"auto"` to the highest-priority ready STT engine, or `"local"`."""
    clean = str(engine_id or "auto").strip()
    if clean == "local" or settings.get("privacy_mode") == "local":
        return "local"
    if clean != "auto":
        return clean
    for eid in STT_FALLBACK_ORDER:
        if eid == "local":
            return "local"
        found = _engine(STT_ENGINES, eid, settings)
        if found is None or found[0].kind == "unavailable":
            continue
        if found[0].kind == "voicestudio":
            continue
        if secrets.has_key(eid):
            return eid
    return "local"


def _transcribe_one(pcm: Any, engine_id: str, settings: dict[str, Any], model: str = "",
                    client: Any = None, language: str = "") -> str:
    """Send one utterance to a single engine. Raises on any failure.

    `language` is an ISO 639-1 code, or "" to let the engine detect. Every engine below has a way
    to express "detect"; none of them needed to be told "en", which is what the inherited code did
    and why Hindi transcription requests went out labelled English (T2.2).
    """
    found = _engine(STT_ENGINES, engine_id, settings)
    if found is None or found[0].kind in ("auto", "local", "unavailable"):
        raise RuntimeError(f"{engine_id} is not a cloud speech-to-text engine")
    engine, base = found
    model = model or engine.model
    if engine.kind == "voicestudio":
        return _transcribe_voicestudio(pcm, model, client)
    if settings.get("privacy_mode") == "local":
        raise RuntimeError("privacy mode is local-only")
    key = secrets.get_key(engine.id)
    if engine.kind == "riva":
        return _transcribe_riva(pcm, key or "", model, language)
    wav = to_wav(_trim_silence_pcm(pcm))
    http, should_close = _shared_stt_client(client)
    try:
        if engine.kind == "gemini":
            if not key:
                raise RuntimeError("no key saved for gemini")
            gemini_model = model or catalog.first_fallback("gemini") or "gemini-flash-lite-latest"
            if language in ("hi", "mr", "bho"):
                lang_hint = (
                    f"Expected language hint: {language}. Write Hindi/Indic words in Devanagari script, "
                    "and keep spoken English words or app names (like Chrome, volume, WhatsApp) in Latin script verbatim."
                )
            elif language == "en":
                lang_hint = (
                    "Language is English. Transcribe spoken English words verbatim in Latin script only."
                )
            elif language:
                lang_hint = (
                    f"Expected language hint: {language}. "
                    "If speech mixes Hindi and English (Hinglish), preserve Devanagari/English words faithfully."
                )
            else:
                lang_hint = (
                    "Use English (Latin script) unless clear Hindi/Marathi words are unmistakably spoken "
                    "(then write Hindi in Devanagari). The wake word is 'Dracula'."
                )
            payload = {
                "contents": [
                    {
                        "role": "user",
                        "parts": [
                            {
                                "text": (
                                    "Transcribe only clear spoken words verbatim. "
                                    "Ignore background noise, chimes, breathing, and trailing silence. "
                                    "If no clear speech is present, return an empty string. "
                                    f"{lang_hint}"
                                )
                            },
                            {"inlineData": {"mimeType": "audio/wav", "data": base64.b64encode(wav).decode("ascii")}},
                        ],
                    }
                ],
                "generationConfig": {"temperature": 0.0},
            }
            url = f"{base.rstrip('/')}/models/{gemini_model}:generateContent"
            r = _check(http.post(url, headers={"x-goog-api-key": key}, json=payload), "transcription")
            data = r.json()
            candidates = data.get("candidates") or []
            parts = ((candidates[0].get("content") or {}).get("parts") or []) if candidates else []
            return "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict)).strip()
        if engine.kind == "openai":
            if not key and engine.id not in ("groq",):
                raise RuntimeError(f"no key saved for {engine.id}")
            headers = {"Authorization": f"Bearer {key}"} if key else {}
            # `language` omitted means detect. Whisper endpoints accept ISO 639-1 only, so a
            # region-qualified tag would be rejected.
            form: dict[str, Any] = {"model": model or "whisper-1", "response_format": "json"}
            if language:
                form["language"] = language
                if language in ("hi", "mr", "bho"):
                    form["prompt"] = "Transcribed desktop commands may mix Hindi and English (Hinglish)."
            r = _check(http.post(base.rstrip("/") + "/audio/transcriptions", headers=headers,
                                 files={"file": ("request.wav", wav, "audio/wav")}, data=form),
                       "transcription")
            return str(r.json().get("text", "")).strip()
        if engine.kind == "deepgram":
            if not key:
                raise RuntimeError("no key saved for deepgram")
            # Deepgram spells detection as `detect_language=true` with no `language`. Passing
            # both is rejected; passing only the flag is how a Hindi request is not labelled English.
            params: dict[str, str] = {"model": model, "smart_format": "true"}
            params.update({"language": language} if language else {"detect_language": "true"})
            r = _check(http.post("https://api.deepgram.com/v1/listen",
                                 headers={"Authorization": f"Token {key}", "Content-Type": "audio/wav"},
                                 params=params, content=wav),
                       "transcription")
            return str(r.json()["results"]["channels"][0]["alternatives"][0].get("transcript", "")).strip()
        if engine.kind == "elevenlabs":
            if not key:
                raise RuntimeError("no key saved for elevenlabs")
            form = {"model_id": model}
            if language:
                form["language_code"] = language
            r = _check(http.post("https://api.elevenlabs.io/v1/speech-to-text", headers={"xi-api-key": key},
                                 files={"file": ("request.wav", wav, "audio/wav")}, data=form), "transcription")
            return str(r.json().get("text", "")).strip()
        if engine.kind == "assemblyai":
            if not key:
                raise RuntimeError("no key saved for assemblyai")
            upload_r = _check(http.post("https://api.assemblyai.com/v2/upload",
                                        headers={"Authorization": key, "Content-Type": "application/octet-stream"},
                                        content=wav), "upload")
            upload_url = upload_r.json()["upload_url"]
            # AssemblyAI detects when neither `language_code` nor `language_detection` is given.
            body: dict[str, Any] = {"audio_url": upload_url}
            body.update({"language_code": language} if language else {"language_detection": True})
            r = _check(http.post("https://api.assemblyai.com/v2/transcript",
                                 headers={"Authorization": key}, json=body), "transcription")
            tid = r.json()["id"]
            import time
            for _ in range(60):
                time.sleep(1)
                poll = http.get(f"https://api.assemblyai.com/v2/transcript/{tid}",
                                headers={"Authorization": key})
                data = poll.json()
                if data.get("status") == "completed":
                    return str(data.get("text", "")).strip()
                if data.get("status") == "error":
                    raise RuntimeError(f"AssemblyAI error: {data.get('error', 'unknown')}")
            raise RuntimeError("AssemblyAI transcription timed out")
        if engine.kind == "google_cloud":
            raise RuntimeError("Google Cloud Speech requires the google-cloud-speech SDK (install separately)")
        if engine.kind == "azure":
            raise RuntimeError("Azure Speech requires the azure-cognitiveservices-speech SDK (install separately)")
        raise RuntimeError(f"unsupported STT engine kind: {engine.kind}")
    finally:
        if should_close:
            http.close()


def _reply_language(settings: dict[str, Any], detected: str = "") -> str:
    """The language to answer in (T2.4).

    `detected` is the language the utterance turned out to be in, when the caller knows it.
    It is passed as the "heard" side of `lang.reply_language`, so a Hindi question is answered
    by a Hindi voice even when Settings says English. Without it the voice follows the setting
    only, which is what shipped before T2.4: correct for a user who always speaks their
    configured language, wrong for one who does not.
    """
    voice = settings.get("voice") or {}
    return lang.reply_language(str(voice.get("language") or "auto"), detected)


def transcribe(pcm: Any, engine_id: str, settings: dict[str, Any], model: str = "",
               client: Any = None, language: str = "", *, vad: Any = None) -> str:
    """Transcribe with automatic fallback through the chain.

    When `vad` (a `VoiceActivityDetector`) is provided, silent/noise clips return `""` immediately
    without touching cloud or local STT (C5.4).
    """
    if vad is not None and not vad.is_speech(pcm):
        return ""
    if not language:
        preference = str((settings.get("voice") or {}).get("language") or "auto")
        language = lang.engine_code(preference, model)
    if settings.get("privacy_mode") == "local":
        found = _engine(STT_ENGINES, engine_id, settings)
        if found and found[0].kind not in ("local", "voicestudio"):
            raise RuntimeError("privacy mode is local-only")
    errors = []
    engines_to_try = [engine_id] + [e for e in STT_FALLBACK_ORDER if e != engine_id]
    for eid in engines_to_try:
        is_primary = eid == engine_id
        if eid == "local":
            continue
        found = _engine(STT_ENGINES, eid, settings)
        if found is None or found[0].kind in ("unavailable",):
            if is_primary:
                raise RuntimeError(f"{eid} is not a cloud speech-to-text engine")
            continue
        if found[0].kind not in ("local", "voicestudio") and settings.get("privacy_mode") == "local":
            continue
        if not is_primary:
            key = secrets.get_key(eid)
            if found[0].kind not in ("local", "edge_tts", "piper", "voicestudio") and not key and eid not in ("groq",):
                continue
        try:
            result = _transcribe_one(pcm, eid, settings, model if is_primary else "", client, language)
            if result:
                if not is_primary:
                    log.info("STT fallback: %s → %s succeeded", engine_id, eid)
                return result
        except Exception as exc:
            if is_primary:
                raise
            errors.append(f"{eid}: {exc}")
            log.debug("STT %s failed, trying next: %s", eid, exc)
    raise RuntimeError(f"all STT engines failed: {'; '.join(errors)}")


def _synthesize_edge_tts(text: str, voice: str = "en-US-GuyNeural") -> bytes:
    """Free Microsoft Edge TTS — no key needed, 400+ voices."""
    import asyncio
    import tempfile

    async def _gen() -> bytes:
        import edge_tts
        comm = edge_tts.Communicate(text, voice or "en-US-GuyNeural")
        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as f:
            tmp = f.name
        await comm.save(tmp)
        import subprocess
        wav_tmp = tmp.replace(".mp3", ".wav")
        try:

            # _synthesize_edge_tts runs its whole body through asyncio.run in a worker
            # thread when an loop is already running, so the loop is never blocked.
            # check=False: the converted file is read straight after, so a failed
            # conversion surfaces as a missing or empty file that the caller reports.
            subprocess.run(["ffmpeg", "-y", "-i", tmp, "-ar", "24000", "-ac", "1", wav_tmp],  # noqa: ASYNC221
                           capture_output=True, timeout=10, check=False)
            data = Path(wav_tmp).read_bytes()
        except (FileNotFoundError, subprocess.TimeoutExpired):
            data = Path(tmp).read_bytes()
        finally:
            Path(tmp).unlink(missing_ok=True)
            Path(wav_tmp).unlink(missing_ok=True)
        return data

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if loop and loop.is_running():
        import concurrent.futures
        with concurrent.futures.ThreadPoolExecutor() as pool:
            return pool.submit(lambda: asyncio.run(_gen())).result(timeout=30)
    return asyncio.run(_gen())


def _synthesize_piper(text: str, model: str = "en_US-lessac-medium") -> bytes:
    """Local neural TTS using Piper (ONNX). No key needed."""
    try:
        import importlib

        piper_mod = importlib.import_module("piper")
        voice = piper_mod.PiperVoice.load(model)
        buf = io.BytesIO()
        with wave.open(buf, "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(voice.config.sample_rate)
            for audio_bytes in voice.synthesize_stream_raw(text):
                out.writeframes(audio_bytes)
        return buf.getvalue()
    except ImportError:
        raise RuntimeError("piper-tts not installed")
    except Exception as exc:
        raise RuntimeError(f"piper failed: {exc}")


def _synthesize_one(text: str, engine_id: str, settings: dict[str, Any], model: str = "", voice: str = "",
                    client: Any = None, reply_language: str = "") -> bytes:
    """Synthesize with a single engine. Raises on failure."""
    found = _engine(TTS_ENGINES, engine_id, settings)
    if found is None or found[0].kind in ("unavailable",):
        raise RuntimeError(f"{engine_id} is not available")
    engine, base = found

    if settings.get("privacy_mode") == "local" and engine.kind not in ("piper", "voicestudio", "local"):
        raise RuntimeError("privacy mode is local-only")
    if engine.kind == "edge_tts":
        # The voice follows the reply language (T2.2): an English voice reading a Hindi sentence
        # is worse than dropping to the system voice, which speaks it if the language is installed.
        return _synthesize_edge_tts(
            text, voice or lang.edge_voice(_reply_language(settings, reply_language), engine.voice))
    if engine.kind == "piper":
        return _synthesize_piper(text, model or engine.model)
    if engine.kind == "voicestudio":
        return _synthesize_voicestudio(text, model, voice, client)
    if engine.kind == "local":
        raise RuntimeError("use the system fallback for local voice")
    key = secrets.get_key(engine.id)
    model, voice = model or engine.model, voice or engine.voice
    http, should_close = _shared_stt_client(client)
    try:
        if engine.kind == "openai":
            headers = {"Authorization": f"Bearer {key}"} if key else {}
            r = _check(http.post(base.rstrip("/") + "/audio/speech", headers=headers,
                                 json={"model": model, "voice": voice or "alloy", "input": text,
                                       "response_format": "wav"}), "speech")
            return bytes(r.content)
        if engine.kind == "deepgram":
            if not key:
                raise RuntimeError("no key saved for deepgram")
            r = _check(http.post("https://api.deepgram.com/v1/speak", headers={"Authorization": f"Token {key}"},
                                 params={"model": voice or model, "encoding": "linear16", "container": "wav",
                                         "sample_rate": "24000"}, json={"text": text}), "speech")
            return bytes(r.content)
        if engine.kind == "elevenlabs":
            if not key:
                raise RuntimeError("no key saved for elevenlabs")
            r = _check(http.post(f"https://api.elevenlabs.io/v1/text-to-speech/{voice}",
                                 headers={"xi-api-key": key}, params={"output_format": "pcm_16000"},
                                 json={"text": text, "model_id": model}), "speech")
            return to_wav(bytes(r.content), 16000)
        raise RuntimeError(f"unsupported TTS engine kind: {engine.kind}")
    finally:
        if should_close:
            http.close()


def synthesize(text: str, engine_id: str, settings: dict[str, Any], model: str = "", voice: str = "",
               client: Any = None, reply_language: str = "") -> bytes:
    """Synthesize with automatic fallback through the chain.

    `reply_language` is the language the reply is actually in (T2.4), when the caller knows it.
    It selects the voice, so it is threaded through rather than re-derived from settings: the
    settings hold the user's preference, which by definition is not the same as the language
    they just spoke.
    """
    errors = []
    engines_to_try = [engine_id] + [e for e in TTS_FALLBACK_ORDER if e != engine_id]
    for eid in engines_to_try:
        if eid == "system":
            continue
        found = _engine(TTS_ENGINES, eid, settings)
        if found is None or found[0].kind in ("unavailable",):
            continue
        if found[0].kind not in ("local", "piper", "voicestudio") and settings.get("privacy_mode") == "local":
            continue
        try:
            result = _synthesize_one(text, eid, settings, model if eid == engine_id else "",
                                     voice if eid == engine_id else "", client, reply_language)
            if result:
                if eid != engine_id:
                    log.info("TTS fallback: %s → %s succeeded", engine_id, eid)
                return result
        except Exception as exc:
            errors.append(f"{eid}: {exc}")
            log.debug("TTS %s failed, trying next: %s", eid, exc)
    raise RuntimeError(f"all TTS engines failed: {'; '.join(errors)}")


_play_lock = threading.Lock()

# Called from the playback thread with (active, level): active is True for each window while the
# clip plays and False once it has finished; level is 0..1. Set by the gateway so the HUD can show
# the reply as sound (T4.1) from the audio that is really playing rather than an invented waveform.
_play_observer: Callable[[bool, float], None] | None = None
_stop_playback = threading.Event()


def set_play_observer(observer: Callable[[bool, float], None] | None) -> None:
    """Install (or clear, with None) the callback told when speech starts, moves and ends. Thread-safe."""
    global _play_observer
    _play_observer = observer


class GeminiSpeechToText:
    """Native Gemini audio STT adapter (`SpeechToText`, C5.2)."""

    id = "gemini"

    def __init__(self, client: Any = None) -> None:
        self._client = client

    def transcribe(self, pcm: Any, settings: dict[str, Any], *, language: str = "", model: str = "") -> STTResult:
        chosen_model = model or catalog.first_fallback("gemini") or "gemini-flash-latest"
        text = transcribe(pcm, "gemini", settings, model=chosen_model, client=self._client, language=language)
        return STTResult(text=text, language=language, engine="gemini", model=chosen_model)


class OpenAIWhisperSTT:
    """OpenAI / Groq Whisper-compatible `SpeechToText` adapter (C5.2)."""

    def __init__(self, engine_id: str = "groq", client: Any = None) -> None:
        self.id = engine_id
        self._client = client

    def transcribe(self, pcm: Any, settings: dict[str, Any], *, language: str = "", model: str = "") -> STTResult:
        text = transcribe(pcm, self.id, settings, model=model, client=self._client, language=language)
        return STTResult(text=text, language=language, engine=self.id, model=model)


class DeepgramSTT:
    """Deepgram `SpeechToText` adapter (C5.2)."""

    id = "deepgram"

    def __init__(self, client: Any = None) -> None:
        self._client = client

    def transcribe(self, pcm: Any, settings: dict[str, Any], *, language: str = "", model: str = "") -> STTResult:
        text = transcribe(pcm, "deepgram", settings, model=model, client=self._client, language=language)
        return STTResult(text=text, language=language, engine="deepgram", model=model)


class LocalWhisperSTT:
    """Local `faster-whisper` fallback adapter behind `SpeechToText` (C5.2)."""

    id = "local"

    def __init__(self, stt_loader: Callable[[str], Any] | None = None) -> None:
        self._loader = stt_loader
        self._models: dict[str, Any] = {}

    def transcribe(self, pcm: Any, settings: dict[str, Any], *, language: str = "", model: str = "") -> STTResult:
        from . import wake

        chosen = model or str((settings.get("voice") or {}).get("stt_model") or lang.default_model(language or "en"))
        stt = self._models.get(chosen)
        if stt is None:
            stt = (self._loader or wake.load_stt)(chosen)
            self._models[chosen] = stt
        text, heard = wake.transcribe_detailed(stt, pcm, language or None)
        return STTResult(text=text, language=heard or language, engine="local", model=chosen)


def is_playing() -> bool:
    """True while speech output is actively playing (used for barge-in monitoring)."""
    return _play_lock.locked()


def stop() -> None:
    """Stop active speech playback immediately (kill switch C2.9)."""
    from . import host

    _stop_playback.set()
    host.stop_wav()
    obs = _play_observer
    if obs is not None:
        try:
            obs(False, 0.0)
        except Exception:
            pass


def play(wav: bytes) -> None:
    """Play a WAV through the default output and wait for it to finish.

    The observer runs on this thread and is never allowed to break playback: a HUD that has gone
    away must not stop the assistant from speaking.
    """
    from . import host

    observer = _play_observer
    with _play_lock:
        _stop_playback.clear()
        levels = _levels_for(wav)
        if observer is not None:
            try:
                observer(True, levels[0] if levels else 0.0)
            except Exception:
                log.debug("play observer failed on start", exc_info=True)
        if observer is not None and levels:
            _report_during_playback(wav, levels, observer)
        elif not _stop_playback.is_set():
            host.play_wav(wav)
        if observer is not None:
            try:
                observer(False, 0.0)
            except Exception:
                log.debug("play observer failed on end", exc_info=True)


def _levels_for(wav: bytes) -> list[float]:
    """The envelope of this clip, or [] if it cannot be read (playback still goes ahead)."""
    from .core import levels as levels_mod

    try:
        return levels_mod.envelope(wav)
    except Exception:
        log.debug("could not read the clip's levels; playing without them", exc_info=True)
        return []


def _report_during_playback(wav: bytes, levels: list[float], observer: Callable[[bool, float], None]) -> None:
    """Play the clip while reporting one level per window, then wait for it to finish.

    Playback itself stays `host.play_wav` on a worker thread: the point of this function is only to
    time the reports against it, so the orb moves with the words. If the timing slips, the worst
    outcome is an orb that lags its own voice - never audio that does not play.
    """
    import threading as _threading

    from . import host

    finished = _threading.Event()

    def _play() -> None:
        try:
            host.play_wav(wav)
        finally:
            finished.set()

    worker = _threading.Thread(target=_play, name="dracula-play", daemon=True)
    worker.start()
    step = 1.0 / LEVEL_RATE_HZ
    for level in levels:
        if finished.is_set() or _stop_playback.is_set():
            break
        try:
            observer(True, level)
        except Exception:
            log.debug("play observer failed mid-clip", exc_info=True)
        if _stop_playback.wait(timeout=step):
            break
    if not _stop_playback.is_set():
        finished.wait()


def say(text: str, settings: dict[str, Any], fallback: Any, reply_language: str = "") -> None:
    """Speak a concise summary with the chosen engine; detailed output lives on the card."""
    spoken = concise_spoken_text(text)
    voice_cfg = settings.get("voice") or {}
    engine_id = str(voice_cfg.get("tts_engine") or "system")
    if engine_id == "system" or not spoken:
        fallback()
        return

    def run() -> None:
        try:
            play(synthesize(spoken, engine_id, settings, str(voice_cfg.get("tts_cloud_model") or ""),
                            str(voice_cfg.get("tts_cloud_voice") or ""), reply_language=reply_language))
        except Exception as exc:
            log.warning("cloud voice failed, using the Windows voice: %s", secrets.redact(str(exc))[:200])
            fallback()

    threading.Thread(target=run, name="dracula-cloud-voice", daemon=True).start()
