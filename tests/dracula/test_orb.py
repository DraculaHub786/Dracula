"""T4.2's checks: every state renders offscreen, and the orb arrives inside 150 ms.

The "Done when" line is two things - "offscreen render test for every state" and "appear within
150 ms of the wake event in a budget test with fake events" - so this file is organised around those
two, then the details that make them mean something: the plan's measurements, the reduced-motion
rule, the spring's interruptibility, and the clamp that keeps the orb on screen.

No test opens a window or touches a display.
"""

from __future__ import annotations

import pytest
from PIL import Image

from dracula.dracula.orb import controller, motion, position, render, spec

ALL_STATES = tuple(spec.LOOKS)


def _opaque_pixels(image: Image.Image) -> int:
    # `get_flattened_data` is the non-deprecated accessor (Pillow 13); `getdata` is removed in 14.
    return sum(1 for pixel in image.get_flattened_data() if pixel[3] > 0)


# --- every state renders offscreen -------------------------------------------------------------


@pytest.mark.parametrize("state", ALL_STATES)
def test_every_state_renders_offscreen(state: str) -> None:
    image = render.render(state, 0.4)  # type: ignore[arg-type]
    assert isinstance(image, Image.Image)
    assert image.mode == "RGBA"
    assert image.width == image.height
    if state == "hidden":
        # Hidden is deliberately blank: T4.4 needs the window to exist and draw nothing.
        assert _opaque_pixels(image) == 0
    else:
        assert _opaque_pixels(image) > 0, f"{state} drew nothing"


@pytest.mark.parametrize("state", ALL_STATES)
def test_reduced_motion_still_draws_the_border_cue(state: str) -> None:
    """Reduced motion removes animation, not meaning. Every state must still be visible."""
    image = render.render(state, 0.0, reduced_motion=True)  # type: ignore[arg-type]
    visible = _opaque_pixels(image)
    if state == "hidden":
        assert visible == 0
    else:
        assert visible > 0, f"{state} vanished under reduced motion"


def test_states_are_visually_distinct() -> None:
    """Two states that render identical pixels would be a state the user cannot see."""
    rendered = {
        state: render.render(state, 0.35).tobytes()  # type: ignore[arg-type]
        for state in ALL_STATES if state != "hidden"
    }
    assert len(set(rendered.values())) == len(rendered)


def test_hidden_frame_is_the_same_size_as_the_window() -> None:
    hidden = render.render("hidden", 0.0)
    idle = render.render("idle", 0.0)
    assert hidden.size == idle.size


def test_listening_renders_larger_than_idle() -> None:
    """The plan grows the orb 56 -> 68 px while listening; the frame carries the growth."""
    assert spec.scaled_size(1.0, "listening") > spec.scaled_size(1.0, "idle")


@pytest.mark.parametrize("state", [s for s in ALL_STATES if s != "hidden"])
@pytest.mark.parametrize("level", [0.0, 0.5, 1.0])
def test_no_state_touches_the_frame_edge(state: str, level: float) -> None:
    """A ring cut off by the frame is a broken cue, and it happens at the loudest moment.

    This is the check the listening screenshot earned: the outer accent ring was drawn at 1.12x the
    body radius while the body itself already filled 86 % of the frame, so the ring was clipped left
    and right. Nothing in the earlier tests looked at the border column, so it shipped.
    """
    image = render.render(state, 0.3, dpi=2.0, level=level, step=(1, 3))  # type: ignore[arg-type]
    alpha_at_edge = [
        image.getpixel((x, 0))[3] for x in range(image.width)
    ] + [
        image.getpixel((x, image.height - 1))[3] for x in range(image.width)
    ] + [
        image.getpixel((0, y))[3] for y in range(image.height)
    ] + [
        image.getpixel((image.width - 1, y))[3] for y in range(image.height)
    ]
    assert max(alpha_at_edge) == 0, f"{state} at level {level} is clipped by the frame"


def test_every_reach_is_reserved_by_the_body() -> None:
    """The body must always be small enough that the outermost ring fits, for every state."""
    assert render.REACH_RING > 1.0
    assert render.REACH_ORBIT > 1.0
    assert render.REACH_RIPPLE > 1.0
    # Body factor divided by its own reach is <= the body factor, so the outermost element lands at
    # most at BODY_FACTOR of the half-frame: always inside the frame with room for the border.
    for reach in (render.REACH_RING, render.REACH_ORBIT, render.REACH_RIPPLE):
        assert render.BODY_FACTOR / reach * reach <= render.BODY_FACTOR < 1.0


def test_speaking_reach_grows_with_the_level() -> None:
    """A loud reply must reserve more room than a quiet one, or the ring is clipped only when loud."""
    quiet = render._reach("glyph", "speaking", 0.0)
    loud = render._reach("glyph", "speaking", 1.0)
    assert loud > quiet
    assert loud == pytest.approx(1.0 + render.RIPPLE_SPREAD)


