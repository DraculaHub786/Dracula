"""T7.2: recorded speech is a biometric, so what happens to it on disk is worth testing.

The tests here are about the properties that make the corpus safe to collect, not about Fernet:

* A recording round-trips through encryption unchanged.
* A file encrypted under a different key **fails loudly** rather than decoding to noise. Noise
  would make the word error rate look bad for a reason that has nothing to do with speech.
* Missing `--consent` is a hard failure, not a silent skip.
* Every prompt in the recording script really does match the tool it names - the check
  `eval/prompts.py` performs at load.

The key is stubbed rather than written to the real credential store, so running the suite does
not leave a corpus key behind on the machine that ran it.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from dracula.dracula.eval import audio, corpus, prompts

# A fixed key, so a test can prove that a *different* key fails rather than that a random one
# happens to work.
KEY_A = "MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY="
KEY_B = "ZmVkY2JhOTg3NjU0MzIxMGZlZGNiYTk4NzY1NDMyMTA="


@pytest.fixture
def keyring(monkeypatch):
    """A stand-in credential store, so no key is left in the machine's real one."""
    stored: dict[str, str] = {}

    def get_key(name: str) -> str | None:
        return stored.get(name)

    def set_key(name: str, value: str) -> None:
        stored[name] = value

    monkeypatch.setattr(audio.secrets, "get_key", get_key)
    monkeypatch.setattr(audio.secrets, "set_key", set_key)
    return stored


def test_a_recording_round_trips_unchanged(keyring):
    plain = b"RIFF....WAVEfmt " + bytes(range(256))
    assert audio.decrypt_bytes(audio.encrypt_bytes(plain)) == plain


def test_the_key_is_created_on_first_use_and_reused(keyring):
    """A second write must not silently rotate the key, or the first recording becomes unreadable."""
    audio.encrypt_bytes(b"one")
    first = keyring[audio.KEY_NAME]
    audio.encrypt_bytes(b"two")
    assert keyring[audio.KEY_NAME] == first


def test_ciphertext_does_not_contain_the_plaintext(keyring):
    """The point of encrypting a voice sample is that the voice is not readable on disk."""
    assert b"my secret words" not in audio.encrypt_bytes(b"my secret words")


def test_a_file_encrypted_under_another_key_fails_loudly(keyring):
    token = audio.encrypt_bytes(b"recorded speech")
    keyring[audio.KEY_NAME] = KEY_B
    with pytest.raises(audio.AudioError, match="different corpus key"):
        audio.decrypt_bytes(token)


def test_decrypting_with_no_key_names_the_problem(keyring):
    with pytest.raises(audio.AudioError, match="no corpus key"):
        audio.decrypt_bytes(b"anything")


def test_encrypting_a_file_produces_a_dot_enc_sidecar(keyring, tmp_path: Path):
    source = tmp_path / "clip.wav"
    source.write_bytes(b"audio")
    target = audio.encrypt_file(source, tmp_path / "clip.wav.enc")
    assert target.name.endswith(audio.SUFFIX)
    assert target.read_bytes() != b"audio"


def test_encrypting_an_already_encrypted_file_is_refused(keyring, tmp_path: Path):
    source = tmp_path / "clip.wav.enc"
    source.write_bytes(b"x")
    with pytest.raises(audio.AudioError, match="already encrypted"):
        audio.encrypt_file(source)


def test_an_encrypted_recording_is_decrypted_for_the_run(keyring, tmp_path: Path):
    """The path a real recorded clip takes: stored as `.enc`, decrypted into the cache."""
    plain = b"RIFF....WAVEfmt " + bytes(range(64))
    source = audio.encrypt_file(_wave(tmp_path / "clip.wav", plain), tmp_path / "clips" / "clip.wav.enc")
    clip = corpus.Clip(id="s1__quiet__vol-20", language="en", text="volume 20",
                       source="recorded", audio=source, speaker="s1", condition="quiet")
    playable, synthesized = corpus.build_audio(clip, cache=tmp_path / "cache")
    assert synthesized is False, "a recording must never be reported as synthesised"
    assert playable.read_bytes() == plain
    assert not audio.is_encrypted(playable)


