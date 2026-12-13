# path: tests/dracula/test_extension.py
"""T5.1: the extension's manifest, its single classifier, and the invariant a password never leaves.

**What T5.1's "done when" actually says:** *"Tests against a local test page containing a password
field: its value is never returned."* So the last test in this file is not a unit test - it serves a
page, runs the extension's own `snapshot` and `read_field` against it inside a real Chromium, and
asserts that the password's value appears nowhere in anything that could be sent to the core.

**Why the classifier is shared rather than re-implemented here.** `extension/field_guard.js` is
canonical and `src/dracula/tools/browser.py` injects it. If this file tested a third copy, the test
could pass while either real one was broken. So the tests load the actual file and call it.

**Why a real browser and not jsdom.** The behaviour under test is partly *the DOM's*: `element.type`
is `'password'` for `<input type=password>` regardless of the attribute string, `labels` resolves
through the document, and `getBoundingClientRect` is what makes `visible()` meaningful. A headless
fake would let a wrong classifier look right. Chromium is already a dependency for Playwright.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
EXTENSION = ROOT / "extension"
MANIFEST = EXTENSION / "manifest.json"

# The ID is derived from the manifest's key, not chosen. Re-deriving it here means a regenerated key
# cannot silently invalidate the native host's allowed_origins without a test going red.
EXPECTED_EXTENSION_ID = "eofgcfgmejamhjocbnmcohokngkdmkol"


def manifest() -> dict:
    return json.loads(MANIFEST.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------------------------
# The manifest's shape. These are the properties that would be vulnerabilities if they regressed.
# ---------------------------------------------------------------------------------------------


def test_manifest_is_valid_json_and_mv3() -> None:
    data = manifest()
    assert data["manifest_version"] == 3
    assert data["name"]
    assert data["version"]


def test_extension_id_is_derived_from_the_committed_key() -> None:
    """The ID Chrome will show must be the one the native host's allow-list names."""
    import base64
    import hashlib

    key = manifest()["key"]
    digest = hashlib.sha256(base64.b64decode(key)).digest()[:16]
    derived = "".join(chr(ord("a") + int(nibble, 16)) for nibble in digest.hex())
    assert derived == EXPECTED_EXTENSION_ID


def test_manifest_grants_no_site_access_up_front() -> None:
    """T5.1: "Site access is optional and requested per site."

    A `host_permissions` entry would make this false, and would mean a scope bug is the only thing
    between the core and every site. `content_scripts` would do the same for injection.
    """
    data = manifest()
    assert "host_permissions" not in data, "site access must be optional, not granted"
    assert "content_scripts" not in data, "the extension must be injected on demand"
    assert data["optional_host_permissions"], "per-site access still has to be requestable"


def test_manifest_declares_exactly_the_permissions_it_uses() -> None:
    data = manifest()
    assert sorted(data["permissions"]) == sorted(["nativeMessaging", "scripting", "tabs", "storage"])
    # No `fetch`, no remote code: the worker has one route out, the native port.
    assert "web_accessible_resources" not in data or not data["web_accessible_resources"]


def test_there_is_exactly_one_classifier() -> None:
    """The extension's guard must be the *only* copy of the rules.

    The failure this prevents is specific and was live until today: `tools/browser.py` carried its
    own `_FIELD_CHECK_JS` with the same regexes. Two copies of a security rule drift, and the day
    one is tightened the other becomes a hole. The Python side now reads this file instead, so this
    test asserts that no second table of the same patterns has crept back in - it looks for the
    distinguishing phrase, not for the word "password", which legitimately appears in prose.
    """
    browser_py = (ROOT / "src" / "dracula" / "tools" / "browser.py").read_text(encoding="utf-8")
    assert "GUARD_SOURCE" in browser_py, "browser.py must load the shared guard"
    assert "_FIELD_CHECK_JS" not in browser_py, "browser.py must not keep a second classifier"
    assert "one.?time|otp" not in browser_py, "browser.py contains a second copy of the rules"

    # And the shared file is the one that has them.
    guard = (EXTENSION / "field_guard.js").read_text(encoding="utf-8")
    assert "one.?time|otp" in guard


def test_the_service_worker_exists_at_the_declared_path() -> None:
    """A manifest that names a missing file loads as a broken extension with no error until used."""
    for relative in ("background.js", "manifest.json"):
        assert (EXTENSION / relative).is_file(), relative


