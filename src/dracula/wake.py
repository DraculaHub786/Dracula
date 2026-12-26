"""Wake word: say "Dracula" and the HUD comes forward (FR-V5), optionally with a command ("Dracula, open Chrome").

Two local stages listen to the default microphone. Nothing is recorded to disk or sent anywhere.

1. Fast path — openWakeWord (ONNX) scores every 80 ms frame (legacy wake model compat).
2. Speech path — an energy detector cuts the audio into utterances and a small local Whisper model
   transcribes each one. If the text contains the assistant name anywhere, Dracula wakes and the rest
   of what was said becomes the request.

Transcripts of speech that does not contain the wake word are discarded immediately and never logged.
"""

from __future__ import annotations

import importlib
import logging
import os
import queue
import re
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import speech
from .config import DATA_DIR, ROOT, env_var
from .core import languages as lang
from .core import names as _names
from .core import text as textlib
from .core.vad import VoiceActivityDetector
from .voice_training import apply_corrections
from .voiceprint import Voiceprint, trim

log = logging.getLogger(__name__)

MODELS_DIR = DATA_DIR / "wake"
STT_DIR = DATA_DIR / "stt"
STT_MODEL = "base.en"  # tiny.en missed accented wake words frequently in real use
SAMPLE_RATE = 16000
FRAME = 1280  # 80 ms, the frame size the wake model expects
COOLDOWN_S = 2.0  # after a wake, ignore further triggers for this long (the same word reaching another path)
FINAL_WINDOW_S = 12.0  # how long after an early wake the end of that utterance may still arrive
VERIFY_SCORE = 0.10  # a faint match on the wake model: check the last moments of audio right away
BACKED_SCORE = 0.12  # the wake model half-heard the wake phrase: the words then only need to look roughly right
# Set DRACULA_WAKE_DEBUG=1 to log what short phrases were heard as (for diagnosing a missed wake). Off by default:
# normally no words are ever logged.
DEBUG_HEARD = env_var("WAKE_DEBUG") == "1"
EARLY_FRAMES = 7  # ~0.56 s into an utterance, transcribe what there is so the name is caught before it ends
RING_FRAMES = 24  # ~1.9 s of recent audio kept in memory for those checks
WAKE_VERIFY_WINDOW_S = 2.0  # C5.1: wake verification only ever transcribes a bounded 1-2s audio window
LISTEN_WINDOW_S = 10.0  # default: how long Dracula keeps listening after its name (Settings: 5-30 s)
LISTEN_PAUSE_S = 1.0  # default: act sooner once the user has been quiet this long (0 = always use the full window)
LOOKBACK_S = 6.0  # "open the calculator… Dracula": a sentence finished this recently before the name is the request
LISTEN_OVERRUN_S = 6.0  # if the user is mid-sentence when the window ends, let them finish (up to this long)
PARTIAL_EVERY_FRAMES = 18  # refresh the live transcript occasionally without starving final utterances
SILENCE_PEAK = 3  # of 32767: only true digital silence (a muted or blocked device) counts
SILENCE_AFTER_S = 8.0
STATS_EVERY_S = 20.0
_REQUIRED = ("melspectrogram.onnx", "embedding_model.onnx")

# (confidence, text, stage):
#   "early"   — the name was just heard: acknowledge at once and start listening for the request.
#   "partial" — words recognised so far while the user is still speaking (for the live display).
#   "final"   — the request is complete; `text` is the command ("" only when listening mode is off).
#   "ended"   — listening closed without a request (the user said the name and then nothing).
WakeHandler = Callable[[float, str, str], None]


def _model_files(
    *,
    enable_dracula_model: bool = False,
    gate_report_path: Path | None = None,
    include_jarvis_alias: bool = False,
) -> tuple[Path, Path, Path] | None:
    if not all((MODELS_DIR / n).is_file() for n in _REQUIRED):
        return None
    if enable_dracula_model:
        from .core.wake_model import load_gate_report, resolve_custom_wake_model

        gate = load_gate_report(gate_report_path or (DATA_DIR / "wake_gate.yaml"))
        for model_root in (MODELS_DIR, ROOT / "packs" / "wake"):
            custom = resolve_custom_wake_model(model_root, enabled=True, gate_report=gate)
            if custom is not None:
                return custom, MODELS_DIR / _REQUIRED[0], MODELS_DIR / _REQUIRED[1]
    if include_jarvis_alias:
        word = sorted(MODELS_DIR.glob("hey_jarvis*.onnx"))
        if word:
            return word[-1], MODELS_DIR / _REQUIRED[0], MODELS_DIR / _REQUIRED[1]
    return None


def ensure_models(*, include_jarvis_alias: bool = False) -> tuple[Path, Path, Path]:
    """Return gated custom Dracula wake model, or legacy alias model only when opted in (R3.1)."""
    files = _model_files(enable_dracula_model=True, include_jarvis_alias=include_jarvis_alias)
    if files:
        return files
    if not include_jarvis_alias:
        raise RuntimeError(
            "no gated dracula*.onnx model is installed; using two-stage VAD + 'Dracula' wake verification "
            "(pass include_jarvis_alias=True only for explicit legacy alias opt-in)"
        )
    utils = importlib.import_module("openwakeword.utils")

    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    utils.download_models(["hey_jarvis"], target_directory=str(MODELS_DIR))
    files = _model_files(enable_dracula_model=True, include_jarvis_alias=True)
    if not files:
        raise RuntimeError("the wake-word model could not be downloaded")
    return files


def load_model(*, include_jarvis_alias: bool = False) -> Any | None:
    files = _model_files(enable_dracula_model=True, include_jarvis_alias=include_jarvis_alias)
    if files is None:
        return None
    try:
        model_cls = importlib.import_module("openwakeword.model").Model
    except ImportError:
        return None

    word, melspec, embedding = files
    return model_cls(wakeword_models=[str(word)], inference_framework="onnx",
                     melspec_model_path=str(melspec), embedding_model_path=str(embedding))


