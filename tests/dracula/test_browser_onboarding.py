# path: tests/dracula/test_browser_onboarding.py
"""T5.5's onboarding surface: what the HUD and `doctor` can honestly report.

The launch, registry and profile-discovery boundaries are faked; the methods under test are the
real ones the WebSocket handler calls. A "connected" badge is only allowed to come from the
extension actually answering over the bridge.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from dracula.dracula.browser import launch, pairing, profiles
from dracula.gateway import Hub


def _hub(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Hub:
    # Onboarding's methods need no audio/COM services. Building a full Hub starts native
    # dependencies that have no business in this test, so construct only the state they read.
    hub = Hub.__new__(Hub)
    hub.pairing = pairing.Coordinator(pairing.PairingStore(tmp_path / "pairings.json"), port=47821)
    hub.pairing_profile = None
    hub.extension_connected = False
    hub.extension_version = ""
    hub.browser_bridge = None

    async def _no_integrations() -> None:
        return None

    monkeypatch.setattr(hub, "broadcast_integrations", _no_integrations)
    return hub


def _root(*entries: profiles.Profile) -> profiles.ChromeRoot:
    return profiles.ChromeRoot(Path("C:/fake/User Data"), tuple(entries))


def _patch_profiles(monkeypatch: pytest.MonkeyPatch, roots: list[profiles.ChromeRoot]) -> None:
    monkeypatch.setattr("dracula.gateway.chrome_profiles.find_roots", lambda: roots)


def _patch_register(monkeypatch: pytest.MonkeyPatch, **status: Any) -> None:
    payload = {"host": "com.dracula.host", "registered": True, "present": True,
               "extension_id": "eofgcfgmejamhjocbnmcohokngkdmkol", "detail": ""}
    payload.update(status)
    monkeypatch.setattr("dracula.gateway.chrome_register.status", lambda: payload)


def _fake_launch(monkeypatch: pytest.MonkeyPatch, seen: list[launch.LaunchPlan],
                 exc: Exception | None = None) -> None:
    monkeypatch.setattr(launch, "build_plan", lambda directory, url="": launch.LaunchPlan(
        "chrome.exe", directory, url))

    def _launch(plan: launch.LaunchPlan) -> dict:
        seen.append(plan)
        if exc is not None:
            raise exc
        return {"profile": plan.directory, "url": plan.url, "pid": 1, "argv": plan.argv()}

    monkeypatch.setattr(launch, "launch", _launch)


async def test_status_is_disconnected_and_unpaired_before_anything_happens(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_profiles(monkeypatch, [])
    _patch_register(monkeypatch, present=False, registered=False)
    hub = _hub(tmp_path, monkeypatch)

    status = await hub.browser_status()

    assert status["extension"] == {"state": "disconnected", "version": ""}
    assert status["paired"] == {"state": "unpaired", "profiles": []}
    assert status["profiles"] == []
    assert status["pairing_in_progress"] is False
    assert status["host"]["registered"] is False


async def test_status_reports_real_profiles_and_pairs(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    roots = [_root(profiles.Profile("Default", "Personal"),
                   profiles.Profile("Profile 1", "Work"),
                   profiles.Profile("Profile 2", "Deleted", available=False))]
    _patch_profiles(monkeypatch, roots)
    _patch_register(monkeypatch)
    hub = _hub(tmp_path, monkeypatch)
    hub.pairing._store.mint(profile="Profile 1")
    hub.pairing._store.redeem(
        hub.pairing._store.mint(profile="Profile 1").nonce, profile="Profile 1")

    status = await hub.browser_status()

    assert [p["directory"] for p in status["profiles"]] == ["Default", "Profile 1"], \
        "a deleted profile must not be offered"
    assert status["paired"]["state"] == "paired"
    assert [p["directory"] for p in status["paired"]["profiles"]] == ["Profile 1"]


async def test_pairing_needs_chrome_and_a_real_profile(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    hub = _hub(tmp_path, monkeypatch)
    _patch_profiles(monkeypatch, [])

    assert (await hub.start_pairing())["reason"] == "no_chrome"

    _patch_profiles(monkeypatch, [_root(profiles.Profile("Default", "Personal"))])
    missing = await hub.start_pairing("Profile 9")
    assert missing["ok"] is False
    assert missing["reason"] == "profile"
    assert "No Chrome profile matches" in missing["detail"]


async def test_pairing_records_the_profile_and_opens_its_nonce_page(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_profiles(monkeypatch, [_root(profiles.Profile("Profile 5", "Work"))])
    seen: list[launch.LaunchPlan] = []
    _fake_launch(monkeypatch, seen)
    hub = _hub(tmp_path, monkeypatch)

    result = await hub.start_pairing("Work")

    assert result["ok"] is True
    assert result["profile"] == "Profile 5"
    assert hub.pairing_profile == "Profile 5"
    assert hub.pairing._store.pending(result["url"].rsplit("/", 1)[-1]) is not None
    assert seen[0].directory == "Profile 5"
    assert seen[0].url == result["url"]


async def test_a_failed_launch_leaves_no_half_finished_pairing(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_profiles(monkeypatch, [_root(profiles.Profile("Profile 5", "Work"))])
    _fake_launch(monkeypatch, [], FileNotFoundError("Chrome is not installed"))
    hub = _hub(tmp_path, monkeypatch)

    result = await hub.start_pairing("Work")

    assert result["ok"] is False
    assert result["reason"] == "launch"
    assert hub.pairing_profile is None


async def test_verify_refuses_to_claim_a_connection_without_a_bridge(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    hub = _hub(tmp_path, monkeypatch)

    result = await hub.verify_extension()

    assert result["ok"] is False
    assert result["reason"] == "not_connected"
    assert hub.extension_connected is False


async def test_verify_asks_the_extension_for_a_pong(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict] = []

    class Bridge:
        connected = True

        async def request(self, command: dict) -> dict:
            calls.append(command)
            return {"ok": True, "type": "pong", "uptimeMs": 3}

    hub = _hub(tmp_path, monkeypatch)
    hub.browser_bridge = Bridge()

    result = await hub.verify_extension()

    assert result["ok"] is True
    assert calls[0]["command"] == "ping"
    assert hub.extension_connected is True


async def test_verify_does_not_flip_connected_when_the_extension_fails(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class Bridge:
        connected = True

        async def request(self, command: dict) -> dict:
            return {"ok": False, "reason": "no_permission"}

    hub = _hub(tmp_path, monkeypatch)
    hub.browser_bridge = Bridge()

    assert (await hub.verify_extension())["reason"] == "no_permission"
    assert hub.extension_connected is False


async def test_site_permission_is_opened_not_granted(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_profiles(monkeypatch, [_root(profiles.Profile("Default", "Personal"))])
    seen: list[launch.LaunchPlan] = []
    _fake_launch(monkeypatch, seen)
    hub = _hub(tmp_path, monkeypatch)

    bad = await hub.open_site_permission("file:///etc/passwd")
    assert bad == {"ok": False, "reason": "url",
                   "detail": "Only http(s) URLs can be opened."}

    result = await hub.open_site_permission("example.com/login", "Personal")
    assert result == {"ok": True, "profile": "Default", "url": "https://example.com/login"}
    assert seen[-1].url == "https://example.com/login"


async def test_doctor_reports_registration_and_pairing(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from dracula.doctor import OK, WARN, _browser_extension

    monkeypatch.setattr("dracula.dracula.browser.register.status", lambda: {
        "host": "com.dracula.host", "registered": False, "present": False,
        "extension_id": "eofgcfgmejamhjocbnmcohokngkdmkol", "detail": "no registry entry"})
    monkeypatch.setattr("dracula.config.DATA_DIR", tmp_path)
    state, detail = _browser_extension()
    assert state == WARN
    assert "not set up" in detail

    monkeypatch.setattr("dracula.dracula.browser.register.status", lambda: {
        "host": "com.dracula.host", "registered": True, "present": True,
        "extension_id": "eofgcfgmejamhjocbnmcohokngkdmkol", "detail": ""})
    state, detail = _browser_extension()
    assert state == WARN
    assert "no Chrome profile paired" in detail

    from dracula.dracula.browser import pairing
    store = pairing.PairingStore(tmp_path / "pairings.json")
    pending = store.mint(profile="Profile 3")
    store.redeem(pending.nonce, profile="Profile 3")
    state, detail = _browser_extension()
    assert state == OK
    assert "Profile 3" in detail