def test_every_script_the_worker_injects_exists() -> None:
    """`applyfiles` is silent about typos; Chrome is not, but only at the first command."""
    source = (EXTENSION / "background.js").read_text(encoding="utf-8")
    start = source.index("const CONTENT_SCRIPTS")
    line = source[start : source.index("]", start)]
    names = [part.strip().strip("'\"") for part in line.split("[", 1)[1].split(",")]
    for name in names:
        if not name:
            continue
        assert (EXTENSION / name).is_file(), f"background.js injects missing {name}"


# ---------------------------------------------------------------------------------------------
# The classifier, exercised through the real file.
# ---------------------------------------------------------------------------------------------


# The table is the contract. Each row is (attributes, expected kind). A field of a non-empty kind is
# never read and never typed, so a wrong row here is either a leak or a broken feature.
CLASSIFIER_CASES: list[tuple[dict, str]] = [
    # type=password is the unambiguous case.
    ({"type": "password"}, "password"),
    ({"type": "password", "name": "whatever"}, "password"),
    # The same secret in a plain text field, which is the case that motivates the name checks.
    ({"type": "text", "name": "password"}, "password"),
    ({"type": "text", "autocomplete": "current-password"}, "password"),
    ({"type": "text", "id": "user_passwd"}, "password"),
    ({"type": "text", "ariaLabel": "Passphrase"}, "password"),
    ({"type": "text", "name": "pwd"}, "password"),
    ({"type": "text", "placeholder": "Enter your password"}, "password"),
    # One-time codes and personal identifiers: refused, and told apart from payment.
    ({"type": "text", "name": "otp"}, "secret"),
    ({"type": "text", "name": "one_time_code"}, "secret"),
    ({"type": "text", "autocomplete": "one-time-code"}, "secret"),
    ({"type": "text", "name": "verification_code"}, "secret"),
    ({"type": "text", "name": "2fa"}, "secret"),
    ({"type": "text", "name": "ssn"}, "secret"),
    ({"type": "text", "name": "passport_number"}, "secret"),
    # Payment.
    ({"type": "text", "name": "card_number"}, "payment"),
    ({"type": "text", "name": "cardnumber"}, "payment"),
    ({"type": "text", "name": "cvv"}, "payment"),
    ({"type": "text", "name": "iban"}, "payment"),
    ({"type": "text", "name": "routing"}, "payment"),
    # Ordinary fields, which must stay usable or the feature does not exist.
    ({"type": "text", "name": "q"}, ""),
    ({"type": "search", "name": "query"}, ""),
    ({"type": "email", "name": "email"}, ""),
    ({"type": "text", "name": "username"}, ""),
    ({"type": "text", "name": "message"}, ""),
    ({"type": "text", "name": "search"}, ""),
]


@pytest.fixture(scope="module")
def classifier_source() -> str:
    return (EXTENSION / "field_guard.js").read_text(encoding="utf-8")


def evaluate_classifier(classifier_source: str, cases: list[dict]) -> list[str]:
    """Run the real field_guard.js in a fresh Node process and return one kind per case."""
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed; the classifier test needs it")

    script = (
        classifier_source
        + "\nconst cases = " + json.dumps(cases) + ";\n"
        + "const out = cases.map((c) => Dracula.fieldGuard.classify(c));\n"
        + "process.stdout.write(JSON.stringify(out));\n"
    )
    completed = subprocess.run(
        [node, "-e", script], capture_output=True, text=True, timeout=30, check=False
    )
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout)


def test_the_classifier_returns_the_expected_kind_for_every_case(classifier_source: str) -> None:
    attributes = [case for case, _ in CLASSIFIER_CASES]
    expected = [kind for _, kind in CLASSIFIER_CASES]
    assert evaluate_classifier(classifier_source, attributes) == expected


def test_describe_never_invents_a_value(classifier_source: str) -> None:
    """`describe` is what a snapshot is built from, so it must not have a `value` key at all."""
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")

    script = (
        classifier_source
        + "\nconst d = Dracula.fieldGuard.describe({type: 'password', name: 'password'});\n"
        + "process.stdout.write(JSON.stringify({keys: Object.keys(d), forbidden: d.forbidden}));\n"
    )
    completed = subprocess.run(
        [node, "-e", script], capture_output=True, text=True, timeout=30, check=False
    )
    assert completed.returncode == 0, completed.stderr
    result = json.loads(completed.stdout)
    assert result["forbidden"] is True
    assert "value" not in result["keys"]


