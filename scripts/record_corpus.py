"""Record the T7.2 golden corpus: real people, quiet and noisy, encrypted at rest.

    uv run python scripts/record_corpus.py --status
    uv run python scripts/record_corpus.py --consent --speaker s1 --name "A. Person"
    uv run python scripts/record_corpus.py --speaker s1 --condition quiet
    uv run python scripts/record_corpus.py --speaker s1 --condition noisy --language hi
    uv run python scripts/record_corpus.py --speaker s1 --condition quiet --redo vol-20

**This script cannot do the task.** T7.2 needs two people speaking into a microphone; no code
supplies that. What it can do is make the sitting short enough to actually happen and make the
result something the harness can trust - prompts that the packs genuinely understand, encrypted
audio, and a consent record the loader enforces.

**Why recordings go to `eval/recorded.yaml`.** The manifest is hand-written and its comments
explain why every synthetic clip exists. Appending from a script would either destroy those
comments or need a YAML round-trip that rewrites the whole file. `corpus.load()` reads both, so
`eval_stt.py` still has one entry point, and a session is additive.

**Why encryption is not optional.** A voice recording is a biometric: it identifies a person, it
cannot be rotated, and this directory is one `git add -A` from being published. Every clip is
written as ``NAME.wav.enc`` under a key in the OS credential store, and the plaintext WAV is
removed immediately. `dracula/eval/audio.py` has no plaintext path to fall back to.

**The consent entry, and what it has to say.** `--consent` writes:

    speakers:
      - speaker: s1
        name: A. Person
        consented: 2026-12-03
        scope: >-
          Recording of my voice for Dracula's speech-recognition evaluation corpus, stored
          encrypted on the operator's machine, not published.

The name is the speaker's to give or refuse; `s1` is only the id the clips refer to. Erasing a
speaker later means deleting their consent entry - `corpus.load()` then refuses their audio, and
the clips are skipped rather than silently averaged in.
"""

from __future__ import annotations

import argparse
import sys
import tempfile
import wave
from datetime import date
from pathlib import Path

# `scripts/` is not a package; make `src/` importable the way the console script does.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import yaml

from dracula.dracula.eval import audio, corpus, prompts

SAMPLE_RATE = 16000  # what `wake.py` opens the microphone at, so eval and training agree
CHANNELS = 1
SAMPLE_WIDTH = 2  # int16

# How long one clip may run. A command is one or two seconds; this is generous for a slow
# speaker and short enough that a stuck microphone fails instead of filling a disk.
MAX_SECONDS = 12.0

# Below this average amplitude, the clip is more likely a bumped microphone than speech. A
# warning, not a gate: a quiet room and a soft speaker are legitimate, and the corpus is meant
# to record what actually happened.
QUIET_RMS = 120


def _utf8_console() -> None:
    """Windows consoles are cp1252 by default and cannot print a Devanagari prompt."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError):
            pass


def _record(path: Path, seconds: float) -> float:
    """Record up to `seconds` of mono 16-bit audio into `path`. Returns mean amplitude."""
    import numpy as np
    import sounddevice as sd

    frames = int(SAMPLE_RATE * seconds)
    print(f"  listening for up to {seconds:.0f}s - press Ctrl+C to abort", file=sys.stderr)
    try:
        captured = sd.rec(frames, samplerate=SAMPLE_RATE, channels=CHANNELS, dtype="int16")
        sd.wait()
    except KeyboardInterrupt:
        raise SystemExit("\n  aborted; nothing was written") from None
    samples = captured.reshape(-1)
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as out:
        out.setnchannels(CHANNELS)
        out.setsampwidth(SAMPLE_WIDTH)
        out.setframerate(SAMPLE_RATE)
        out.writeframes(samples.tobytes())
    return float(np.abs(samples).mean()) if samples.size else 0.0


def _recorded_entries(path: Path) -> list[dict]:
    """Existing recorded clip entries, so a session appends instead of replacing."""
    if not path.exists():
        return []
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return list(raw.get("clips") or [])


def _write_recorded(path: Path, entries: list[dict]) -> None:
    """Write the recorded clips back, replacing an existing entry with the same id."""
    header = (
        "# T7.2 recordings, written by scripts/record_corpus.py.\n"
        "#\n"
        "# Every clip here is `source: recorded`: a real person speaking, not a text-to-speech\n"
        "# engine. That is what makes a word error rate from this file mean what people think it\n"
        "# means, and it is why the audio is encrypted (see dracula/eval/audio.py).\n"
        "#\n"
        "# Do not hand-edit unless you are removing a speaker: delete their entry here and their\n"
        "# consent entry in consent.yaml, and corpus.load() will refuse their audio rather than\n"
        "# quietly average it into the results.\n\n"
    )
    path.write_text(header + yaml.safe_dump({"clips": entries}, allow_unicode=True,
                                            sort_keys=False), encoding="utf-8")


def _consent(path: Path, speaker: str, name: str, scope: str) -> None:
    """Add or replace one speaker's consent entry, keeping the others."""
    entries: list[dict] = []
    if path.exists():
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        entries = [e for e in (raw.get("speakers") or []) if e.get("speaker") != speaker]
    entries.append({"speaker": speaker, "name": name, "consented": date.today().isoformat(),
                    "scope": " ".join(scope.split())})
    header = (
        "# Who agreed to be recorded for the T7.2 corpus.\n"
        "#\n"
        "# `corpus.load()` refuses recorded audio from any speaker without an entry here, so a\n"
        "# missing consent is a hard failure at measurement time rather than a quiet omission.\n"
        "# Written by `scripts/record_corpus.py --consent`.\n\n"
    )
    path.write_text(header + yaml.safe_dump({"speakers": entries}, allow_unicode=True,
                                            sort_keys=False), encoding="utf-8")