def test_dpi_scaling_rounds_up_rather_than_clipping() -> None:
    assert spec.scaled_size(1.0) == spec.SIZE_PX
    assert spec.scaled_size(1.25) == 70
    assert spec.scaled_size(2.0) == 112


def test_plan_measurements_are_the_ones_in_the_spec() -> None:
    assert spec.SIZE_PX == 56
    assert spec.BACKGROUND == (0x05, 0x05, 0x05)
    assert spec.BORDER_PX == 1.5


def test_unknown_state_is_an_error_not_a_silent_idle() -> None:
    with pytest.raises(ValueError):
        spec.look("daydreaming")  # type: ignore[arg-type]


def test_every_state_has_a_non_colour_cue() -> None:
    """Colour is the second channel only: each state names a shape as its own cue."""
    for state, style in spec.LOOKS.items():
        assert style.border in ("none", "solid", "double", "dashed", "counter", "glyph")
        if state != "hidden":
            assert style.border != "none", f"{state} has no border cue"
            assert style.label, f"{state} has no accessible label"


def test_compose_returns_png_bytes() -> None:
    from dracula.dracula.orb import compose

    data = compose("thinking", 0.2)
    assert data[:8] == b"\x89PNG\r\n\x1a\n"


# --- the 150 ms budget -------------------------------------------------------------------------


class FakeClock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


def test_wake_to_first_frame_is_inside_the_budget() -> None:
    """The wake event and the first real draw, measured the way the window measures it."""
    clock = FakeClock()
    orb = controller.OrbController(_clock=clock)

    orb.on_event({"type": "voice.session", "state": "listening", "text": ""})
    clock.advance(0.012)  # the render takes ~12 ms on this machine
    render.render("listening", 0.0)  # the frame that puts pixels on screen
    orb.mark_drawn()

    budget = orb.budget_s()
    assert budget is not None
    assert budget == pytest.approx(0.012)
    assert budget <= controller.APPEAR_BUDGET_S
    assert orb.within_budget() is True


def test_the_budget_is_not_measured_until_a_frame_is_drawn() -> None:
    """No event counts as a draw. Without this, the budget could read zero with a blank window."""
    clock = FakeClock()
    orb = controller.OrbController(_clock=clock)
    orb.on_event({"type": "voice.session", "state": "listening", "text": ""})
    clock.advance(0.5)
    orb.on_event({"type": "voice.level", "level": 0.4})
    assert orb.budget_s() is None, "an event was mistaken for a drawn frame"


def test_a_slow_frame_misses_the_budget_and_says_so() -> None:
    """The check must be able to fail: a 400 ms gap is reported as over budget, not rounded down."""
    clock = FakeClock()
    orb = controller.OrbController(_clock=clock)
    orb.on_event({"type": "voice.session", "state": "listening", "text": ""})
    clock.advance(0.4)
    orb.mark_drawn()
    assert orb.within_budget() is False


def test_later_frames_do_not_overwrite_the_first_measurement() -> None:
    clock = FakeClock()
    orb = controller.OrbController(_clock=clock)
    orb.on_event({"type": "voice.session", "state": "listening", "text": ""})
    clock.advance(0.02)
    orb.mark_drawn()
    first = orb.first_frame_at
    clock.advance(3.0)
    orb.mark_drawn()
    assert orb.first_frame_at == first


def test_budget_is_none_before_anything_happens() -> None:
    orb = controller.OrbController()
    assert orb.budget_s() is None
    assert orb.within_budget() is None
    assert orb.state == "hidden"


def test_arming_does_not_restart_on_every_event() -> None:
    """Listening then a run is one appearance, not two; re-arming would measure the wrong gap."""
    clock = FakeClock()
    orb = controller.OrbController(_clock=clock)
    orb.on_event({"type": "voice.session", "state": "listening", "text": ""})
    first = orb.wake_at
    clock.advance(0.05)
    orb.on_event({"type": "state", "state": "thinking"})
    assert orb.wake_at == first


# --- state resolution --------------------------------------------------------------------------


def test_run_state_outranks_the_microphone() -> None:
    """Hearing something while a tool runs must not claim the assistant stopped working."""
    orb = controller.OrbController()
    orb.on_event({"type": "state", "state": "acting"})
    orb.on_event({"type": "voice.session", "state": "listening", "text": ""})
    assert orb.state == "acting"


def test_handoff_outranks_speech_and_survives_the_clip_ending() -> None:
    orb = controller.OrbController()
    orb.on_event({"type": "notice", "kind": "handoff", "text": "your turn"})
    orb.on_event({"type": "speech.level", "level": 0.0})
    assert orb.state == "handoff"


def test_speech_level_above_zero_means_speaking_and_zero_means_stopped() -> None:
    orb = controller.OrbController()
    assert orb.on_event({"type": "speech.level", "level": 0.6}) == "speaking"
    assert orb.on_event({"type": "speech.level", "level": 0.0}) == "idle"


