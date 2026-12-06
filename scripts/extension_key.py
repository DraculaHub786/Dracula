"""Derive the Chrome extension ID from a public key, and generate a key if there is none.

**Why this exists.** T5.1 asks for a manifest with a fixed `key` "so the extension ID is stable".
That is not cosmetic. The native-messaging manifest's `allowed_origins` names the extension by ID
(`chrome-extension://<id>/`), and the ID is *derived from the public key*, not chosen. So:

  - a made-up `key` produces a made-up ID, and the host would refuse the real extension;
  - no `key` at all means Chrome assigns an ID from the install path, so moving the folder or
    installing on another machine changes the ID and silently breaks the host's allow-list;
  - regenerating the key invalidates every `allowed_origins` entry written against it.

So the key is generated once, committed, and this script answers "what ID does this key give me?"
without anyone having to trust a number in a comment.

**The derivation** (Chrome's, not mine): SHA-256 over the DER-encoded SubjectPublicKeyInfo, take the
first 16 bytes, hex-encode, then map each hex digit 0..f to a..p. That is the whole algorithm;
`extension_id_from_public_key` below is the reference for it.

Usage:
    python scripts/extension_key.py              # print the ID for extension/manifest.json
    python scripts/extension_key.py --generate   # mint a new key, print the JSON `key` value
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
from pathlib import Path

MANIFEST = Path(__file__).resolve().parent.parent / "extension" / "manifest.json"

# 2048 bits is what Chrome uses for its own web-store keys. Smaller is faster to generate and no
# less correct for ID purposes, but there is no reason to be different from the thing we imitate.
KEY_BITS = 2048
PUBLIC_EXPONENT = 65537


def extension_id_from_public_key(der: bytes) -> str:
    """Chrome's extension-ID derivation: first 16 bytes of SHA-256, hex, digits remapped to a-p."""
    digest = hashlib.sha256(der).digest()[:16]
    return "".join(chr(ord("a") + int(nibble, 16)) for nibble in digest.hex())


def generate_public_key_der() -> bytes:
    """Mint an RSA key and return only its public half as DER.

    The private half is discarded on purpose. It is not needed to install an unpacked extension -
    only the public key goes in the manifest - and a private key sitting in a repository is a
    liability for no benefit.
    """
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=PUBLIC_EXPONENT, key_size=KEY_BITS)
    return key.public_key().public_bytes(
        encoding=serialization.Encoding.DER,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )


def key_field_from_der(der: bytes) -> str:
    """The manifest's `key` value: the DER bytes, base64."""
    return base64.b64encode(der).decode("ascii")


def der_from_key_field(value: str) -> bytes:
    return base64.b64decode(value)


def read_manifest() -> dict:
    return json.loads(MANIFEST.read_text(encoding="utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--generate",
        action="store_true",
        help="mint a new key instead of reading the manifest (this changes the extension ID)",
    )
    args = parser.parse_args()

    if args.generate:
        der = generate_public_key_der()
        print(json.dumps({"key": key_field_from_der(der)}, indent=2))
        print(f"# extension id would be: {extension_id_from_public_key(der)}", flush=True)
        return 0

    if not MANIFEST.exists():
        print(f"no manifest at {MANIFEST}; run with --generate first")
        return 1

    key_field = read_manifest().get("key", "")
    if not key_field:
        print("manifest has no `key`: Chrome would derive the ID from the install path")
        return 1

    print(extension_id_from_public_key(der_from_key_field(key_field)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
