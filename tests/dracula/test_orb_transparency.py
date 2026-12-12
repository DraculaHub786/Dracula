"""The orb's window must not be a black rectangle on the desktop.

`transparent=True` reads like it does this. Measured, it does not: pywebview only tells WebView2 to
paint its background transparent, and the Win32 window underneath stays an ordinary opaque form. The
created window's extended style was `0x8050008` - no `WS_EX_LAYERED` - so Windows had no per-pixel
alpha to composite and the rectangle behind the orb was solid.

The page therefore paints one exact colour and `apply_transparency_key` has Windows punch it out.
These tests pin the three things that has to hold: the page paints the key, the Win32 calls are made
in the order that works, and a failure is survivable rather than fatal.
"""

from __future__ import annotations

import ctypes
from types import SimpleNamespace

import pytest

from dracula.dracula.orb import window as orb_window


def test_the_page_paints_the_color_key_rather_than_transparent():
    """`background:transparent` leaves WebView2's own default behind the page, which is not the key.

    A colour key is matched against real pixels, so "empty" has to be a colour Windows can compare.
    """
    html = orb_window.page()
    assert orb_window.TRANSPARENCY_KEY_RGB in html
    assert "background:transparent" not in html


def test_the_key_is_a_colour_the_orb_never_draws():
    """If the orb used the key colour anywhere, the key would eat a pixel out of the orb.

    This is not hypothetical. The first key chosen was magenta, which looks nothing like the
    blue-grey palette - and sampling showed `thinking` draws exactly one `#ff00ff` pixel, so the key
    would have punched a hole in it. Sampling only `t=0` would not have found that either: the pixel
    appears mid-animation, which is why several phases are checked here.
    """
    import io

    from PIL import Image

    from dracula.dracula.orb import compose
    from dracula.dracula.orb.spec import LOOKS

    key = tuple(int(orb_window.TRANSPARENCY_KEY_RGB[i:i + 2], 16) for i in (1, 3, 5))
    for state in LOOKS:
        for phase in (0.0, 0.25, 0.5, 0.75):
            # A PNG is compressed, so the check is on the decoded pixels, not the bytes.
            # `getcolors` returns (count, colour) pairs, which avoids both a full pixel walk and
            # the deprecated `getdata`.
            image = Image.open(io.BytesIO(compose(state, phase))).convert("RGB")
            found = image.getcolors(maxcolors=1 << 24) or []
            assert all(colour != key for _count, colour in found), (
                f"{state} at t={phase} draws the transparency key colour")


def test_the_colorref_byte_order_matches_the_css_colour():
    """`COLORREF` is 0x00BBGGRR. Swapping red and blue would key cyan and leave a magenta box."""
    value = orb_window.TRANSPARENCY_KEY_COLORREF
    blue, green, red = value & 0xFF, (value >> 8) & 0xFF, (value >> 16) & 0xFF
    assert (red, green, blue) == tuple(
        int(orb_window.TRANSPARENCY_KEY_RGB[i:i + 2], 16) for i in (1, 3, 5))


# -- the Win32 side, against a fake user32 ---------------------------------------------------------


class FakeUser32:
    """Records the calls, so the order can be asserted rather than hoped for.

    The Win32 entry points are **lambdas**, not methods. `apply_transparency_key` sets `restype` on
    them, and neither a bound method nor a function defined with `def` in a class body accepts
    attribute assignment - the fake then fails for a reason that has nothing to do with the code
    under test. A lambda object does.
    """

    def __init__(self, style: int = 0) -> None:
        self.style = style
        self.calls: list[str] = []
        self.layered_when_attributes_set: int | None = None
        # Named exactly as Win32 names them, so the fake reads like the thing it stands in for.
        self.GetWindowLongPtrW = lambda *_: self.style
        self.SetWindowLongPtrW = lambda _hwnd, _index, value: self._set(value)
        self.SetLayeredWindowAttributes = lambda _h, k, a, f: self._attributes(k, a, f)

    def _set(self, value):
        self.calls.append("SetWindowLongPtrW")
        self.style = value
        return value

    def _attributes(self, key, alpha, flags):
        self.calls.append("SetLayeredWindowAttributes")
        self.key, self.alpha, self.flags = key.value, alpha, flags
        # `SetLayeredWindowAttributes` fails on a window that is not layered, so the style has to
        # have been set by now. This records the order rather than trusting the comment.
        self.layered_when_attributes_set = self.style & orb_window.WS_EX_LAYERED
        return 1


@pytest.fixture
def fake_user32(monkeypatch) -> FakeUser32:
    """Install one fake and hand back that same object - the call order is the assertion."""
    fake = FakeUser32()
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=fake), raising=False)
    monkeypatch.setattr(orb_window.sys, "platform", "win32")
    return fake


def test_the_layered_bit_is_set_before_the_key(fake_user32):
    assert orb_window.apply_transparency_key(1234) is True
    assert fake_user32.calls == ["SetWindowLongPtrW", "SetLayeredWindowAttributes"]
    assert fake_user32.layered_when_attributes_set, "the key was set on a window that was not layered"


def test_the_key_is_the_configured_colour_and_alpha_is_left_alone(fake_user32):
    orb_window.apply_transparency_key(1)
    assert fake_user32.key == orb_window.TRANSPARENCY_KEY_COLORREF
    assert fake_user32.flags == orb_window.LWA_COLORKEY
    # A global alpha would fade the orb itself, which is the opposite of what is wanted.
    assert not fake_user32.flags & 0x2


def test_an_existing_style_is_preserved(monkeypatch):
    """The window is already topmost and non-activating; setting the style must not drop those."""
    existing = 0x08050008  # NOACTIVATE | APPWINDOW | CONTROLPARENT | TOPMOST
    fake = FakeUser32(style=existing)
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=fake), raising=False)
    monkeypatch.setattr(orb_window.sys, "platform", "win32")
    orb_window.apply_transparency_key(1)
    assert fake.style & existing == existing
    assert fake.style & orb_window.WS_EX_LAYERED


def test_a_failure_reports_false_rather_than_raising(monkeypatch):
    """An orb without transparency is usable; an assistant that will not start is not."""
    monkeypatch.setattr(orb_window.sys, "platform", "win32")

    def explode(*_args, **_kwargs):
        raise OSError("no such API")

    class Exploding:
        GetWindowLongPtrW = staticmethod(explode)

    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=Exploding()), raising=False)
    assert orb_window.apply_transparency_key(1) is False


def test_a_zero_handle_is_refused():
    assert orb_window.apply_transparency_key(0) is False


def test_apply_key_uses_the_native_window_handle():
    """The handle lives on pywebview's own native form, not on the wrapper."""
    fake_window = SimpleNamespace(native=SimpleNamespace(Handle=SimpleNamespace(ToInt32=lambda: 4242)))
    orb = orb_window.OrbWindow()
    orb.window = fake_window
    orb.available = True

    seen: list[int] = []
    original = orb_window.apply_transparency_key
    try:
        orb_window.apply_transparency_key = lambda hwnd: seen.append(hwnd) or True
        assert orb.apply_key() is True
    finally:
        orb_window.apply_transparency_key = original
    assert seen == [4242]


def test_apply_key_is_safe_before_the_window_exists():
    orb = orb_window.OrbWindow()
    assert orb.apply_key() is False