def _status(script: prompts.Script, recorded: Path, consent: Path) -> int:
    """Print what the corpus has and what it still needs, per language and condition."""
    have = _recorded_entries(recorded)
    speakers = corpus.consented(consent)
    print(f"recording script: {len(script.prompts)} prompts, "
          f"{script.required_speakers} speakers required, conditions {list(script.conditions)}")
    by_language = script.by_language()
    for code, items in by_language.items():
        print(f"\n{code}: {len(items)} prompts")
        for condition in script.conditions:
            per_speaker = {s: sum(1 for e in have
                                  if e.get("condition") == condition and e.get("speaker") == s
                                  and str(e.get("id", "")).split("__")[-1] in
                                  {p.id for p in items})
                           for s in sorted(speakers)}
            detail = ", ".join(f"{s}={n}" for s, n in per_speaker.items()) or "no speakers"
            print(f"  {condition:5s}: {detail}")
    missing = script.required_speakers - len(speakers)
    if missing > 0:
        print(f"\n{missing} more speaker(s) with consent are still needed "
              f"(have {sorted(speakers) or 'none'}).")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Record the T7.2 golden corpus.")
    parser.add_argument("--status", action="store_true", help="what is recorded and what is missing")
    parser.add_argument("--consent", action="store_true", help="record a speaker's consent")
    parser.add_argument("--speaker", default="", help="speaker id, e.g. s1")
    parser.add_argument("--name", default="", help="the speaker's name, for the consent entry")
    parser.add_argument("--scope", default=(
        "Recording of my voice for Dracula's speech-recognition evaluation corpus, stored "
        "encrypted on the operator's machine, not published."),
        help="what the speaker agreed to; shown back to them before recording")
    parser.add_argument("--condition", default="", choices=["", "quiet", "noisy"],
                        help="the room condition for this session")
    parser.add_argument("--language", default="", help="only prompts in this language code")
    parser.add_argument("--redo", default="", help="re-record one prompt id")
    parser.add_argument("--seconds", type=float, default=MAX_SECONDS,
                        help=f"max length of one clip (default {MAX_SECONDS:.0f}s)")
    parser.add_argument("--prompts", type=Path, default=prompts.PROMPTS)
    parser.add_argument("--recorded", type=Path, default=corpus.RECORDED)
    parser.add_argument("--consent-file", type=Path, default=corpus.CONSENT)
    args = parser.parse_args(argv)
    _utf8_console()

    try:
        script = prompts.load(args.prompts)
    except prompts.PromptError as exc:
        print(f"prompt error: {exc}", file=sys.stderr)
        return 2

    if args.status:
        return _status(script, args.recorded, args.consent_file)

    if not args.speaker:
        print("--speaker is required (for example --speaker s1)", file=sys.stderr)
        return 2

    if args.consent:
        if not args.name:
            print("--name is required with --consent: the consent record names a person",
                  file=sys.stderr)
            return 2
        print(f"Recording consent for {args.name} ({args.speaker}):\n  {args.scope}\n")
        answer = input("Has this been read to the speaker and agreed? [y/N] ").strip().lower()
        if answer not in {"y", "yes"}:
            print("not recorded; nothing was written", file=sys.stderr)
            return 1
        _consent(args.consent_file, args.speaker, args.name, args.scope)
        audio.ensure_key()
        print(f"consent recorded in {args.consent_file}; corpus key ready.")
        return 0

    if args.speaker not in corpus.consented(args.consent_file):
        print(f"speaker {args.speaker!r} has no consent on record. Run --consent first; recording "
              f"without it would produce audio the loader refuses anyway.", file=sys.stderr)
        return 2
    if args.condition not in script.conditions:
        print(f"--condition must be one of {list(script.conditions)}", file=sys.stderr)
        return 2

    selected = [p for p in script.prompts if not args.language or p.language == args.language]
    if args.redo:
        selected = [p for p in selected if p.id == args.redo]
        if not selected:
            print(f"no prompt {args.redo!r} in language {args.language or 'any'}", file=sys.stderr)
            return 2

    audio.ensure_key()
    print(f"{len(selected)} prompt(s) for {args.speaker} in a {args.condition} room. "
          f"Read each line exactly as shown.\n")

    entries = _recorded_entries(args.recorded)
    by_id = {str(entry.get("id")): entry for entry in entries}

    with tempfile.TemporaryDirectory() as scratch:
        plain = Path(scratch)
        for index, prompt in enumerate(selected, start=1):
            clip_id = f"{args.speaker}__{args.condition}__{prompt.id}"
            print(f"[{index}/{len(selected)}] {clip_id}")
            print(f"    {prompt.text}")
            input("    press Enter to record, Ctrl+C to stop ")
            wav = plain / f"{clip_id}.wav"
            level = _record(wav, args.seconds)
            if level < QUIET_RMS:
                print(f"    warning: mean amplitude {level:.0f} is very quiet - check the "
                      f"microphone before trusting this clip", file=sys.stderr)
            target = audio.encrypt_file(wav, corpus.CLIPS_DIR / f"{clip_id}.wav{audio.SUFFIX}")
            wav.unlink(missing_ok=True)
            by_id[clip_id] = {
                "id": clip_id,
                "language": prompt.language,
                "text": prompt.text,
                "source": "recorded",
                "audio": f"clips/{target.name}",
                "speaker": args.speaker,
                "condition": args.condition,
                "intent_tool": prompt.tool,
                "intent_args": dict(prompt.args),
            }
            _write_recorded(args.recorded, list(by_id.values()))
            print(f"    saved {target.name}\n")

    print(f"done. {len(selected)} clip(s) written to {args.recorded}")
    print("measure with: uv run python scripts/eval_stt.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
