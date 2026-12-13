# path: tests/dracula/test_prompt_dictation.py
"""T5.8: prompt dictation - verbatim, edit commands, read_field verify, send only on send word."""

from __future__ import annotations

import os
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread

import pytest

from dracula.dracula.browser.aliases import Site
from dracula.dracula.browser.dictation import (
    DictationState,
    PromptDictation,
    apply_change,
    extract_prompt,
    parse_edit,
)
from dracula.dracula.browser.packs import load_pack
from dracula.dracula.browser.scope import Extension
from dracula.dracula.contract import build_contract

ROOT = Path(__file__).resolve().parents[2]
EXTENSION = ROOT / "extension"
CONTENT_SCRIPTS = ("field_guard.js", "refs.js", "scope.js", "actions.js", "messages.js")

KIMI_HTML = """<!doctype html>
<html><head><title>Kimi</title></head>
<body>
  <form id="chat-form">
    <div id="prompt" role="textbox" aria-label="Message" contenteditable="true"></div>
    <button id="send-btn" type="submit">Send</button>
  </form>
  <div id="submitted"></div>
  <script>
    document.getElementById('chat-form').addEventListener('submit', (e) => {
      e.preventDefault();
      document.getElementById('submitted').textContent =
        document.getElementById('prompt').textContent;
    });
  </script>
</body></html>
"""


def serve_kimi() -> tuple[HTTPServer, str]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            body = KIMI_HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: object) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}"


class PageBridge:
    def __init__(self, page) -> None:
        self.page = page
        self.sent: list[dict] = []

    async def request(self, command, *, tab_id=None, timeout=30.0) -> dict:
        self.sent.append(command)
        result = await self.page.evaluate(
            "(command) => Dracula.messages.handle(command)", command)
        return {"ok": True, "reply": result}


def test_parse_edit_and_extract_prompt() -> None:
    assert extract_prompt("Kimi mein 'summarise this PDF' likho") == "summarise this PDF"
    assert extract_prompt('Write "hello world" in Kimi') == "hello world"
    assert parse_edit("change PDF to document").kind == "change"
    assert parse_edit("PDF ko document karo").kind == "change"
    assert parse_edit("again").kind == "again"
    assert parse_edit("दोबारा").kind == "again"
    assert parse_edit("cancel").kind == "cancel"
    assert parse_edit("रद्द करो").kind == "cancel"
    assert parse_edit("aur bhejo").kind == "send"
    updated, ok = apply_change("summarise this PDF", "PDF", "document")
    assert ok and updated == "summarise this document"


@pytest.mark.asyncio
async def test_kimi_likho_types_verifies_and_asks_send_without_submitting() -> None:
    """Done-when part 1: 'Kimi mein \"summarise this PDF\" likho' types and asks 'Send?'."""
    pytest.importorskip("playwright.async_api")
    from playwright.async_api import async_playwright

    server, base = serve_kimi()
    try:
        async with async_playwright() as driver:
            browser = None
            ci_args = {"args": ["--no-sandbox"]} if (sys.platform.startswith("linux") and os.environ.get("CI")) else {}
            for options in ({"channel": "msedge"}, {"channel": "chrome"}, ci_args):
                try:
                    browser = await driver.chromium.launch(**options)
                    break
                except Exception:
                    continue
            if browser is None:
                pytest.skip("no Chromium-based browser")
            try:
                page = await browser.new_page()
                for src in CONTENT_SCRIPTS:
                    await page.add_init_script(script=(EXTENSION / src).read_text(encoding="utf-8"))
                await page.goto(base + "/")
                bridge = PageBridge(page)

                utterance = "Kimi mein 'summarise this PDF' likho"
                contract = build_contract(utterance)
                assert "type" in contract.allowed_effects
                assert "submit" not in contract.allowed_effects

                prompts: list[str] = []

                async def confirm(q: str) -> bool:
                    prompts.append(q)
                    return False

                async def no_listen() -> str | None:
                    return None

                ext = Extension(bridge, contract, Site(name="kimi", url=base + "/"))
                flow = PromptDictation(
                    load_pack("kimi"),
                    extension=ext,
                    listen_utterance=no_listen,
                    confirm_send=confirm,
                )
                result = await flow.run(utterance)
                submitted_text = await page.locator("#submitted").text_content()
            finally:
                await browser.close()
    finally:
        server.shutdown()

    assert result.state == DictationState.TYPED
    assert result.text == "summarise this PDF"
    assert result.verified is True
    assert result.submitted is False
    assert prompts == ["Send?"]
    assert submitted_text == ""
    assert [c["command"] for c in bridge.sent] == ["find", "type", "read_field"]