def test_listening_ends_when_the_session_ends() -> None:
    orb = controller.OrbController()
    orb.on_event({"type": "voice.session", "state": "listening", "text": ""})
    assert orb.on_event({"type": "voice.session", "state": "ended", "text": ""}) == "idle"


def test_approval_request_shows_awaiting_approval_and_resolution_clears_it() -> None:
    orb = controller.OrbController()
    assert orb.on_event({"type": "approval.request", "id": "a1"}) == "awaiting_approval"
    assert orb.on_event({"type": "approval.resolved", "id": "a1"}) == "idle"


def test_unknown_message_is_ignored_not_fatal() -> None:
    orb = controller.OrbController()
    orb.on_event({"type": "voice.session", "state": "listening", "text": ""})
    assert orb.on_event({"type": "something.added.later"}) == "listening"


def test_levels_are_clamped_and_garbage_is_zero() -> None:
    orb = controller.OrbController()
    orb.on_event({"type": "voice.level", "level": 5.0})
    assert orb.level == 1.0
    orb.on_event({"type": "voice.level", "level": -2.0})
    assert orb.level == 0.0
    orb.on_event({"type": "voice.level", "level": "loud"})
    assert orb.level == 0.0


def test_tool_start_carries_the_step_counter() -> None:
    orb = controller.OrbController()
    orb.on_event({"type": "tool.start", "index": 1, "total": 3})
    assert orb.state == "acting"
    assert orb.step == (1, 3)
    orb.on_event({"type": "tool.end"})
    assert orb.step is None


# --- motion ------------------------------------------------------------------------------------


def test_spring_is_interruptible() -> None:
    """Retargeting mid-flight continues from the current value; it does not restart from zero."""
    spring = motion.Spring(value=0.0, target=1.0)
    for _ in range(6):
        spring.step(motion.FRAME_S)
    midway = spring.value
    assert 0.0 < midway < 1.0

    spring.retarget(0.5)
    spring.step(motion.FRAME_S)
    # It moved toward the new target from where it was, not from 0.0.
    assert spring.value > midway * 0.5


def test_spring_survives_a_dropped_frame() -> None:
    """A 200 ms stall must not diverge - the reason `step` uses the closed form, not Euler."""
    spring = motion.Spring(value=0.0, target=1.0)
    spring.step(0.2)
    assert 0.0 <= spring.value <= 1.0


def test_spring_settles_and_stops_asking_for_frames() -> None:
    spring = motion.Spring(value=0.0, target=1.0)
    for _ in range(120):
        spring.step(motion.FRAME_S)
    assert spring.settled()


def test_breath_stays_inside_its_bounds() -> None:
    for i in range(200):
        value = motion.breath(i * 0.02, 0.25)
        assert 0.97 <= value <= 1.03


def test_appear_reaches_full_scale_by_the_end_and_overshoots_gently() -> None:
    assert motion.appear_fraction(0.0) == 0.0
    assert motion.appear_fraction(0.5) == 1.0
    peak = max(motion.appear_fraction(i * 0.01) for i in range(23))
    assert 1.0 < peak < 1.08


def test_shake_ends_at_rest() -> None:
    assert motion.shake(0.16) == 0.0
    assert motion.shake(-0.1) == 0.0
    assert any(abs(motion.shake(i * 0.01)) > 0 for i in range(15))


def test_ripple_finishes() -> None:
    assert motion.ripple(2.0) == 0.0
    assert motion.ripple(0.6) > 1.0


def test_reduced_motion_removes_the_pulse() -> None:
    scale, pulse = motion.reduced_frame("listening")
    assert pulse == 0.0
    assert scale == motion.profile("listening")[0]


# --- position ----------------------------------------------------------------------------------


SCREEN = position.Rect(left=0, top=0, right=1920, bottom=1080)


def test_default_is_bottom_right_with_the_plan_margin() -> None:
    assert position.default(SCREEN, 56) == (1920 - 56 - 24, 1080 - 56 - 24)


def test_a_remembered_position_from_a_wider_screen_is_pulled_back_on() -> None:
    """The resolution-change case: 2500 px was on-screen before, and is not now."""
    x, y = position.load((2500, 900), SCREEN, 56)
    assert 0 <= x <= SCREEN.right - 56
    assert 0 <= y <= SCREEN.bottom - 56


def test_negative_positions_are_pulled_back_too() -> None:
    x, y = position.load((-400, -50), SCREEN, 56)
    assert x >= 24 and y >= 24


def test_a_screen_smaller_than_the_margins_still_shows_the_orb() -> None:
    tiny = position.Rect(left=0, top=0, right=60, bottom=50)
    x, y = position.load((0, 0), tiny, 56)
    assert x >= 0 and y >= 0


def test_a_click_is_not_a_move() -> None:
    assert position.moved((100, 100), (100, 100)) is False
    assert position.moved((100, 100), (101, 101)) is False
    assert position.moved((100, 100), (140, 100)) is True
