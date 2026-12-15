# path: tests/dracula/test_pairing_flow.py
"""T5.4's wiring: the page the core serves, and the bridge message that redeems a nonce."""

from __future__ import annotations

from pathlib import Path

from dracula.core.browser import pairing


def test_a_pairing_page_is_served_for_a_minted_nonce(tmp_path: Path) -> None:
    store = pairing.PairingStore(tmp_path / "pairings.json")
    pending = store.mint(profile="Profile 8")
    coordinator = pairing.Coordinator(store, port=47821)

    url = coordinator.url_for(pending)
    assert url.startswith("http://127.0.0.1:47821/pair/")
    assert pending.nonce in url

    body = coordinator.page(pending.nonce)
    assert body is not None
    assert "dracula-pairing-nonce" in body
    assert "Dracula" in body

    assert coordinator.page("not-minted") is None, "a page for an unminted nonce"


def test_the_gateway_message_redeems_the_nonce_for_the_profile_that_opened_it(tmp_path: Path) -> None:
    store = pairing.PairingStore(tmp_path / "pairings.json")
    pending = store.mint(profile="Profile 8")
    coordinator = pairing.Coordinator(store, port=47821)

    # The extension sends the nonce; the profile comes from the coordinator's own launch record,
    # never from the message.
    outcome = coordinator.redeem(pending.nonce, profile="Profile 8")
    assert outcome == {"ok": True, "profile": "Profile 8"}
    assert coordinator.redeem(pending.nonce, profile="Profile 8")["ok"] is False


def test_the_extension_reads_the_page_marker_and_sends_it_to_the_core() -> None:
    """The content script must exist, be injected, and send a type=pair message."""
    root = Path(__file__).resolve().parents[2]
    script = (root / "extension" / "pairing.js").read_text(encoding="utf-8")
    worker = (root / "extension" / "background.js").read_text(encoding="utf-8")

    assert "dracula-pairing-nonce" in script
    assert "'dracula-pair'" in script or '\"dracula-pair\"' in script
    assert "'pairing.js'" in worker, "the worker must inject the pairing reader"
    assert "type: 'pair'" in worker, "the worker must relay the nonce as a pair message"


async def test_the_core_serves_the_page_and_redeems_the_bridge_message(tmp_path: Path) -> None:
    """The real gateway route and the real bridge handler, with no browser and no port bound."""
    import httpx2 as httpx

    from dracula.config import PORT
    from dracula.gateway import Hub, create_app

    hub = Hub("t" * 32)
    hub.pairing = pairing.Coordinator(pairing.PairingStore(tmp_path / "pairings.json"), port=PORT)
    hub.pairing_profile = "Profile 8"
    pending = hub.pairing._store.mint(profile="Profile 8")

    # ASGITransport does not run the app's lifespan, so this exercises the route without starting
    # the real hub (which would open the bridge's port).
    transport = httpx.ASGITransport(app=create_app(hub))
    async with httpx.AsyncClient(transport=transport, base_url=f"http://127.0.0.1:{PORT}") as client:
        good = await client.get(f"/pair/{pending.nonce}", headers={"host": f"127.0.0.1:{PORT}"})
        assert good.status_code == 200
        assert "dracula-pairing-nonce" in good.text
        bad = await client.get("/pair/not-minted", headers={"host": f"127.0.0.1:{PORT}"})
        assert bad.status_code == 404
        rebound = await client.get(f"/pair/{pending.nonce}", headers={"host": "evil.example"})
        assert rebound.status_code == 403

    await hub._on_extension_message({"type": "pair", "nonce": pending.nonce})
    assert hub.pairing._store.mapping()["Profile 8"]["nonce"] == pending.nonce
    assert hub.pairing_profile is None, "a redeemed pairing must leave no pending profile"

    await hub._on_extension_message({"type": "pair", "nonce": pending.nonce})
    assert len(hub.pairing._store.mapping()) == 1, "a nonce must not be redeemable twice"


def test_pairing_uses_dynamic_core_port_not_hardcoded_default(tmp_path: Path) -> None:
    """When core shifts off 47821, Hub + pairing + extension URL checks use the bound port."""
    from dracula.gateway import Hub, create_app
    from dracula.store import Store

    store = Store(tmp_path / "dracula.db")
    hub = Hub("t" * 32, store=store, port=47823)
    try:
        assert hub.pairing.url_for(hub.pairing._store.mint(profile="Default")).startswith("http://127.0.0.1:47823/pair/")
        hub2 = Hub("t" * 32, store=store)
        create_app(hub2, port=47825)
        assert hub2.pairing.url_for(hub2.pairing._store.mint(profile="Default")).startswith("http://127.0.0.1:47825/pair/")
    finally:
        store.close()

    root = Path(__file__).resolve().parents[2]
    worker = (root / "extension" / "background.js").read_text(encoding="utf-8")
    script = (root / "extension" / "pairing.js").read_text(encoding="utf-8")
    assert "47846" in worker and "47846" in script
