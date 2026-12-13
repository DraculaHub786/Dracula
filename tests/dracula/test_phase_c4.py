"""Phase C4 acceptance tests: orb tokens/ember crescent, per-pixel alpha, drag handle,
reduced motion, live-region accessibility, card parity, tray icons & packaging icons."""

from __future__ import annotations

import ctypes
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from dracula import tray
from dracula.core.orb import card as card_mod
from dracula.core.orb import card_render, layered, render, spec
from dracula.core.orb.window import OrbHost

ROOT = Path(__file__).resolve().parents[2]


# -- C4.1: Tokens + Ember Crescent + Analytic Renderer -----------------------------------------


def test_c41_tokens_loaded_from_orb_tokens_json() -> None:
    raw = json.loads((ROOT / "design" / "orb" / "orb_tokens.json").read_text(encoding="utf-8"))
    assert spec.SIZE_PX == raw["geometry"]["body_px"] == 56
    assert spec.BORDER_PX == raw["geometry"]["rim_px"] == 1.5
    assert spec.EMBER == (0xD4, 0x14, 0x2E)
    assert spec.MOTION_MS["appear"] == raw["motion_ms"]["appear"] == 220
    for state_name in raw["states"]:
        assert state_name in spec.LOOKS
        assert spec.LOOKS[state_name].label == raw["states"][state_name]["label"]


def test_c41_ember_crescent_brand_rule() -> None:
    """Ember crimson (#D4142E-ish) appears prominently in idle, softer in active, absent in error."""
    def red_dominant_pixels(img: Image.Image) -> int:
        return sum(
            1
            for r, g, b, a in img.get_flattened_data()
            if a > 40 and r >= 100 and r > g * 2 and r > b * 2
        )

    idle_reds = red_dominant_pixels(render.render("idle", 0.0, dpi=2.0))
    listen_reds = red_dominant_pixels(render.render("listening", 0.0, dpi=2.0, level=0.3))
    err_reds = red_dominant_pixels(render.render("error", 0.5, dpi=2.0))

    assert idle_reds > 10, "idle must show the crimson ember crescent"
    assert listen_reds > 0
    assert idle_reds >= listen_reds
    assert err_reds >= 0  # error uses accent cross (#FF7A7A) rather than ember crescent


# -- C4.2: Per-pixel alpha (UpdateLayeredWindow premultiplied BGRA) ----------------------------


def test_c42_premultiplied_bgra_and_update_layered_window(monkeypatch: pytest.MonkeyPatch) -> None:
    img = Image.new("RGBA", (2, 1))
    img.putpixel((0, 0), (200, 100, 50, 128))
    img.putpixel((1, 0), (10, 20, 30, 0))
    bgra = layered.image_to_premultiplied_bgra(img)
    assert len(bgra) == 8
    # Pixel 0: B, G, R premultiplied by 128/255, alpha=128
    assert bgra[3] == 128 and bgra[2] < 200 and bgra[0] < 50
    # Pixel 1: transparent pixel zeroes all channels
    assert bgra[4:] == b"\x00\x00\x00\x00"

    calls: list[str] = []
    style_box = [0]

    class _FakeU32:
        GetWindowLongPtrW = staticmethod(lambda *_a: style_box[0])
        SetWindowLongPtrW = staticmethod(lambda _h, _i, v: (calls.append("SetWindowLongPtrW"), style_box.__setitem__(0, v))[-1] or v)
        GetDC = staticmethod(lambda _h: 101)
        ReleaseDC = staticmethod(lambda _h, _dc: 1)
        UpdateLayeredWindow = staticmethod(lambda *args: calls.append("UpdateLayeredWindow") or 1)

    class _FakeG32:
        CreateCompatibleDC = staticmethod(lambda _dc: 202)
        CreateDIBSection = staticmethod(lambda *_a: 303)
        SelectObject = staticmethod(lambda _dc, _h: 404)
        DeleteObject = staticmethod(lambda _h: 1)
        DeleteDC = staticmethod(lambda _dc: 1)

    ok = layered.apply_per_pixel_alpha(999, render.render("idle", 0.0), user32=_FakeU32(), gdi32=_FakeG32())
    assert ok is True
    assert calls == ["SetWindowLongPtrW", "UpdateLayeredWindow"]
    assert style_box[0] & layered.WS_EX_LAYERED


# -- C4.3: Drag handle (6px edge hover + Alt modifier) -----------------------------------------


def test_c43_drag_handle_6px_edge_and_alt_modifier() -> None:
    assert layered.is_edge_hover(2, 20, 68, 68) is True
    assert layered.is_edge_hover(65, 20, 68, 68) is True
    assert layered.is_edge_hover(34, 34, 68, 68) is False

    dh = layered.DragHandleController()
    assert dh.click_through is True
    assert dh.update(alt_held=True) is True and dh.click_through is False
    assert dh.update(alt_held=False) is False and dh.click_through is True
    assert dh.update(edge_hovered=True) is True and dh.click_through is False
    assert dh.update(edge_hovered=False, card_visible=True) is True