def load_stt(name: str = STT_MODEL) -> Any:
    """English speech model (about 145 MB, downloaded once into data/stt)."""
    from faster_whisper import WhisperModel

    STT_DIR.mkdir(parents=True, exist_ok=True)
    threads = min(2, max(1, (os.cpu_count() or 4) // 4))
    return WhisperModel(name, device="cpu", compute_type="int8", cpu_threads=threads, download_root=str(STT_DIR))


# The spelling and sound tables now live in dracula/names.py, because the name has to be
# recognised in two scripts and the wake word is not the only caller. These aliases are kept
# because they are part of this module's published surface and the existing tests import them.
NAME_SPELLINGS = _names._LATIN_SPELLINGS["jarvis"]  # legacy-wake-compat
_NOT_NAMES = _names._NOT_NAMES
_GREETINGS = _names._GREETINGS
_DEFAULT_NAMES = _names.WakeNames.from_setting("Dracula")


def _is_name(word: str, names: _names.WakeNames | None = None) -> bool:
    """Whether one token is the assistant's name, in any accepted script or spelling."""
    return (names or _DEFAULT_NAMES).matches(word)


def normalise_phrase(text: str) -> str:
    """Lower-case words only, single-spaced: the form aliases are stored and compared in.

    Unicode-aware. The old ``_WORD_RE`` was ``[A-Za-z]+``, so ``normalise_phrase("ड्रैकुला")``
    returned the empty string - a Devanagari alias could never be stored or matched.
    """
    return " ".join(token.lower for token in textlib.words(textlib.normalise(text)))


def find_wake(text: str, aliases: tuple[str, ...] = (),
              names: _names.WakeNames | None = None) -> tuple[bool, str]:
    """Does the transcript contain the wake word, and what is being asked?

    The name may come anywhere: "Dracula, open Chrome", "open Chrome, Dracula" and "can you, Dracula, open
    Chrome" all give the request "open Chrome" (the name and a greeting before it are taken out).
    `aliases` are extra spellings learned from the user's own voice (normalised phrases of 1-3 words).

    Tokens come from ``dracula.text.words``, which keeps a Devanagari vowel sign attached to its
    letter. Under the old ``[A-Za-z]+`` regex the transcript "ड्रैकुला Chrome खोलो" produced no
    token for the name at all, so a Hindi speaker could not wake the assistant however clearly
    they said it.
    """
    wake_names = names or _DEFAULT_NAMES
    folded = textlib.normalise(text)
    tokens = textlib.words(folded)
    lowered = [token.lower for token in tokens]
    hit: tuple[int, int] | None = None  # (index of first word of the name, number of words it spans)
    for i, word in enumerate(lowered):
        for alias in aliases:
            parts = alias.split()
            if parts and lowered[i:i + len(parts)] == parts:
                hit = (i, len(parts))
                break
        if hit is None and wake_names.matches(tokens[i].text):
            hit = (i, 1)
        if hit is None and i + 1 < len(lowered) and wake_names.split_span(tokens[i].text, tokens[i + 1].text):
            hit = (i, 2)
        if hit:
            break
    if hit is None:
        return False, ""
    first, span = hit
    cut_from = first - 1 if first >= 1 and wake_names.is_greeting(tokens[first - 1].text) else first
    before = folded[:tokens[cut_from].start]
    after = folded[tokens[first + span - 1].end:]
    after = after.removeprefix("'s")
    before, after = before.strip(" .,!?;:-"), after.strip(" .,!?;:-")
    command = f"{before} {after}" if before and after else before or after
    return True, re.sub(r"\s+", " ", command).strip(" .,!?;:-")


def loose_wake(text: str) -> tuple[bool, str]:
    """A forgiving match, used only when the wake model itself half-recognised the wake phrase in the same audio.

    Idle speech scores about 0.00-0.02 on that model and an accented match 0.14-0.45, so the score is
    most of the evidence; the words only have to be compatible: a short phrase, or a j/ch/g/y/z word near the start.
    """
    tokens = textlib.words(textlib.normalise(text))
    lowered = [token.lower for token in tokens]
    if not lowered:
        return False, ""
    for i, word in enumerate(lowered[:3]):
        if len(word) >= 4 and word not in _NOT_NAMES and (word[0] in "jgyz" or word.startswith(("ch", "dj"))):
            return True, re.sub(r"\s+", " ", text[tokens[i].end:]).strip(" .,!?;:-")
    return (True, "") if len(lowered) <= 3 else (False, "")


def match_wake(text: str, aliases: tuple[str, ...], hint: float,
               names: _names.WakeNames | None = None) -> tuple[bool, str]:
    """The name by its words; failing that, by the wake model's score plus roughly compatible words."""
    woke, command = find_wake(text, aliases, names)
    if not woke and hint >= BACKED_SCORE:
        return loose_wake(text)
    return woke, command


def verify_wake_window(
    pcm: Any,
    transcribe_fn: Callable[[Any], str],
    aliases: tuple[str, ...] = (),
    names: _names.WakeNames | None = None,
    hint: float = 0.0,
    *,
    corrections: dict[str, str] | None = None,
    window_s: float = WAKE_VERIFY_WINDOW_S,
) -> tuple[bool, str, str]:
    """Transcribe only the trailing 1-2s wake window (`window_s`) to confirm wake + command (C5.1)."""
    max_samples = max(1, int(SAMPLE_RATE * max(0.5, window_s)))
    slice_pcm = pcm[-max_samples:] if hasattr(pcm, "__len__") and len(pcm) > max_samples else pcm
    heard_text = apply_corrections(transcribe_fn(slice_pcm), corrections or {})
    woke, cmd = match_wake(heard_text, aliases, hint, names)
    return woke, cmd, heard_text


_COMMAND_PROMPT = (
    "Dracula, Chrome, Kimi, YouTube, PDF, terminal, calculator, WhatsApp, email, volume, screenshot."
)


_PHANTOM_FILLERS = frozenset({
    "thank you",
    "thank you very much",
    "thanks for watching",
    "thank you for watching",
    "i'm going to be off now",
    "i am going to be off now",
    "bye",
    "bye bye",
    "goodbye",
    "you",
    "subtitles by the amara org community",
})


def _is_phantom_filler(text: str) -> bool:
    norm = re.sub(r"[^a-z0-9' ]+", " ", (text or "").lower())
    return " ".join(norm.split()) in _PHANTOM_FILLERS


def _prepare_audio(pcm: Any) -> Any:
    """Remove DC offset and cap gain on quiet room noise so clicks/hum never become loud static."""
    import numpy as np

    audio = pcm.astype(np.float32)
    if audio.size == 0:
        return audio
    audio = audio - float(audio.mean())
    # Cap amplification on faint room hum (p99.5 < 700) while lifting quiet laptop speech clearly.
    scale = max(700.0, float(np.percentile(np.abs(audio), 99.5)))
    return np.clip(audio / scale * 0.65, -0.95, 0.95).astype(np.float32)


def transcribe(stt: Any, pcm: Any, language: str | None = "en") -> str:
    """int16 mono 16 kHz → text. The level is normalised first because laptop array mics are very quiet.

    `language` is what the model in hand can accept (see dracula/languages.py): ``"en"`` for an
    English-only model, the user's code or ``None`` (detect) for a multilingual one. The
    inherited version hard-coded ``"en"`` here, which is why Hindi speech came back as English
    whatever the settings said.
    """
    return transcribe_detailed(stt, pcm, language)[0]


_WHISPER_NOISE_RE = re.compile(
    r"^\s*[\"']?(?:"
    r"i(?:'m| am)\s+going\s+to\s+(?:do\s+a\s+little\s+bit|be\s+off\s+now)"
    r"|thank\s+you(?:\s+so\s+much)?\s+for\s+watching"
    r"|thanks\s+for\s+watching"
    r"|please\s+(?:like\s+and\s+)?subscribe"
    r"|like\s+and\s+subscribe"
    r"|subtitles\s+by[^\n.]*"
    r"|transcribed\s+by[^\n.]*"
    r")[\s.\"'!?,;:]*",
    re.IGNORECASE,
)


def _strip_whisper_noise(text: str) -> str:
    """Remove well-known Whisper silence-hallucination boilerplate from quiet rooms."""
    cleaned = text.strip()
    while cleaned:
        updated = _WHISPER_NOISE_RE.sub("", cleaned, count=1).strip()
        if updated == cleaned:
            break
        cleaned = updated
    return cleaned


def transcribe_detailed(
    stt: Any,
    pcm: Any,
    language: str | None = "en",
    *,
    fast: bool = False,
    initial_prompt: str = "",
) -> tuple[str, str]:
    """As `transcribe`, also returning the language the model reported hearing ("" if unknown).

    The detected code feeds T2.4: the reply comes back in the language that was spoken, which is
    not necessarily the one configured. It is the model's own answer, so `languages.reply_language`
    treats it as a hint rather than trusting it blindly.
    """
    audio = _prepare_audio(pcm)
    if len(audio) == 0:
        return "", ""
    # Wake checks (`fast=True`) use greedy decoding and omit initial_prompt so Whisper never swallows
    # a leading wake word; command capture uses beam_size=2 and optional desktop vocabulary hints.
    beam = 1 if fast else 2
    kw: dict[str, Any] = {
        "language": language,
        "beam_size": beam,
        "best_of": 1,
        "vad_filter": len(audio) >= (SAMPLE_RATE // 2),
        "condition_on_previous_text": False,
        "without_timestamps": True,
    }
    if initial_prompt:
        kw["initial_prompt"] = initial_prompt
    try:
        segments, info = stt.transcribe(audio, **kw)
    except TypeError:
        # Compatibility with minimal fake stt doubles in tests that only accept legacy kwargs.
        segments, info = stt.transcribe(
            audio,
            language=language,
            beam_size=beam,
            vad_filter=False,
            condition_on_previous_text=False,
            without_timestamps=True,
        )
    text = _strip_whisper_noise(" ".join(s.text.strip() for s in segments).strip())
    return text, str(getattr(info, "language", "") or "")


class SpeechSegmenter:
    """Cuts a stream of 80 ms frames into utterances using energy against an adapting noise floor."""

    START_FRAMES = 2      # consecutive loud frames that begin an utterance
    END_FRAMES = 8        # 640 ms of quiet ends it
    MAX_FRAMES = 75       # 6 s cap
    MIN_SPEECH_FRAMES = 3
    PRE_ROLL = 4          # frames kept from before the start so the first consonant is not clipped

    def __init__(self) -> None:
        self.noise = 45.0
        self._pre: deque[Any] = deque(maxlen=self.PRE_ROLL)
        self._frames: list[Any] = []
        self._loud = 0
        self._quiet = 0
        self._speech = 0
        self.active = False

    def threshold(self) -> float:
        # High enough to ignore quiet-room hiss/fan noise that otherwise triggers Whisper CPU spikes
        # and silence hallucinations, while staying well below normal spoken voice (~300-4000 RMS).
        return max(self.noise * 2.8, 160.0)

    def frames_so_far(self) -> int:
        return len(self._frames) if self.active else 0

    def partial(self) -> Any | None:
        """The utterance in progress, for an early look before the speaker has finished."""
        import numpy as np

        return np.concatenate(self._frames) if self.active and self._frames else None

    def feed(self, samples: Any, rms: float) -> Any | None:
        """Returns a finished utterance (int16 array) or None."""
        import numpy as np

        loud = rms > self.threshold()
        if not self.active:
            if loud:
                self._loud += 1
            else:
                self._loud = 0
                self.noise += (rms - self.noise) * 0.05  # track the room only while nobody is speaking
            self._pre.append(samples.copy())
            if self._loud >= self.START_FRAMES:
                self.active = True
                self._frames = list(self._pre)
                self._speech, self._quiet = self._loud, 0
                self._pre.clear()
                self._loud = 0
            return None
        self._frames.append(samples.copy())
        if loud:
            self._speech += 1
            self._quiet = 0
        else:
            self._quiet += 1
        if self._quiet >= self.END_FRAMES or len(self._frames) >= self.MAX_FRAMES:
            frames, speech = self._frames, self._speech
            self.active, self._frames, self._speech, self._quiet = False, [], 0, 0
            if speech >= self.MIN_SPEECH_FRAMES:
                return np.concatenate(frames)
        return None


class WakeListener:
    """Owns the microphone thread and the transcriber thread. `apply` starts, stops or retunes them."""

    def __init__(self, on_wake: WakeHandler, on_status: Callable[[], None] | None = None) -> None:
        self._on_wake = on_wake
        self._on_status = on_status
        self._thread: threading.Thread | None = None
        self._stt_thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._utterances: queue.Queue[Any] = queue.Queue(maxsize=5)
        self._last_fire = 0.0
        self._fire_lock = threading.Lock()
        self.threshold = 0.5
        self.state = "off"  # off | starting | listening | error
        self.error = ""
        self.device = ""
        self.speech = "off"  # off | loading | ready | unavailable — the speech path that hears plain wake words
        self.last_score = 0.0
        self.peak_score = 0.0  # best fast-path match in the last few seconds (shown in Settings for tuning)
        self.level = 0.0  # microphone input level, 0..1
        self.silent = False  # the microphone has delivered digital silence for a while: muted or blocked
        self.wakes = 0
        self.utterances = 0  # how many utterances the speech path has examined this session
        self.aliases: tuple[str, ...] = ()  # extra spellings of the name learned from the user's voice
        self.model_name = STT_MODEL  # the speech model that suits this user's voice (chosen by voice training)
        self.corrections: dict[str, str] = {}  # words this voice is misheard as → the intended word
        self.language = "auto"  # what to tell the recogniser: a code, or "auto" to let it detect (T2.1/T2.4)
        self.wake_names = _DEFAULT_NAMES  # the spellings that wake it, built from the assistant's name
        self.heard_language = ""  # the code the model reported for the last utterance ("" if it did not say)
        self._training: Callable[[Any, str], None] | None = None  # set while a training run is reading
        self._calibration: dict[str, Any] | None = None
        self._early_at = 0.0  # when the current utterance's early wake fired (0 = none pending)
        self.capture_enabled = True  # after the name, keep listening for the whole request (like a phone assistant)
        self.listen_window = LISTEN_WINDOW_S
        self.listen_pause = LISTEN_PAUSE_S
        self._capture_until = 0.0  # when the listening window closes; 0 = not listening for a request
        self._capture_parts: list[str] = []  # everything said since the name, one entry per utterance
        self._capture_closing = False  # a "close" marker is already queued behind the pending utterances
        self.on_level: Callable[[float], None] | None = None  # microphone level while listening for a request
        self._heard_in_window = False  # part of a request has been gathered in the current listening window
        self.near_misses: deque[str] = deque(maxlen=6)  # phrases the wake model half-recognised (memory only)
        self.request_stt: Callable[[Any], str] | None = None  # a cloud engine for the request (never for the name)
        self._recent: tuple[float, str] = (0.0, "")  # the last thing said before the name (memory only, a few seconds)
        self.voiceprint = Voiceprint()  # the owner's own way of saying the name, matched by sound (see voiceprint.py)
        # Push-to-talk (T7.1). It records through *this* microphone rather than opening its own: a
        # second InputStream on the same device fails on Windows, and the wake word may be off while
        # the user still wants to hold a key and speak.
        self.wake_word_on = True  # whether saying the name should wake Dracula; PTT keeps the mic open with it off
        self._ptt_active = False
        self._ptt_frames: list[Any] = []
        self._chime_until = 0.0
        self.vad = VoiceActivityDetector(energy_threshold=180.0)

    def trigger_barge_in(self) -> None:
        """Immediately stop active TTS playback on wake/user interruption (C5.4 <= 200ms)."""
        speech.stop()

    def live(self) -> dict[str, float] | None:
        """Mic level and recent best match while listening; None otherwise."""
        if self.state != "listening":
            return None
        return {"level": round(self.level, 3), "score": round(self.peak_score, 3)}

    def status(self) -> dict[str, Any]:
        return {"state": self.state, "error": self.error, "device": self.device, "wakes": self.wakes,
                "silent": self.silent and self.state == "listening", "speech": self.speech,
                "utterances": self.utterances, "near_misses": list(self.near_misses),
                "voiceprint": len(self.voiceprint.templates)}

    def apply(self, enabled: bool, sensitivity: float, aliases: tuple[str, ...] | list[str] = (),
              model: str = STT_MODEL, corrections: dict[str, str] | None = None,
              language: str = "auto", wake_name: str = "") -> None:
        self.aliases = tuple(a for a in (normalise_phrase(x) for x in aliases) if a)
        self.corrections = dict(corrections or {})
        self.language = language or "auto"
        self.wake_names = _names.WakeNames.from_setting(wake_name)
        # A model that cannot speak the chosen language is replaced, not used: switching to Hindi
        # while base.en is loaded leaves a recogniser that cannot hear the user, which looks
        # exactly like the wake word being broken.
        model = lang.resolve_model(self.language, model)
        if model != self.model_name:
            self.model_name = model
            if self._thread is not None and self._thread.is_alive():
                self.stop()  # restart below with the new speech model
        # Sensitivity 0..1 from Settings maps to the fast path's score threshold: higher sensitivity, lower bar.
        self.threshold = min(0.9, max(0.15, 1.0 - float(sensitivity)))
        running = self._thread is not None and self._thread.is_alive()
        if enabled and not running:
            self._stop = threading.Event()
            self._utterances = queue.Queue(maxsize=5)
            self._set("starting")
            self._thread = threading.Thread(target=self._run, args=(self._stop,), name="dracula-wake", daemon=True)
            self._stt_thread = threading.Thread(target=self._run_stt, args=(self._stop, self._utterances),
                                                name="dracula-wake-stt", daemon=True)
            self._thread.start()
            self._stt_thread.start()
        elif not enabled and running:
            self.stop()

    def stop(self) -> None:
        self._capture_until = 0.0
        self._capture_parts = []
        self._capture_closing = False
        self._stop.set()
        threads = [self._thread, self._stt_thread]
        self._thread = self._stt_thread = None
        for thread in threads:
            if thread and thread.is_alive() and thread is not threading.current_thread():
                thread.join(timeout=4)
        self.speech = "off"
        self._set("off")

    def set_training(self, handler: Callable[[Any, str], None] | None) -> bool:
        """Route utterances to a voice-training run instead of wake detection (None restores normal listening)."""
        if handler is not None and (self.state != "listening" or self.speech != "ready"):
            return False
        self._training = handler
        return True

    def calibrate(self, on_done: Callable[[list[str]], None], count: int = 5, timeout: float = 30.0) -> bool:
        """Collect what the recognizer hears for the next few phrases, at the user's explicit request.

        While calibrating, phrases do not wake Dracula; their transcripts are handed to `on_done` so the user can
        see how their wake name is being spelled and accept those spellings as aliases.
        """
        if self.state != "listening" or self.speech != "ready" or self._calibration is not None:
            return False
        self._calibration = {"heard": [], "clips": [], "left": count, "until": time.monotonic() + timeout,
                             "done": on_done}
        return True

    def _learn_voice(self, clips: list[Any]) -> None:
        """Turn the recordings from "Teach Dracula your voice" into sound templates (kept as vectors, not audio)."""
        try:
            learned = Voiceprint.enrol(clips, keep=self.voiceprint.templates)
            if len(learned.templates) >= 2:
                learned.save()
                self.voiceprint = learned
                log.info("voiceprint: %d templates, threshold %.3f", len(learned.templates), learned.threshold)
        except Exception:
            log.exception("voiceprint enrolment failed")

    def forget_voice(self) -> None:
        Voiceprint.clear()
        self.voiceprint = Voiceprint()
        self._notify()

    def request_language(self) -> str | None:
        """What to pass as ``language=`` for the model currently loaded."""
        return lang.request_language(self.model_name, self.language)

    def _transcribe(self, stt: Any, pcm: Any, *, fast: bool = False, initial_prompt: str = "") -> str:
        """Transcribe with the right language for the loaded model, remembering what it heard."""
        text, heard = transcribe_detailed(
            stt,
            pcm,
            self.request_language(),
            fast=fast,
            initial_prompt=initial_prompt,
        )
        if heard:
            self.heard_language = heard
        return text

    def _by_sound(self, stt: Any, pcm: Any) -> tuple[bool, str]:
        """The owner's name by sound. Returns (matched, the rest of what was said)."""
        found = self.voiceprint.match(pcm) if self.voiceprint else None
        if DEBUG_HEARD and self.voiceprint:
            log.info("debug voiceprint: distance %.3f (limit %.3f) -> %s", self.voiceprint.distance(pcm),
                     self.voiceprint.threshold, found is not None)
        if found is None:
            return False, ""
        _distance, start_s, end_s = found
        parts = []
        for piece in (pcm[:int(start_s * SAMPLE_RATE)], pcm[int(end_s * SAMPLE_RATE):]):
            piece = trim(piece)
            if len(piece) >= 0.45 * SAMPLE_RATE:  # more than a stray syllable: words said around the name
                parts.append(apply_corrections(self._transcribe(stt, piece), self.corrections).strip(" .,!?;:-"))
        return True, " ".join(p for p in parts if p)

    def _calibration_step(self, text: str | None, pcm: Any = None) -> bool:
        """Feed one transcript (or None for a timer tick). Returns True while calibration is consuming phrases."""
        cal = self._calibration
        if cal is None:
            return False
        if text:
            cal["heard"].append(text)
            if pcm is not None:
                cal["clips"].append(pcm)
            cal["left"] -= 1
        if cal["left"] <= 0 or time.monotonic() >= cal["until"]:
            self._calibration = None
            self._learn_voice(cal["clips"])
            try:
                cal["done"](cal["heard"])
            except Exception:
                log.exception("calibration callback failed")
        return True

    def drain(self, timeout: float = 30.0) -> None:
        """Wait until queued utterances have been transcribed (tests and orderly shutdown)."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and (self._utterances.unfinished_tasks or self.speech == "loading"):
            time.sleep(0.05)

    def _notify(self) -> None:
        if self._on_status:
            try:
                self._on_status()
            except Exception:
                log.debug("wake status callback failed", exc_info=True)

    def _set(self, state: str, error: str = "") -> None:
        changed = (state, error) != (self.state, self.error)
        self.state, self.error = state, error
        if changed:
            self._notify()

    def _deliver(self, score: float, text: str, stage: str) -> None:
        try:
            self._on_wake(score, text, stage)
        except Exception:
            log.exception("wake handler failed")

    @property
    def capturing(self) -> bool:
        return self._capture_until > 0

    @property
    def ptt_active(self) -> bool:
        """Whether a push-to-talk key is currently held and its audio being recorded."""
        return self._ptt_active

    def begin_ptt(self) -> bool:
        """Start recording a push-to-talk utterance. False when the microphone is not running.

        Returns False rather than silently doing nothing because the caller (the key poller) is on
        another thread: a user holding a key with the microphone off would otherwise get no
        acknowledgement at all, and no way to tell that from a broken key binding.
        """
        if self.state != "listening":
            return False
        with self._fire_lock:
            if self._ptt_active:
                return True
            self._ptt_active = True
            self._ptt_frames = []
        return True

    def end_ptt(self) -> None:
        """Send what was recorded while the key was held as a request, with no wake word needed."""
        import numpy as np

        with self._fire_lock:
            if not self._ptt_active:
                return
            self._ptt_active = False
            frames, self._ptt_frames = self._ptt_frames, []
        if not frames:
            self._deliver(0.0, "", "ended")
            return
        self._queue("ptt", np.concatenate(frames), 0.0)

    def cancel_ptt(self) -> None:
        """Throw away a push-to-talk recording without transcribing it (a tap, not an utterance)."""
        with self._fire_lock:
            self._ptt_active = False
            self._ptt_frames = []
        self._deliver(0.0, "", "ended")

    def cancel_capture(self) -> None:
        """Abort any active PTT recording or wake capture window immediately (kill switch)."""
        speech.stop()
        with self._fire_lock:
            was_active = self._ptt_active or self._capture_until > 0.0 or bool(self._capture_parts)
            self._ptt_active = False
            self._ptt_frames = []
            self._capture_until = 0.0
            self._capture_parts = []
            self._capture_closing = False
        if was_active:
            self._deliver(0.0, "", "ended")

    def _fire_early(self, score: float, source: str) -> bool:
        """The name was just heard. Stop speech (barge-in), wake at once and open capture."""
        self.trigger_barge_in()
        with self._fire_lock:
            now = time.monotonic()
            if now - self._last_fire <= COOLDOWN_S or self._capture_until > 0:
                return False  # another path already woke Dracula for this word, or it is already listening
            self._last_fire = self._early_at = now
            self.wakes += 1
            if self.capture_enabled:
                self._open_capture(now)
        log.info("wake word heard via %s (confidence %.2f)", source, score)
        self._deliver(score, "", "early")
        return True

    def _open_capture(self, now: float) -> None:
        """Start a listening window (caller holds the lock)."""
        self._capture_until = now + self.listen_window
        self._capture_parts = []
        self._capture_closing = False
        self._heard_in_window = False
        # Do not let the 200 ms speaker chime open a fresh noise utterance right after wake.
        self._chime_until = now + 0.25

    def _fire_final(self, score: float, command: str, heard_name: bool, text: str = "") -> None:
        """An utterance ended. `command` is what followed the name in it; `text` is everything that was said.

        In listening mode nothing is acted on here: each utterance is added to the request being gathered, and
        the request is delivered when the listening window closes (see `_finish_capture`).
        """
        deliver: list[tuple[str, str]] = []
        with self._fire_lock:
            now = time.monotonic()
            pending = self._early_at > 0 and now - self._early_at <= FINAL_WINDOW_S
            self._early_at = 0.0
            listening = self._capture_until > 0
            if not listening:
                # Already acknowledged for this utterance (pending): never a second wake, however slow the transcription was.
                fresh = heard_name and not pending and now - self._last_fire > COOLDOWN_S
                if not pending and not fresh:
                    # Ordinary speech. Remember it for a few seconds only, in case the name follows it.
                    clean_recent = text.strip()
                    self._recent = (
                        (now, clean_recent)
                        if len(clean_recent.split()) >= 2 and not _is_phantom_filler(clean_recent)
                        else (0.0, "")
                    )
                    return
                if fresh:
                    self.trigger_barge_in()
                    self._last_fire = now
                    self.wakes += 1
                    deliver.append(("early", ""))
                    if self.capture_enabled:
                        self._open_capture(now)
                        listening = True
                if not listening:
                    deliver.append(("final", command))  # listening mode off: complete the wake right here
            if listening:
                said_at, said = self._recent
                self._recent = (0.0, "")
                if heard_name and not command and not self._capture_parts and said and now - said_at <= LOOKBACK_S:
                    piece = said  # the request came first and the name after a pause: act on that sentence
                elif heard_name:
                    piece = command  # "Dracula, open Chrome": keep what followed the name
                elif pending and len(text.split()) <= 2:
                    piece = ""  # the wake model heard the name but the words came out as something else: not a request
                else:
                    piece = text
                piece = " ".join(piece.split()).strip(" ,;:-")
                if piece and (heard_name or not _is_phantom_filler(piece)):
                    self._capture_parts.append(piece)
                    self._heard_in_window = True  # part of a request has been gathered: the pause rule now applies
                    deliver.append(("partial", " ".join(self._capture_parts)))
        for stage, payload in deliver:
            if stage == "early":
                log.info("wake word heard via speech at end of utterance (confidence %.2f)", score)
            self._deliver(score, payload, stage)

    def _finish_capture(self) -> None:
        """The listening window is over: act on everything that was said, or close quietly if nothing was."""
        with self._fire_lock:
            if self._capture_until == 0:
                return
            request = " ".join(self._capture_parts).strip(" .,!?;:-")
            self._capture_until = 0.0
            self._capture_parts = []
            self._capture_closing = False
        self._deliver(1.0 if request else 0.0, request, "final" if request else "ended")

    _close_capture = _finish_capture  # kept for callers that close a window that gathered nothing

    # -- speech path ---------------------------------------------------------------------------------

    def _run_stt(self, stop: threading.Event, utterances: queue.Queue[Any]) -> None:
        self.speech = "loading"
        try:
            stt = load_stt(self.model_name)
        except Exception as exc:
            log.warning("speech path unavailable: %s", exc)
            self.speech = "unavailable"
            self._notify()
            while not stop.is_set():  # keep the queue from blocking the microphone thread
                try:
                    utterances.get(timeout=0.5)
                    utterances.task_done()
                except queue.Empty:
                    pass
            return
        self.voiceprint = Voiceprint.load()
        self.speech = "ready"
        self._notify()
        while not stop.is_set():
            try:
                kind, pcm, hint = utterances.get(timeout=0.3)
            except queue.Empty:
                self._calibration_step(None)  # lets a calibration time out when nobody speaks
                continue
            try:
                training = self._training
                if kind == "early":
                    # C5.1 two-stage verification: verify ONLY a bounded 1-2s ring window.
                    if (training is None and self._calibration is None and not self.capturing
                            and time.monotonic() - self._last_fire > COOLDOWN_S):
                        hit, _cmd, text = verify_wake_window(
                            pcm,
                            lambda chunk: self._transcribe(stt, chunk, fast=True),
                            self.aliases,
                            self.wake_names,
                            hint,
                            corrections=self.corrections,
                        )
                        if DEBUG_HEARD:
                            log.info("debug early look: score %.2f heard %r -> %s", hint, text[:80], hit)
                        if hit:
                            self._fire_early(max(hint, 0.9), "speech")
                    continue
                if kind == "close":
                    # Queued by the microphone thread when the window ended; arriving here means every utterance
                    # spoken before it has already been transcribed and gathered.
                    self._finish_capture()
                    continue
                if kind == "ptt":
                    # Push-to-talk (T7.1): the user held a key, so the name is not required and the
                    # whole recording is the request. Delivered as its own stage so it cannot be
                    # mistaken for a wake-word "final" by the dictation-app path in the gateway.
                    text = ""
                    if self.request_stt is not None:
                        try:
                            text = self.request_stt(pcm)
                        except Exception as exc:
                            log.warning("cloud speech-to-text failed, using local model: %s", str(exc)[:160])
                    if not text:
                        text = self._transcribe(stt, pcm, initial_prompt=_COMMAND_PROMPT)
                    text = apply_corrections(text, self.corrections).strip(" .,!?;:-")
                    self.utterances += 1
                    self._deliver(1.0 if text else 0.0, text, "ptt" if text else "ended")
                    continue
                if kind == "partial":
                    # Words so far, for the live display. Only while local STT is idle and not using cloud STT.
                    if self.capturing and self.request_stt is None and utterances.qsize() == 0:
                        text = apply_corrections(self._transcribe(stt, pcm, fast=True), self.corrections)
                        woke, rest = find_wake(text, self.aliases, self.wake_names)
                        so_far = " ".join([*self._capture_parts, (rest if woke else text).strip()]).strip()
                        self._deliver(0.0, so_far, "partial")
                    continue
                text = ""
                if self.capturing and self.request_stt is not None and training is None and self._calibration is None:
                    try:
                        text = self.request_stt(pcm)  # the user has addressed Dracula: use the engine they chose
                    except Exception as exc:
                        log.warning("cloud speech-to-text failed, using the local model: %s", str(exc)[:160])
                if not text:
                    text = self._transcribe(stt, pcm, initial_prompt=_COMMAND_PROMPT if self.capturing else "")
                self.utterances += 1
                if training is not None:
                    training(pcm, text)  # a training run is reading: nothing wakes, nothing is corrected
                    continue
                if self._calibration_step(text, pcm):
                    continue
                text = apply_corrections(text, self.corrections)
                if not self.wake_word_on and not self.capturing:
                    # The microphone is open only so push-to-talk has a stream to record from. Ordinary
                    # speech must not wake Dracula, or turning the wake word off would not turn it off.
                    continue
                woke, command = match_wake(text, self.aliases, 0.0 if self.capturing else hint, self.wake_names)
                if not woke and not self.capturing and time.monotonic() - self._last_fire > COOLDOWN_S:
                    woke, command = self._by_sound(stt, pcm)
                if (
                    not self.capturing
                    and woke
                    and command
                    and self.request_stt is not None
                    and len(pcm) >= SAMPLE_RATE
                ):
                    # One-breath "Dracula, <command>": upgrade local transcript with cloud STT for accuracy.
                    try:
                        refined = apply_corrections(self.request_stt(pcm), self.corrections)
                        if refined:
                            ref_woke, ref_cmd = match_wake(refined, self.aliases, hint, self.wake_names)
                            if ref_woke and ref_cmd:
                                text, command = refined, ref_cmd
                    except Exception:
                        pass
                if DEBUG_HEARD and (woke or len(text.split()) <= 6):
                    log.info("debug utterance: score %.2f heard %r -> %s", hint, text[:80], woke)
                short = 0 < len(text.split()) <= 2 and len(text.strip(" .,!?")) >= 4
                if not woke and not self.capturing and text.strip() and (hint >= VERIFY_SCORE or short):
                    # The wake model thought it might be the name, or one or two words were said on their own,
                    # but the words did not match: keep the phrase (in memory only) so Settings can offer it as
                    # "is this how you say Dracula?".
                    phrase = " ".join(text.split())[:60]
                    if phrase not in self.near_misses:
                        self.near_misses.append(phrase)
                        self._notify()
                self._fire_final(1.0 if woke else hint, command, woke, text)
                # A transcript that is neither addressed to Dracula nor a request it is waiting for is dropped
                # here: it is not stored on disk, logged or sent anywhere.
            except Exception:
                log.exception("transcription failed")
            finally:
                utterances.task_done()

    # -- microphone ------------------------------------------------------------------------------------

    def _queue_close(self) -> None:
        """Ask the transcriber to end the listening window once it has caught up. Must not be dropped."""
        try:
            self._utterances.put(("close", None, 0.0), timeout=2.0)
        except queue.Full:
            self._finish_capture()  # the transcriber is stuck: close directly rather than listen forever

    def _queue(self, kind: str, pcm: Any, hint: float) -> None:
        try:
            self._utterances.put_nowait((kind, pcm, hint))
        except queue.Full:
            pass  # the transcriber is behind (continuous speech nearby): skip, never block the microphone

    def _run(self, stop: threading.Event) -> None:
        try:
            import numpy as np
            import sounddevice as sd

            model = load_model()
            try:
                self.device = str(sd.query_devices(kind="input")["name"])[:80]
            except Exception as exc:
                raise RuntimeError("No microphone was found.") from exc
            segmenter = SpeechSegmenter()
            ring: deque[Any] = deque(maxlen=RING_FRAMES)
            peak_at = 0.0
            loud_at = time.monotonic()
            verify_at = 0.0  # last time a faint match was sent for checking
            utt_peak = 0.0  # best wake-model score during the utterance in progress
            peeked = False  # whether the utterance in progress has had its early look
            partial_at = 0  # frame count at the last live-transcript refresh
            quiet_since = 0.0  # when the user last stopped speaking inside a listening window
            stats_at, win_peak, win_score, win_utts = time.monotonic(), 0, 0.0, self.utterances
            with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16", blocksize=FRAME) as stream:
                self._set("listening")
                log.info("wake word listening on %s", self.device)
                while not stop.is_set():
                    frame, _overflowed = stream.read(FRAME)
                    samples = np.squeeze(frame)
                    ring.append(samples.copy())
                    if self._ptt_active:
                        # Under the lock so a release cannot swap the list out mid-append and lose the
                        # frame that was being recorded at that instant. Twelve appends a second cost
                        # nothing, so there is no reason to make this lock-free and subtle.
                        with self._fire_lock:
                            if self._ptt_active:
                                self._ptt_frames.append(samples.copy())
                    score = float(max(model.predict(samples).values())) if model is not None else 0.0
                    self.last_score = score
                    now = time.monotonic()
                    rms_raw = float(np.sqrt(np.mean(samples.astype(np.float32) ** 2)))
                    self.level = max(min(1.0, rms_raw / 32768.0 * 12), self.level * 0.85)  # fast attack, slow release
                    raw_peak = int(np.abs(samples).max())
                    win_peak, win_score = max(win_peak, raw_peak), max(win_score, score)
                    if now - stats_at >= STATS_EVERY_S:
                        # Numbers only — never audio or words. Lets a missed wake be diagnosed from the log.
                        log.info("wake stats: loudest %d/32767, noise floor %.0f, best match %.2f, "
                                 "utterances checked %d, wakes %d", win_peak, segmenter.noise, win_score,
                                 self.utterances - win_utts, self.wakes)
                        stats_at, win_peak, win_score, win_utts = now, 0, 0.0, self.utterances
                    if raw_peak > SILENCE_PEAK:
                        loud_at = now
                    silent = now - loud_at > SILENCE_AFTER_S
                    if silent != self.silent:
                        self.silent = silent
                        self._notify()
                    if score >= self.peak_score or now - peak_at > 3.0:
                        self.peak_score, peak_at = score, now
                    busy = self._training is not None or self._calibration is not None
                    capturing = self.capturing
                    if capturing:
                        if self.on_level:
                            # A snappier meter than the status level: the live display follows the voice.
                            self.on_level(min(1.0, rms_raw / 32768.0 * 14))
                        if segmenter.active:
                            quiet_since = 0.0
                        elif quiet_since == 0.0:
                            quiet_since = now
                        window_over = now >= self._capture_until
                        # Mid-sentence when the window ends: let the speaker finish, within reason.
                        overrun = segmenter.active and now < self._capture_until + LISTEN_OVERRUN_S
                        paused = (self.listen_pause > 0 and not segmenter.active and self._heard_in_window
                                  and now - quiet_since >= self.listen_pause)
                        if not self._capture_closing and ((window_over and not overrun) or paused):
                            if segmenter.active:  # past the overrun allowance: take what has been said so far
                                cut = segmenter.partial()
                                if cut is not None:
                                    self._queue("final", cut, 0.0)
                            self._capture_closing = True
                            self._queue_close()
                    else:
                        quiet_since = 0.0
                    if self.wake_word_on and score >= self.threshold and not busy and not capturing:
                        model.reset()  # clear the model's audio buffer so one utterance fires once
                        self._fire_early(score, "wake model")
                    elif (self.wake_word_on and score >= VERIFY_SCORE and not busy and not capturing
                          and now - verify_at > 1.2 and now - self._last_fire > COOLDOWN_S):
                        # Not confident enough to wake on its own (accents score low on this model), but worth an
                        # immediate check of the last couple of seconds rather than waiting for the speaker to stop.
                        verify_at = now
                        self._queue("early", np.concatenate(list(ring)), score)
                    # How long a pause ends an utterance: longest when reading for training, longer than usual
                    # when taking a request (people pause mid-sentence), shortest when just listening for the name.
                    if self._training is not None:
                        segmenter.END_FRAMES, segmenter.MAX_FRAMES = 16, 190
                    elif self.capturing:
                        segmenter.END_FRAMES, segmenter.MAX_FRAMES = 6, 120  # act faster after user stops talking
                    else:
                        segmenter.END_FRAMES, segmenter.MAX_FRAMES = 6, 75
                    if not segmenter.active and now < self._chime_until:
                        utterance = None
                    else:
                        utterance = segmenter.feed(samples, rms_raw)
                    if segmenter.active:
                        utt_peak = max(utt_peak, score)
                        frames = segmenter.frames_so_far()
                        if not peeked and not busy and not self.capturing and frames >= EARLY_FRAMES:
                            peeked = True
                            partial = segmenter.partial()
                            if partial is not None:
                                self._queue("early", partial, utt_peak)
                        if (self.capturing and self.request_stt is None and self._utterances.qsize() == 0
                                and frames - partial_at >= PARTIAL_EVERY_FRAMES):
                            partial_at = frames
                            partial = segmenter.partial()
                            if partial is not None:
                                self._queue("partial", partial, 0.0)
                    if utterance is not None and (
                        busy or utt_peak >= VERIFY_SCORE or self.vad.is_speech(utterance)
                    ):
                        self._queue("final", utterance, max(utt_peak, score))
                        utt_peak, peeked, partial_at = 0.0, False, 0
                    elif utterance is not None:
                        utt_peak, peeked, partial_at = 0.0, False, 0
        except Exception as exc:
            if not stop.is_set():
                log.warning("wake word stopped: %s", exc)
                text = str(exc) or type(exc).__name__
                if isinstance(exc, MemoryError):
                    text = "The computer is out of memory, so the wake word could not run. Close some apps and turn it on again."
                if "Invalid" in text or "PortAudio" in type(exc).__name__ or "device" in text.lower():
                    text = ("The microphone could not be opened. Allow the app you start Dracula from under "
                            "System Settings → Privacy & Security → Microphone." if sys.platform == "darwin" else
                            "The microphone could not be opened. Check Windows microphone privacy settings.")
                self._set("error", text[:200])
            return
        if not stop.is_set():
            self._set("off")
