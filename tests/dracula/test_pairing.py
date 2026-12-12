# path: tests/dracula/test_pairing.py
"""T5.4: one extension instance is paired to one Chrome profile through a nonce.

The point of the nonce is that the core must know *which browser* sent a command. The extension
cannot assert a profile name - a page could say anything - so the core mints a single-use random
nonce, opens a page carrying it in a known profile, and records which profile claimed it when the
extension returns it over the authenticated bridge.
"""

from __future__ import annotations

from pathlib import Path

from dracula.dracula.browser import pairing


def test_a_nonce_is_long_random_and_url_safe() -> None:
    a, b = pairing.new_nonce(), pairing.new_nonce()
    assert a != b
    assert len(a) >= 32
    assert all(c.isalnum() or c in "-_" for c in a)


def test_pairing_page_carries_the_nonce_and_no_secrets() -> None:
    html = pairing.pairing_html("nonce-value")
    assert "nonce-value" in html
    assert "Dracula" in html
    # The page is opened in the browser; it must not contain anything that can run from a URL.
    assert "<script src=" not in html


def test_only_the_nonce_the_core_minted_can_be_redeemed(tmp_path: Path) -> None:
    store = pairing.PairingStore(tmp_path / "pairings.json")
    pending = store.mint(profile="Profile 8", now=1000.0)

    assert store.redeem("wrong", profile="Profile 8", now=1001.0) is None
    assert store.redeem(pending.nonce, profile="Profile 8", now=1001.0) == "Profile 8"


def test_a_nonce_is_single_use(tmp_path: Path) -> None:
    store = pairing.PairingStore(tmp_path / "pairings.json")
    pending = store.mint(profile="Profile 8", now=1000.0)

    assert store.redeem(pending.nonce, profile="Profile 8", now=1001.0) == "Profile 8"
    assert store.redeem(pending.nonce, profile="Profile 8", now=1002.0) is None, "nonce was reusable"


def test_a_nonce_expires(tmp_path: Path) -> None:
    store = pairing.PairingStore(tmp_path / "pairings.json")
    pending = store.mint(profile="Default", now=1000.0, ttl_s=60.0)

    assert store.redeem(pending.nonce, profile="Default", now=1061.0) is None


def test_the_mapping_survives_a_restart(tmp_path: Path) -> None:
    path = tmp_path / "pairings.json"
    store = pairing.PairingStore(path)
    pending = store.mint(profile="Profile 8", now=1000.0)
    store.redeem(pending.nonce, profile="Profile 8", now=1001.0)

    reopened = pairing.PairingStore(path)
    assert reopened.profile_for(pending.nonce) is None, "a redeemed nonce must not be reusable"
    assert reopened.mapping()["Profile 8"]["nonce"] == pending.nonce


def test_pairing_never_trusts_a_profile_name_from_the_page(tmp_path: Path) -> None:
    """The mapping is keyed by the profile *the core opened*, not by what the page reports."""
    store = pairing.PairingStore(tmp_path / "pairings.json")
    pending = store.mint(profile="Profile 8", now=1000.0)

    # The page claims to be a different profile. The core's record wins.
    assert store.redeem(pending.nonce, profile="Profile 5", now=1001.0) is None
