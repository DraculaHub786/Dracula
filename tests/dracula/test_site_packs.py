# path: tests/dracula/test_site_packs.py
"""T5.6: site knowledge is YAML, and every selector is proved against saved HTML."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from dracula.dracula.browser.packs import PACKS_DIR, PackError, load_pack, load_packs
from dracula.dracula.browser.scope import Extension, ScopeError
from dracula.dracula.contract import TaskContract

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "dracula" / "fixtures" / "site_packs"
EXTENSION = ROOT / "extension"
PACK_NAMES = ["kimi", "google_account_chooser", "generic_login", "generic_search"]
CONTENT_SCRIPTS = ("field_guard.js", "refs.js", "scope.js", "actions.js", "messages.js")


def test_all_four_packs_ship_and_load() -> None:
    packs = load_packs()
    assert set(packs) == set(PACK_NAMES)
    for name in PACK_NAMES:
        assert (PACKS_DIR / f"{name}.yaml").is_file()


@pytest.mark.parametrize("name", PACK_NAMES)
def test_a_pack_names_its_site_and_has_selectors(name: str) -> None:
    pack = load_pack(name)
    assert pack.name == name
    assert pack.url.startswith("https://")
    assert pack.domains
    assert pack.elements
    for element, strategies in pack.elements.items():
        assert strategies, f"{name}.{element} has no selector"
        for strategy in strategies:
            assert strategy.as_message(), f"{name}.{element} has an empty strategy"


async def _resolve_in_browser(fixture: str, strategies: dict) -> dict:
    from playwright.async_api import async_playwright

    sources = [(EXTENSION / source).read_text(encoding="utf-8") for source in CONTENT_SCRIPTS]
    script = """(strategies) => {
        const out = {};
        for (const [element, attempts] of Object.entries(strategies)) {
            out[element] = attempts.map((s) => Dracula.actions.find(s));
        }
        return out;
    }"""
    async with async_playwright() as driver:
        browser = None
        last = None
        ci_args = {"args": ["--no-sandbox"]} if (sys.platform.startswith("linux") and os.environ.get("CI")) else {}
        for options in ({"channel": "msedge"}, {"channel": "chrome"}, ci_args):
            try:
                browser = await driver.chromium.launch(**options)
                break
            except Exception as error:
                last = error
        if browser is None:
            pytest.skip(f"no Chromium-based browser ({last})")
        try:
            page = await browser.new_page()
            await page.set_content(fixture)
            for source in sources:
                await page.add_script_tag(content=source)
            return await page.evaluate(script, strategies)
        finally:
            await browser.close()


@pytest.mark.parametrize("name", PACK_NAMES)
def test_every_strategy_resolves_through_the_real_extension(name: str) -> None:
    """Every fallback is exercised, not only the first, in a real browser DOM."""
    pytest.importorskip("playwright.async_api")
    pack = load_pack(name)
    fixture = (FIXTURES / f"{name}.html").read_text(encoding="utf-8")
    strategies = {
        element: [strategy.as_message() for strategy in items]
        for element, items in pack.elements.items()
    }
    found = asyncio.run(_resolve_in_browser(fixture, strategies))
    for element, attempts in found.items():
        for index, result in enumerate(attempts):
            assert result["ok"] is True, f"{name}.{element}[{index}] did not resolve: {result}"
            assert result["ref"] > 0
            assert "value" not in result, "find must not read field values"


@pytest.mark.parametrize("name", PACK_NAMES)
async def test_a_pack_strategy_reaches_the_wire_through_the_scoped_client(name: str) -> None:
    """The core's Extension sends the exact strategy the pack loaded, under a read scope."""
    from dracula.dracula.browser.aliases import Site
    from dracula.dracula.browser.scope import Extension
    from dracula.dracula.contract import TaskContract

    pack = load_pack(name)
    element = min(pack.elements)
    strategy = pack.elements[element][0].as_message()

    class FakeBridge:
        def __init__(self) -> None:
            self.sent: list[dict] = []

        async def request(self, command, *, tab_id=None, timeout=30.0) -> dict:
            self.sent.append(command)
            return {"ok": True, "reply": {"ok": True}}

    contract = TaskContract(
        id="c1",
        utterance="find the field",
        allowed_skills=set(),
        allowed_domains=set(),
        allowed_effects={"read"},
        max_risk="green",
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )
    bridge = FakeBridge()
    site = Site(name=pack.name, url=pack.url)
    await Extension(bridge, contract, site).find(strategy)

    assert bridge.sent[0]["command"] == "find"
    assert bridge.sent[0]["selector"] == strategy
    assert bridge.sent[0]["scope"]["effects"] == ["find"]
    assert bridge.sent[0]["scope"]["domains"] == [pack.host]


def test_a_malformed_pack_is_refused_at_load(tmp_path: Path) -> None:
    bad = tmp_path / "bad.yaml"
    bad.write_text(
        chr(10).join([
            "name: bad",
            "url: https://example.com/",
            "domains: [example.com]",
            "elements:",
            "  field:",
            "    - {css: ''}",
            "",
        ]),
        encoding="utf-8",
    )
    with pytest.raises(PackError, match="selector"):
        load_pack("bad", tmp_path)


def test_a_pack_cannot_name_a_domain_outside_its_own_url(tmp_path: Path) -> None:
    bad = tmp_path / "evil.yaml"
    bad.write_text(
        chr(10).join([
            "name: evil",
            "url: https://example.com/",
            "domains: [evil.test]",
            "elements:",
            "  field:",
            "    - {css: input}",
            "",
        ]),
        encoding="utf-8",
    )
    with pytest.raises(PackError, match="domain"):
        load_pack("evil", tmp_path)



def test_selectors_are_in_the_plans_order(tmp_path: Path) -> None:
    bad = tmp_path / "order.yaml"
    bad.write_text(
        """
name: order
url: https://example.com/
domains: [example.com]
elements:
  field:
    - {css: input}
    - {role: {role: textbox, name: Search}}
""".lstrip(),
        encoding="utf-8",
    )
    with pytest.raises(PackError, match="order selectors"):
        load_pack("order", tmp_path)


class _Bridge:
    def __init__(self) -> None:
        self.sent: list[dict] = []

    async def request(self, command, *, tab_id=None, timeout=30.0) -> dict:
        self.sent.append(command)
        return {"ok": True, "reply": {"ok": True}}


@pytest.mark.asyncio
async def test_find_is_refused_before_the_bridge_without_read() -> None:
    from dracula.dracula.browser.aliases import Site

    site = Site(name="generic_search", url="https://example.com/search")
    contract = TaskContract(
        id="c1",
        utterance="search",
        allowed_skills=set(),
        allowed_domains=set(),
        allowed_effects={"navigate"},
        max_risk="green",
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )
    bridge = _Bridge()
    with pytest.raises(ScopeError, match="read"):
        await Extension(bridge, contract, site).find({"kind": "label", "value": "Search"})
    assert bridge.sent == []


def test_find_of_a_password_field_returns_no_value() -> None:
    pytest.importorskip("playwright.async_api")
    pack = load_pack("generic_login")
    fixture = (FIXTURES / "generic_login.html").read_text(encoding="utf-8")
    strategies = {"password": [s.as_message() for s in pack.elements["password"]]}
    found = asyncio.run(_resolve_in_browser(fixture, strategies))
    blob = json.dumps(found)
    assert "fixture-secret" not in blob
    assert "value" not in found["password"][0]