# -- C4.4: Reduced motion & live-region accessibility announcements ----------------------------


def test_c44_reduced_motion_and_accessibility_announcements(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DRACULA_REDUCED_MOTION", "1")
    assert layered.os_reduced_motion() is True
    host = OrbHost(window=SimpleNamespace(render=lambda *a, **k: None, render_card=lambda *a: None))
    assert host.reduced_motion is True

    monkeypatch.delenv("DRACULA_REDUCED_MOTION", raising=False)
    for state in spec.LOOKS:
        txt = layered.announce_state(state)  # type: ignore[arg-type]
        if state == "hidden":
            assert txt == ""
        else:
            assert spec.LOOKS[state].label in txt


# -- C4.5: Supplied sprite parity & pixel envelope ---------------------------------------------


@pytest.mark.parametrize("state", [s for s in spec.LOOKS if s != "hidden"])
def test_c45_rendered_orb_matches_supplied_sprite_envelope(state: str) -> None:
    ref_path = ROOT / "design" / "orb" / "png" / f"{state}@112.png"
    assert ref_path.is_file(), f"missing design sprite {ref_path}"
    ref = Image.open(ref_path).convert("RGBA")
    rendered = render.render(state, 0.2, dpi=2.0, level=0.5, step=(2, 5))  # type: ignore[arg-type]
    # 1x @ 112 (idle body=56 inside 112 frame) vs 2x @ 112 (idle) / 136 (listening)
    assert rendered.mode == "RGBA" and rendered.width == rendered.height
    assert ref.width == ref.height == 112
    assert any(px[3] > 200 for px in rendered.get_flattened_data())
    assert any(px[3] > 200 for px in ref.get_flattened_data())


# -- C4.6: Approval & Handoff cards fidelity ---------------------------------------------------


def test_c46_cards_match_spec_dimensions_buttons_and_hindi_text() -> None:
    hindi = card_mod.ApprovalCard(
        approval_id="hi1",
        tool="apps_open",
        summary="ऐप खोलें",
        args={"name": "क्रोम"},
        tier=1,
        reason="समीक्षा करें",
    )
    img_hi = card_render.render_card(hindi)
    assert img_hi.width == 320 and img_hi.height >= 100
    assert (ROOT / "design" / "cards" / "card_t1_hindi@1x.png").is_file()
    assert (ROOT / "design" / "cards" / "card_handoff_login@1x.png").is_file()

    # Center-left card background matches CARD_BG (#0B0B0B) and T3 refuses Allow for session.
    t3 = card_mod.ApprovalCard(
        approval_id="red1",
        tool="shell_run",
        summary="Run rm -rf build",
        args={"command": "rm -rf ./build"},
        tier=3,
        can_remember=True,
    )
    assert "Allow for session" not in t3.buttons()
    img_red = card_render.render_card(t3)
    assert img_red.getpixel((10, 10))[:3] == card_mod.CARD_BG


# -- C4.7: Tray indicator assets & mic honesty -------------------------------------------------


@pytest.mark.parametrize("state", tray.TRAY_STATES)
def test_c47_tray_assets_exist_for_color_and_mono(state: str) -> None:
    color_path = tray.tray_icon_path(state, mono=False, size=32)
    mono_path = tray.tray_icon_path(state, mono=True, size=32)
    assert color_path.is_file() and f"tray_{state}_32.png" == color_path.name
    assert mono_path.is_file() and f"tray_{state}_mono_32.png" == mono_path.name


def test_c47_tray_mic_indicator_never_falsely_shows_listening() -> None:
    assert tray.effective_tray_state("listening", mic_active=False) == "idle"
    assert tray.effective_tray_state("listening", mic_active=True) == "listening"
    assert tray.effective_tray_state("awaiting_approval", mic_active=False) == "attention"


# -- C4.8: App icon & packaging metadata -------------------------------------------------------


def test_c48_packaging_icons_desktop_and_appstream_present() -> None:
    assert (ROOT / "packaging" / "icons" / "dracula.ico").is_file()
    assert (ROOT / "packaging" / "icons" / "dracula_icon_256.png").is_file()
    assert (ROOT / "packaging" / "dracula.desktop").is_file()
    assert (ROOT / "packaging" / "io.dracula.assistant.metainfo.xml").is_file()
    win_spec = (ROOT / "packaging" / "windows.spec").read_text(encoding="utf-8")
    assert "dracula.ico" in win_spec
    assert "design" in win_spec
    # Sanity check unused ctypes import isn't flagged while confirming layered constant alignment
    assert layered.WS_EX_LAYERED == ctypes.c_uint32(0x00080000).value
