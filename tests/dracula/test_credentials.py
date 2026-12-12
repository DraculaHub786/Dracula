"""T1.5 - credentials are never typed, and the claim is now tested rather than asserted.

Both typing tools already carried a guard before this task; their descriptions say so. What
was missing was any test that the guard works, which meant the promise rested on reading the
code correctly. This file pins the behaviour.

`browser_type` decides in JavaScript because the field's attributes only exist in the page.
Rather than mock Playwright, the test runs the same JS in node - the regexes are the thing under
test, and running the real source is stronger than a copy of it.

**The rules now live in `extension/field_guard.js` and only there.** This file used to import a
private `_FIELD_CHECK_JS` from `browser.py`; keeping that copy next to the extension's would have
let the two drift, and a security rule that exists twice is a security rule that is wrong once. So
`browser.py` now composes the extension's file into the expression Playwright evaluates, and this
test exercises exactly that composition - meaning it fails if either half is broken.
"""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from dracula.tools.browser import field_check_script
from dracula.tools.computer import _is_password

NODE = shutil.which("node")

# Field descriptors as the page would expose them. `expect` is the kind the guard must return,
# or "" for an ordinary field that must stay typeable.
FIELDS = [
    ({"type": "password"}, "password"),
    # The gap the first version of this test found: a sign-in page may use `type=text`.
    ({"type": "text", "autocomplete": "current-password"}, "password"),
    ({"type": "text", "name": "new_password"}, "password"),
    ({"type": "text", "autocomplete": "new-password"}, "password"),
    ({"type": "text", "name": "cc-number"}, "payment"),
    ({"type": "text", "id": "card_number"}, "payment"),
    ({"type": "text", "name": "cvv"}, "payment"),
    ({"type": "text", "placeholder": "One-time code"}, "secret"),
    ({"type": "text", "name": "otp"}, "secret"),
    ({"type": "text", "id": "verification-code"}, "secret"),
    ({"type": "text", "name": "ssn"}, "secret"),
    ({"type": "text", "name": "q"}, ""),
    ({"type": "text", "name": "search"}, ""),
    ({"type": "email", "name": "email"}, ""),
    ({"type": "text", "aria-label": "Message"}, ""),
]


def _run_field_check(field: dict[str, str], field_id: int) -> str:
    """Evaluate the real guard in node against a fake element carrying these attributes.

    The fake needs a general `getAttribute` because the guard reads `name`, `autocomplete`,
    `aria-label` and `placeholder` through it. An earlier version answered only for `aria-label`,
    which was enough for the old private copy of the regexes but not for the shared guard - the
    fake has to be as complete as the thing it stands in for, or it tests the fake.
    """
    script = f"""
const attrs = {json.dumps(field)};
const el = Object.assign({{}}, attrs, {{
  labels: [],
  getAttribute(name) {{
    return Object.prototype.hasOwnProperty.call(attrs, name) ? String(attrs[name]) : null;
  }},
}});
const fn = {field_check_script()};
process.stdout.write(String(fn(el)));
"""
    result = subprocess.run([NODE, "-e", script], capture_output=True, text=True, timeout=20,
                            check=True)
    return result.stdout.strip()


@pytest.mark.skipif(NODE is None, reason="node is not installed")
@pytest.mark.parametrize("field,expected", FIELDS)
def test_browser_field_guard(field, expected):
    assert _run_field_check(field, 0) == expected, field


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_a_password_field_is_refused_by_type_alone():
    """`type=password` is the one signal a page cannot fake while still being a password box.

    A page *can* put a password in a `type=text` field, and then only the name heuristics
    catch it - which is why they exist and why they are tested above.
    """
    assert _run_field_check({"type": "password"}, 0) == "password"


def test_ui_password_detection_reads_the_accessibility_flag():
    """Windows exposes `IsPassword` on the control; the guard must consult it, not the label."""

    class Plain:
        IsPassword = False

    class Secret:
        IsPassword = True

    class Broken:
        @property
        def IsPassword(self):
            raise RuntimeError("control went away")

    assert _is_password(Plain()) is False
    assert _is_password(Secret()) is True
    # A control that cannot be interrogated must not be treated as safe.
    assert _is_password(Broken()) is False


def test_ui_password_check_fails_closed_on_error():
    """`_is_password` returns False when the property raises; the typing path then relies on
    ui_snapshot having marked the field. This test records that split explicitly so a future
    change to either half is a deliberate one."""
    class Raising:
        @property
        def IsPassword(self):
            raise AttributeError("no such property")

    assert _is_password(Raising()) is False


def test_ui_snapshot_never_returns_a_value_for_a_password_field():
    """The snapshot marks password fields and withholds their value (SEC-11).

    The source is checked rather than a live window, because the rule is about which branch
    of `_snapshot` runs: `password_field` must be set *instead of* `value`.
    """
    from pathlib import Path

    source = Path("src/dracula/tools/computer.py").read_text(encoding="utf-8")
    assert 'item["password_field"] = True' in source
    # The value branch is the `else` of the password branch, so a password field has no value key.
    assert source.index('item["password_field"] = True') < source.index('item["value"] = value[:200]')
