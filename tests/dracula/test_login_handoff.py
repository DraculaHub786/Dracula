# path: tests/dracula/test_login_handoff.py
"""T5.7: the login handoff runs against a mock login site in a real browser.

The done-when is a scripted e2e against a mock login site. This is that: a loopback HTTP site with a
login wall, a Google account chooser, a password page and a ready page. The real extension content
scripts run in Chromium, and `LoginHandoff` drives them through `messages.handle` - the same entry
point the service worker uses. The only stand-in is the transport: a `PageBridge` calls the content
router directly instead of going through native messaging.

**No secret is typed.** The password page carries a known secret value, and the test asserts that
value never appears in any bridge payload or callback. It also records every command the state
machine sends: there must be no `type` command at all, and the only `click`s are the chosen method
and the chosen account.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread

import pytest

from dracula.dracula.browser.aliases import Site
from dracula.dracula.browser.handoff import LoginHandoff, LoginPacks
from dracula.dracula.browser.scope import Extension
from dracula.dracula.contract import TaskContract

ROOT = Path(__file__).resolve().parents[2]
EXTENSION = ROOT / "extension"
CONTENT_SCRIPTS = ("field_guard.js", "refs.js", "scope.js", "actions.js", "messages.js")
PASSWORD = "hunter2-never-read-or-typed"

PAGES = {
    "/login": """<!doctype html><html><head><title>Sign in</title></head><body>
      <h1>Sign in to Kimi</h1>
      <div data-login-wall>
        <button type="button" data-login-method id="google">Continue with Google</button>
        <button type="button" data-login-method id="phone">Use phone</button>
      </div>
      <a href="/other">Other options</a>
      <script>
        document.getElementById('google').onclick = () => location.href = '/chooser';
        document.getElementById('phone').onclick = () => location.href = '/password';
      </script>
    </body></html>""",
    "/chooser": """<!doctype html><html><head><title>Choose an account</title></head><body>
      <h1>Choose an account</h1>
      <ul>
        <li data-identifier="a@example.com"><button type="button" class="account"
            data-email="a@example.com"><span data-email>a@example.com</span></button></li>
        <li data-identifier="b@example.com"><button type="button" class="account"
            data-email="b@example.com"><span data-email>b@example.com</span></button></li>
      </ul>
      <button type="button">Continue</button>
      <script>
        for (const tile of document.querySelectorAll('.account')) {
          tile.onclick = () => location.href = '/password';
        }
      </script>
    </body></html>""",
    "/password": f"""<!doctype html><html><head><title>Password</title></head><body>
      <h1>Welcome back</h1>
      <label for="pw">Password</label>
      <input id="pw" type="password" autocomplete="current-password" value="{PASSWORD}">
      <label for="otp">One-time code</label>
      <input id="otp" name="otp" type="text" value="123456">
    </body></html>""",
    "/captcha": """<!doctype html><html><head><title>Verify you are human</title></head><body>
      <h1>Security check</h1>
      <div data-login-wall>
        <button type="button" data-login-method id="human">Verify you are human (CAPTCHA)</button>
      </div>
    </body></html>""",
    "/passkey": """<!doctype html><html><head><title>Sign in with a passkey</title></head><body>
      <h1>Passkey required</h1>
      <button type="button">Use passkey</button>
    </body></html>""",
    "/ready": """<!doctype html><html><head><title>Kimi</title></head><body>
      <h1>You're in</h1>
      <div role="textbox" aria-label="Message" contenteditable="true"></div>
    </body></html>""",
}


def serve() -> tuple[HTTPServer, str]:
    """Serve the mock login site on loopback."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            body = PAGES.get(self.path, "<h1>not found</h1>").encode("utf-8")
            self.send_response(200 if self.path in PAGES else 404)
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
    """The transport the state machine sees, with the real content router behind it."""

    def __init__(self, page, base: str) -> None:
        self.page = page
        self.base = base
        self.sent: list[dict] = []
        self._installed = False

    async def request(self, command, *, tab_id=None, timeout=30.0) -> dict:
        self.sent.append(command)
        if command["command"] == "navigate":
            await self.page.goto(self.base + command["url"])
        await self.page.wait_for_function("() => Boolean(window.Dracula && window.Dracula.messages)")
        result = await self.page.evaluate(
            "(command) => Dracula.messages.handle(command)", command)
        if command["command"] in ("click", "submit"):
            # Let onclick navigation (location.href = ...) settle so the next command sees the new page.
            await self.page.wait_for_timeout(150)
            await self.page.wait_for_load_state("load")
        return {"ok": True, "reply": result}

    async def goto(self, path: str) -> None:
        if not self._installed:
            for source in CONTENT_SCRIPTS:
                await self.page.add_init_script(
                    script=(EXTENSION / source).read_text(encoding="utf-8"))
            self._installed = True
        await self.page.goto(self.base + path)
        await self.page.wait_for_load_state("domcontentloaded")


def contract(base: str) -> TaskContract:
    return TaskContract(
        id="c1",
        utterance="sign in to Kimi with Google",
        allowed_skills=set(),
        allowed_domains=set(),
        allowed_effects={"read", "click", "auth_grant"},
        max_risk="red",
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )


async def drive(base: str, *, method: str = "Google", account: str = "2",
                resume: bool = True, privacy: bool = False) -> tuple[dict, list[str], list[dict]]:
    """Run the whole flow in Chromium and return (state, prompts, commands)."""
    pytest.importorskip("playwright.async_api")
    from playwright.async_api import async_playwright

    prompts: list[str] = []

    async def ask_method(methods):
        prompts.append("method:" + ",".join(item.name for item in methods))
        return method

    async def ask_account(tiles):
        prompts.append("account:" + ",".join(item.name for item in tiles))
        return account

    async def confirm(exact_action):
        prompts.append("confirm:" + exact_action)
        return True

    async def wait_for_user(handoff):
        prompts.append("handoff:" + handoff.reason)
        return resume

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
            bridge = PageBridge(page, base)
            await bridge.goto("/login")
            extension = Extension(
                bridge, contract(base), Site(name="kimi", url=base + "/login"))
            flow = LoginHandoff(
                LoginPacks.load("kimi"), extension=extension,
                ask_method=ask_method, ask_account=ask_account,
                confirm=confirm, wait_for_user=wait_for_user, privacy=privacy)
            result = await flow.run()
            return (
                {"state": result.state.value, "detail": result.detail,
                 "account": result.account.name if result.account else ""},
                prompts,
                bridge.sent,
            )
        finally:
            await browser.close()


@pytest.mark.asyncio
async def test_login_handoff_e2e_against_the_mock_site() -> None:
    server, base = serve()
    try:
        result, prompts, commands = await drive(base)
    finally:
        server.shutdown()

    assert result["state"] == "ready", result
    assert result["account"] == "b@example.com", "the second tile was chosen"
    assert prompts[0].startswith("method:")
    assert "Continue with Google" in prompts[0]
    assert prompts[1].startswith("account:")
    assert "a@example.com" in prompts[1] and "b@example.com" in prompts[1]
    assert prompts[2] == "confirm:Continue as b@example.com"
    assert prompts[3] == "handoff:password"

    # The only clicks are the method the user chose and the account they picked. Nothing else.
    clicks = [command["ref"] for command in commands if command["command"] == "click"]
    assert len(clicks) == 2, commands
    assert not [command for command in commands if command["command"] == "type"], (
        "the login flow must never type into a secret field")

    # The password value never appears in anything the core saw.
    assert PASSWORD not in json.dumps(commands)
    assert PASSWORD not in json.dumps(prompts)


@pytest.mark.asyncio
async def test_an_account_not_on_the_page_cannot_be_chosen() -> None:
    server, base = serve()
    try:
        result, _, commands = await drive(base, account="attacker@evil.test")
    finally:
        server.shutdown()

    assert result["state"] == "failed"
    assert "not one of the accounts on the page" in result["detail"]
    assert not [command for command in commands if command["command"] == "type"]


@pytest.mark.asyncio
async def test_a_cancel_at_the_handoff_does_not_become_ready() -> None:
    server, base = serve()
    try:
        result, _, _ = await drive(base, resume=False)
    finally:
        server.shutdown()

    assert result["state"] == "cancelled"
    assert "not resumed" in result["detail"]


@pytest.mark.asyncio
async def test_a_page_without_a_login_wall_is_ready_without_prompts() -> None:
    pytest.importorskip("playwright.async_api")
    server, base = serve()
    try:
        from playwright.async_api import async_playwright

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
                bridge = PageBridge(page, base)
                await bridge.goto("/ready")
                prompts: list[str] = []

                async def never(options):
                    prompts.append("asked")

                async def approve(action):
                    prompts.append("asked")
                    return True

                extension = Extension(
                    bridge, contract(base), Site(name="kimi", url=base + "/ready"))
                flow = LoginHandoff(
                    LoginPacks.load("kimi"), extension=extension,
                    ask_method=never, ask_account=never,
                    confirm=approve, wait_for_user=never)
                result = await flow.run()
                commands = list(bridge.sent)
            finally:
                await browser.close()
    finally:
        server.shutdown()

    assert result.ready
    assert prompts == []
    assert [command["command"] for command in commands] == ["snapshot", "find"]


@pytest.mark.asyncio
async def test_privacy_mode_masks_account_emails_in_prompt() -> None:
    server, base = serve()
    try:
        result, prompts, _ = await drive(base, privacy=True)
    finally:
        server.shutdown()

    assert result["state"] == "ready"
    account_prompt = next(p for p in prompts if p.startswith("account:"))
    assert "a…@example.com" in account_prompt
    assert "b…@example.com" in account_prompt
    assert "a@example.com" not in account_prompt
    assert "b@example.com" not in account_prompt


@pytest.mark.asyncio
async def test_captcha_or_passkey_triggers_handoff_without_typing() -> None:
    pytest.importorskip("playwright.async_api")
    from playwright.async_api import async_playwright

    server, base = serve()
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
                for path, expected_reason in (("/captcha", "captcha"), ("/passkey", "passkey")):
                    page = await browser.new_page()
                    bridge = PageBridge(page, base)
                    await bridge.goto(path)
                    # Snapshot directly through LoginHandoff._handoff_reason on the real extension output.
                    extension = Extension(
                        bridge, contract(base), Site(name="kimi", url=base + path))
                    snap = await extension.snapshot()
                    assert LoginHandoff._handoff_reason(snap["reply"]) == expected_reason
            finally:
                await browser.close()
    finally:
        server.shutdown()


def test_login_handoff_upgrades_extension_to_login_step_with_auth_domains() -> None:
    class StubBridge:
        async def request(self, command, *, tab_id=None, timeout=30.0) -> dict:
            return {"ok": True, "reply": {"ok": True}}

    async def noop(*_args):
        return ""

    async def yes(*_args):
        return True

    ext = Extension(StubBridge(), contract("https://kimi.moonshot.cn"),
                    Site(name="kimi", url="https://kimi.moonshot.cn/"))
    flow = LoginHandoff(
        LoginPacks.load("kimi"), extension=ext,
        ask_method=noop, ask_account=noop, confirm=yes, wait_for_user=yes)
    assert flow.extension.step == "login"
    assert "accounts.google.com" in flow.extension.auth_domains