def test_a_recorded_clip_with_consent_loads(tmp_path: Path):
    """The gate has to let a consented speaker through, not only stop an unconsented one."""
    manifest = tmp_path / "m.yaml"
    manifest.write_text(
        "clips:\n"
        "  - {id: a, language: hi, text: x, source: recorded, audio: x.wav,\n"
        "     speaker: s1, condition: noisy}\n", encoding="utf-8")
    consent = tmp_path / "consent.yaml"
    consent.write_text("speakers:\n  - {speaker: s1, name: Test Speaker}\n", encoding="utf-8")
    clips = corpus.load(manifest, recorded=tmp_path / "none.yaml", consent=consent)
    assert [c.id for c in clips] == ["a"]
    assert clips[0].condition == "noisy" and clips[0].speaker == "s1"


def _wave(path: Path, payload: bytes) -> Path:
    """A file with arbitrary bytes at `path`, so encryption round-trips are exact."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return path


# -- the recording script -------------------------------------------------------------------------

def test_the_shipped_script_meets_the_work_orders_bar():
    """T7.2 asks for 100 commands per language and two speakers. The file is the bar."""
    script = prompts.load()
    counts = {code: len(items) for code, items in script.by_language().items()}
    assert counts.get("en", 0) >= 100, f"English has only {counts.get('en', 0)} prompts"
    assert counts.get("hi", 0) >= 100, f"Hindi has only {counts.get('hi', 0)} prompts"
    assert script.required_speakers >= 2
    assert set(script.conditions) >= {"quiet", "noisy"}


def test_every_prompt_matches_the_tool_it_names():
    """The property the corpus depends on, asserted directly as well as at load.

    A prompt no pack matches would score as a recognition failure however clearly it was read.
    `prompts.load()` refuses such a file, so this test failing means the load would fail too.
    """
    script = prompts.load()
    assert len(script.prompts) > 0
    for prompt in script.prompts:
        found = prompts.nlu.match(prompt.text, prompt.language)
        assert found is not None, f"{prompt.id} matches no pack pattern"
        assert found.tool == prompt.tool, f"{prompt.id} reaches {found.tool}, not {prompt.tool}"


def test_a_prompt_naming_a_tool_the_packs_cannot_reach_is_refused(tmp_path: Path):
    path = tmp_path / "prompts.yaml"
    path.write_text(
        "required_speakers: 1\nconditions: [quiet]\nprompts:\n"
        "  - {id: x, language: en, text: 'read me a story', tool: volume_set}\n",
        encoding="utf-8")
    with pytest.raises(prompts.PromptError, match="do not match the tool"):
        prompts.load(path)


def test_duplicate_prompt_ids_are_refused(tmp_path: Path):
    path = tmp_path / "prompts.yaml"
    path.write_text(
        "required_speakers: 1\nconditions: [quiet]\nprompts:\n"
        "  - {id: x, language: en, text: 'volume 20', tool: volume_set}\n"
        "  - {id: x, language: en, text: 'volume 30', tool: volume_set}\n",
        encoding="utf-8")
    with pytest.raises(prompts.PromptError, match="duplicate"):
        prompts.load(path)


def test_the_script_naming_a_bad_speaker_count_is_refused(tmp_path: Path):
    path = tmp_path / "prompts.yaml"
    path.write_text(
        "required_speakers: 0\nconditions: [quiet]\nprompts:\n"
        "  - {id: x, language: en, text: 'volume 20', tool: volume_set}\n",
        encoding="utf-8")
    with pytest.raises(prompts.PromptError, match="required_speakers"):
        prompts.load(path)