@pytest.mark.asyncio
async def test_kimi_likho_aur_bhejo_verifies_and_submits() -> None:
    """Done-when part 2: with 'aur bhejo', it verifies with read_field and submits."""
    pytest.importorskip("playwright.async_api")
    from playwright.async_api import async_playwright

    server, base = serve_kimi()
    try:
        async with async_playwright() as driver:
            browser = None
            ci_args = {"args": ["--no-sandbox"]} if (sys.platform.startswith("linux") and os.environ.get("CI")) else {}
            for options in ({"channel": "msedge"}, {"channel": "chrome"}, ci_args):
                try:
                    browser = await driver.chromium.launch(**options)
                    break
                except Exception:
                    continue
            if browser is None:
                pytest.skip("no Chromium-based browser")
            try:
                page = await browser.new_page()
                for src in CONTENT_SCRIPTS:
                    await page.add_init_script(script=(EXTENSION / src).read_text(encoding="utf-8"))
                await page.goto(base + "/")
                bridge = PageBridge(page)

                utterance = "Kimi mein 'summarise this PDF' likho aur bhejo"
                contract = build_contract(utterance)
                assert "submit" in contract.allowed_effects

                async def no_listen() -> str | None:
                    return None

                ext = Extension(bridge, contract, Site(name="kimi", url=base + "/"))
                flow = PromptDictation(
                    load_pack("kimi"),
                    extension=ext,
                    listen_utterance=no_listen,
                )
                result = await flow.run(utterance)
                submitted_text = await page.locator("#submitted").text_content()
            finally:
                await browser.close()
    finally:
        server.shutdown()

    assert result.state == DictationState.SUBMITTED
    assert result.verified is True
    assert result.submitted is True
    assert submitted_text == "summarise this PDF"
    assert [c["command"] for c in bridge.sent] == ["find", "type", "read_field", "read_field", "find", "submit"]


@pytest.mark.asyncio
async def test_verbatim_hindi_edit_commands_and_follow_up_bhejo() -> None:
    """Verbatim Hindi dictation + 'again' + 'change X to Y' + follow-up 'aur bhejo'."""
    pytest.importorskip("playwright.async_api")
    from playwright.async_api import async_playwright

    server, base = serve_kimi()
    try:
        async with async_playwright() as driver:
            browser = None
            ci_args = {"args": ["--no-sandbox"]} if (sys.platform.startswith("linux") and os.environ.get("CI")) else {}
            for options in ({"channel": "msedge"}, {"channel": "chrome"}, ci_args):
                try:
                    browser = await driver.chromium.launch(**options)
                    break
                except Exception:
                    continue
            if browser is None:
                pytest.skip("no Chromium-based browser")
            try:
                page = await browser.new_page()
                for src in CONTENT_SCRIPTS:
                    await page.add_init_script(script=(EXTENSION / src).read_text(encoding="utf-8"))
                await page.goto(base + "/")
                bridge = PageBridge(page)

                heard = iter(["यह पीडीएफ संक्षेप करो", "इस PDF का सारांश लिखो"])
                card_steps = iter(["again", "change PDF to दस्तावेज़", None])

                async def listen() -> str | None:
                    return next(heard, None)

                async def card(draft: str) -> str | None:
                    return next(card_steps, None)

                async def confirm_with_bhejo(q: str) -> str:
                    assert q == "Send?"
                    return "aur bhejo"

                contract = build_contract("Kimi mein likho")
                ext = Extension(bridge, contract, Site(name="kimi", url=base + "/"))
                flow = PromptDictation(
                    load_pack("kimi"),
                    extension=ext,
                    listen_utterance=listen,
                    show_card=card,
                    confirm_send=confirm_with_bhejo,
                )
                result = await flow.run("Kimi mein likho")
                submitted_text = await page.locator("#submitted").text_content()
            finally:
                await browser.close()
    finally:
        server.shutdown()

    assert result.state == DictationState.SUBMITTED
    assert result.text == "इस दस्तावेज़ का सारांश लिखो"
    assert submitted_text == "इस दस्तावेज़ का सारांश लिखो"


@pytest.mark.asyncio
async def test_cancel_on_preview_never_types_or_submits() -> None:
    class StubBridge:
        def __init__(self) -> None:
            self.sent: list[dict] = []

        async def request(self, command, *, tab_id=None, timeout=30.0) -> dict:
            self.sent.append(command)
            return {"ok": True, "reply": {"ok": True}}

    async def listen() -> str:
        return "summarise this PDF"

    async def card(_draft: str) -> str:
        return "cancel"

    bridge = StubBridge()
    ext = Extension(bridge, build_contract("write in Kimi"), Site(name="kimi", url="https://kimi.moonshot.cn/"))
    flow = PromptDictation(load_pack("kimi"), extension=ext, listen_utterance=listen, show_card=card)
    result = await flow.run("write in Kimi")
    assert result.state == DictationState.CANCELLED
    assert bridge.sent == []