# ---------------------------------------------------------------------------------------------
# The scope rules, which are pure and need no browser.
# ---------------------------------------------------------------------------------------------


def test_scope_is_default_deny(classifier_source: str) -> None:
    """No scope, an empty scope, and a scope with no effects must all refuse."""
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")

    scope_js = (EXTENSION / "scope.js").read_text(encoding="utf-8")
    cases = [
        {"scope": None, "effect": "click", "url": "https://example.com/"},
        {"scope": {}, "effect": "click", "url": "https://example.com/"},
        {"scope": {"domains": ["example.com"], "effects": []}, "effect": "click",
         "url": "https://example.com/"},
        {"scope": {"domains": [], "effects": ["click"]}, "effect": "click",
         "url": "https://example.com/"},
        # Allowed: right domain, listed effect.
        {"scope": {"domains": ["example.com"], "effects": ["click"]}, "effect": "click",
         "url": "https://www.example.com/x"},
        # Refused: effect not listed even though the domain is.
        {"scope": {"domains": ["example.com"], "effects": ["snapshot"]}, "effect": "click",
         "url": "https://example.com/"},
        # Refused: suffix confusion, the attack the label boundary exists for.
        {"scope": {"domains": ["example.com"], "effects": ["click"]}, "effect": "click",
         "url": "https://example.com.evil.test/"},
        # Refused: non-web scheme.
        {"scope": {"domains": ["example.com"], "effects": ["click"]}, "effect": "click",
         "url": "file:///etc/passwd"},
    ]
    script = (
        scope_js
        + "\nconst cases = " + json.dumps(cases) + ";\n"
        + "const out = cases.map((c) => Dracula.scope.check(c.scope, c.effect, c.url).allowed);\n"
        + "process.stdout.write(JSON.stringify(out));\n"
    )
    completed = subprocess.run(
        [node, "-e", script], capture_output=True, text=True, timeout=30, check=False
    )
    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout) == [False, False, False, False, True, False, False, False]


def test_a_redirect_needs_both_an_auth_domain_and_a_login_step() -> None:
    """T5.3: redirects pass only through the site pack's auth list, and only for login steps."""
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")

    scope_js = (EXTENSION / "scope.js").read_text(encoding="utf-8")
    scope = {"domains": ["shop.test"], "effects": ["click"], "authDomains": ["accounts.test"]}
    cases = [
        {"scope": scope, "target": "https://accounts.test/login", "step": "login"},
        {"scope": scope, "target": "https://accounts.test/login", "step": "checkout"},
        {"scope": scope, "target": "https://evil.test/login", "step": "login"},
        {"scope": scope, "target": "https://shop.test/", "step": "login"},
    ]
    script = (
        scope_js
        + "\nconst cases = " + json.dumps(cases) + ";\n"
        + "out = cases.map((c) => Dracula.scope.checkRedirect(c.scope, c.target, c.step).allowed);\n"
        + "process.stdout.write(JSON.stringify(out));\n"
    )
    completed = subprocess.run(
        [node, "-e", script], capture_output=True, text=True, timeout=30, check=False
    )
    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout) == [True, False, False, False]


# ---------------------------------------------------------------------------------------------
# The invariant: a password's value never leaves the page.
# ---------------------------------------------------------------------------------------------

async def launch_installed_chromium(driver):
    """Launch the browser this machine actually has, preferring the one the app itself drives.

    `tools/browser.py` drives Edge or Chrome through `channel=` rather than Playwright's bundled
    build, so the extension is exercised against the same engine the product uses. The bundled
    download stays as a fallback so the test runs on a bare machine - but the label is printed,
    because "passed on a different browser" is worth knowing when a DOM quirk is the suspect.
    """
    args = ["--no-sandbox"] if (sys.platform.startswith("linux") and os.environ.get("CI")) else []
    attempts = [
        ("msedge", {"channel": "msedge"}),
        ("chrome", {"channel": "chrome"}),
        ("bundled chromium", {"args": args} if args else {}),
    ]
    last: Exception | None = None
    for label, options in attempts:
        try:
            browser = await driver.chromium.launch(**options)
        except Exception as error:
            last = error
            continue
        print(f"extension test ran in: {label}")
        return browser
    pytest.skip(f"no Chromium-based browser could be launched ({last})")


