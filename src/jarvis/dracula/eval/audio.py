"""Recorded speech is stored encrypted at rest (T7.2).

T7.2 asks for real recordings from two consented speakers, and "store encrypted" is part of the
requirement rather than a nicety: a WAV of someone's voice is a biometric, it cannot be rotated
the way a password can, and the corpus sits in a repository directory where a stray
``git add -A`` would publish it.

What this deliberately does **not** do:

* **It does not fall back to plaintext.** If the key cannot be read - no keyring, a locked
  credential store, a headless machine - every write fails. A recorder that silently downgrades
  to an unencrypted WAV is worse than one that refuses, because the failure is invisible and the
  file stays on disk.
* **It does not invent a second key store.** The key lives in the same OS credential store the
  rest of Dracula uses (``secrets.KEYRING_SERVICE``), reached through the same ``keyring`` call.
  A second store would be a second thing to back up, rotate and get wrong.
* **It does not hide its shape.** Fernet is AES-128-CBC with an HMAC: authenticated, so a
  corrupted corpus file fails loudly instead of decoding to noise that makes the word error rate
  look bad for the wrong reason.

The encrypted file keeps the real suffix and adds ``.enc`` (``clip.wav.enc``) so the format is
readable from a directory listing, and a plain ``.wav`` in ``eval/clips/`` is visibly a mistake.
"""

from __future__ import annotations

from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from ... import secrets

# One entry in the OS credential store holding a urlsafe-base64 32-byte key. Named the way a
# person would name it, because it is visible in the Credential Manager UI.
KEY_NAME = "corpus_key"
SUFFIX = ".enc"


class AudioError(Exception):
    """The corpus cannot be decrypted, or cannot be encrypted safely. Never swallowed."""


def _key(create: bool) -> bytes:
    """The corpus key, generating and storing one on first use when `create` is set."""
    existing = secrets.get_key(KEY_NAME)
    if existing:
        return existing.encode("ascii")
    if not create:
        raise AudioError(
            f"no corpus key in the credential store (looked for {KEY_NAME!r}), so recordings "
            f"cannot be decrypted. Run `uv run python scripts/record_corpus.py --consent ...` "
            f"to create one, or restore the key from your password manager."
        )
    generated = Fernet.generate_key()
    secrets.set_key(KEY_NAME, generated.decode("ascii"))
    # Read it back rather than trusting the write: `set_key` goes through the OS store, and a
    # store that accepted the call without persisting would hand the next process a different
    # key - which is indistinguishable from a corrupted corpus until it is too late.
    stored = secrets.get_key(KEY_NAME)
    if stored != generated.decode("ascii"):
        raise AudioError(
            "the corpus key could not be stored in the OS credential store, so recordings would "
            "be written under a key nobody can retrieve. Fix the keyring before recording."
        )
    return generated


def ensure_key() -> None:
    """Create the corpus key if it does not exist. Safe to call repeatedly."""
    _key(create=True)


def has_key() -> bool:
    """Whether a corpus key exists, so a caller can warn before asking for a microphone."""
    return secrets.get_key(KEY_NAME) is not None


def encrypted_name(source: Path) -> Path:
    """``eval/clips/x.wav`` -> ``eval/clips/x.wav.enc``."""
    return source.with_name(source.name + SUFFIX)


def is_encrypted(path: Path) -> bool:
    return path.name.endswith(SUFFIX)


def encrypt_bytes(plain: bytes) -> bytes:
    """Encrypt one buffer. Creates the key on first use, because the first use is a recording."""
    return Fernet(_key(create=True)).encrypt(plain)


def decrypt_bytes(token: bytes, *, source: str = "") -> bytes:
    """Decrypt one buffer, or raise AudioError naming the file and the reason."""
    try:
        return Fernet(_key(create=False)).decrypt(token)
    except InvalidToken as exc:
        where = f" {source}" if source else ""
        raise AudioError(
            f"cannot decrypt{where}: either the file is corrupt or it was encrypted with a "
            f"different corpus key than the one in this machine's credential store. Without the "
            f"original key it is not recoverable, and the clip must be re-recorded."
        ) from exc


def encrypt_file(source: Path, destination: Path | None = None) -> Path:
    """Encrypt `source` into `destination` (default: same path plus ``.enc``).

    The plaintext is left for the caller to remove. Deleting it here would fail on Windows while
    the recorder still holds the file open, and that failure looks like an encryption bug.
    """
    if is_encrypted(source):
        raise AudioError(f"{source} is already encrypted")
    if not source.exists():
        raise AudioError(f"cannot encrypt {source}: no such file")
    target = destination or encrypted_name(source)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(encrypt_bytes(source.read_bytes()))
    return target


def decrypt_file(source: Path, destination: Path) -> Path:
    """Decrypt `source` into the `destination` the caller chose."""
    if not source.exists():
        raise AudioError(f"cannot decrypt {source}: no such file")
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(decrypt_bytes(source.read_bytes(), source=str(source)))
    return destination