def serve_once(body: str) -> tuple[object, str]:
    """Serve one page on a loopback port and return (server, url).

    **Why HTTP and not `page.set_content`.** `set_content` leaves the document at `about:blank`, and
    the scope check refuses a non-web scheme - correctly. Testing the guard against a URL it can
    never accept would have exercised none of the scope logic, and the first run proved it: the
    refusal came back as `out_of_scope` rather than `password`. A real origin makes the check mean
    something.

    Bound to 127.0.0.1 explicitly: `localhost` can resolve to ::1, and a scope naming one family
    would then refuse a URL in the other.
    """
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from threading import Thread

    payload = body.encode("utf-8")

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args: object) -> None:
            """Silence the per-request log; a test run should not print HTTP noise."""

    server = HTTPServer(("127.0.0.1", 0), Handler)
    Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}/"


PASSWORD_VALUE = "correct-horse-battery-staple-9f3"

TEST_PAGE = f"""<!doctype html>
<html><head><title>Login</title></head>
<body>
  <form>
    <label for="user">Username</label>
    <input id="user" name="username" type="text" value="afjal">
    <label for="pw">Password</label>
    <input id="pw" name="password" type="password" value="{PASSWORD_VALUE}">
    <input id="otp" name="otp" type="text" value="123456">
    <button id="go" type="button">Sign in</button>
  </form>
</body></html>
"""


@pytest.mark.asyncio
async def test_a_password_value_is_never_returned() -> None:
    """T5.1's stated done-when, run against a real page in a real browser.

    The assertion is deliberately blunt: the secret string must appear **nowhere** in the JSON of
    anything the content scripts hand back. A blunt check cannot be satisfied by a redaction that
    forgot a field.
    """
    pytest.importorskip("playwright.async_api")
    from playwright.async_api import async_playwright

    sources = [
        (EXTENSION / name).read_text(encoding="utf-8")
        for name in ("field_guard.js", "refs.js", "scope.js", "actions.js", "messages.js")
    ]

    server, url = serve_once(TEST_PAGE)

    async with async_playwright() as driver:
        browser = await launch_installed_chromium(driver)
        try:
            page = await browser.new_page()
            await page.goto(url)

            # Inject the real content scripts, in the order the manifest injects them.
            for source in sources:
                await page.add_script_tag(content=source)

            scope = {"domains": ["127.0.0.1"], "effects": ["snapshot", "read_field", "type"]}
            result = await page.evaluate(
                """async (scope) => {
                    const wait = Dracula.messages.handle({command: 'wait', scope,
                        selector: '#pw'});
                    const first = Dracula.actions.snapshot({});
                    const pwRef = first.nodes.find((n) => n.kind === 'password');
                    const read = Dracula.messages.handle({command: 'read_field', scope,
                        ref: pwRef.ref});
                    const typeIt = Dracula.messages.handle({command: 'type', scope,
                        ref: pwRef.ref, text: 'new-password'});
                    return {snapshot: first, wait: await wait, read: await read,
                        typeIt: await typeIt};
                }""",
                scope,
            )
        finally:
            await browser.close()

    server.shutdown()

    blob = json.dumps(result)

    # The password is not in the snapshot, not in the read result, and not anywhere else.
    assert PASSWORD_VALUE not in blob, "the password's value reached the extension's output"

    # The fields are still *described*, because a login cannot be explained without them.
    snapshot_nodes = result["snapshot"]["nodes"]
    assert any(node["kind"] == "password" and node["forbidden"] for node in snapshot_nodes)
    assert any(node["kind"] == "secret" for node in snapshot_nodes), "the OTP field must be classed"

    # And the two commands that would move a secret both refuse, with a reason.
    assert result["read"]["ok"] is False
    assert result["read"]["reason"] in {"password", "secret"}
    assert result["typeIt"]["ok"] is False
    assert result["typeIt"]["reason"] in {"password", "secret"}

    # The ordinary field is readable, so the refusal is targeted rather than blanket. Found by its
    # accessible name, because a snapshot deliberately carries no element id: an id is page
    # structure, and the only thing the core needs is what a person would call the field.
    username = next(node for node in snapshot_nodes if node["name"] == "Username")
    assert username["value"] == "afjal"
    assert username["forbidden"] is False
    assert "id" not in username, "a snapshot must not expose element ids"
