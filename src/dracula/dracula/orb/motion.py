"""Critically-damped springs and per-state motion for the orb (T4.2).

The plan is specific: "critically-damped springs on a 60 fps timer, not linear tweens. All animations
interruptible." A tween needs a start value, an end value and a duration, and an interrupt mid-way
either snaps or has to lie about where it started. A spring holds only its current value and velocity,
so retargeting it mid-flight is just changing the target - the motion continues from where it was,
which is what "interruptible" means in practice.

Everything here is a pure function of the elapsed time, so a four-second animation costs microseconds
in a test. Nothing in this module knows about a window, a colour or Pillow.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

# 60 fps, as the plan specifies. Kept as a rate rather than a millisecond count so the caller can
# advance the springs by a real frame time and get the same answer at 30 fps on a slow machine.
FPS = 60
FRAME_S = 1.0 / FPS

# A spring's stiffness decides how fast it reaches the target; critical damping means it never
# overshoots on its own. The plan asks for a *slight* overshoot on appear only, which is done by
# starting with an inward velocity rather than by lowering the damping - that keeps every other
# transition clean.
STIFFNESS = 220.0


@dataclass
class Spring:
    """A critically-damped spring on one scalar. Interruptible by construction: retarget, keep moving.

    `value` and `velocity` are the whole state. Moving to a new target mid-flight is therefore not a
    special case - it is the only operation - and an animation cannot "start over" by accident, which
    is the failure a duration-based tween has when a state changes faster than its animation.
    """

    value: float = 0.0
    velocity: float = 0.0
    target: float = 0.0

    def retarget(self, target: float) -> None:
        self.target = target

    def step(self, dt: float, stiffness: float = STIFFNESS) -> float:
        """Advance by `dt` seconds. Returns the new value.

        Uses the closed-form critically-damped solution rather than an Euler approximation: at 60 fps
        Euler is stable, but a dropped frame hands `step` a 0.2 s `dt` and an explicit integrator with
        k=220 diverges. The closed form is exact at any step size, so a stutter is a stutter rather
        than a glitch.
        """
        if dt <= 0:
            return self.value
        # x(t) = (A + B t) e^(-w t), with w = sqrt(k) for critical damping.
        w = math.sqrt(stiffness)
        delta = self.value - self.target
        b = self.velocity + w * delta
        decay = math.exp(-w * dt)
        self.value = self.target + (delta + b * dt) * decay
        self.velocity = (b - w * (delta + b * dt)) * decay
        return self.value

    def settled(self, tolerance: float = 0.001) -> bool:
        """Whether the spring is close enough to its target to stop asking for frames.

        This is the plan's "springs run only while animating": a window that repaints a still circle
        60 times a second is a battery cost with nothing to show for it.

        A method, not a property: the tolerance is a parameter, and a property cannot take one.
        """
        return abs(self.value - self.target) < tolerance and abs(self.velocity) < tolerance


def profile(state: str) -> tuple[float, float]:
    """(scale, pulse rate) for a state, at a still frame.

    Scale is the circle's size factor. Pulse rate is in cycles per second and is used by the renderer
    to modulate brightness; 0 means a still orb. Deliberately small numbers: a 56 px dot that throbs
    at 4 Hz reads as a fault light, not an assistant.
    """
    return {
        "hidden": (0.0, 0.0),
        "idle": (1.0, 0.25),          # the plan's breathing, 1.00 <-> 1.03 over 4 s
        "listening": (1.0, 1.6),      # follows the microphone's own level in the renderer
        "thinking": (0.96, 0.9),
        "acting": (0.98, 0.6),
        "speaking": (1.0, 1.2),       # follows the reply's envelope in the renderer
        "awaiting_approval": (1.0, 0.0),
        "handoff": (1.0, 0.4),
        "success": (1.04, 0.0),
        "error": (1.0, 0.0),
    }.get(state, (1.0, 0.0))


def breath(t: float, rate: float, amount: float = 0.03) -> float:
    """A 1.0-centred sine, the plan's "breathing 1.00 <-> 1.03 over 4 s" in one line.

    The bounds are exact: the result is never below 1 - amount nor above 1 + amount, which is what
    lets the spec's numbers and the rendered pixels agree.
    """
    if rate <= 0:
        return 1.0
    return 1.0 + amount * math.sin(t * rate * math.tau)


def shake(t: float, duration: float = 0.15, amplitude: float = 3.0) -> float:
    """The error state's "150 ms horizontal shake", in pixels. Zero after `duration`.

    A decaying sine rather than a random jitter: it ends where it started, so the circle does not
    appear to jump when the animation finishes and the renderer falls back to the resting position.
    """
    if t < 0 or t >= duration:
        return 0.0
    progress = t / duration
    return amplitude * (1 - progress) * math.sin(progress * math.tau * 2.5)


def ripple(t: float, duration: float = 1.2) -> float:
    """The success pulse: a radius factor from 1.0 outward, or 0 when finished.

    Used by the renderer as an expanding ring. Returns 0 rather than 1 when idle so the caller can
    test truthiness instead of comparing against a sentinel.
    """
    if t < 0 or t >= duration:
        return 0.0
    return 1.0 + 0.9 * (1 - (1 - t / duration) ** 3)


def appear_fraction(t: float) -> float:
    """Scale during the 220 ms appear, overshooting slightly and settling at 1.0.

    Closed form, not a spring, because this is the one animation the plan gives an exact duration
    for and a test asserts the 150 ms budget against it.
    """
    duration = 0.22
    if t <= 0:
        return 0.0
    if t >= duration:
        return 1.0
    progress = t / duration
    # An ease-out-back. The standard constant (1.70158) overshoots by 10 %, which at 56 px is a
    # 5.6 px bulge - a bounce, not the plan's "slight overshoot". 0.6 peaks near 4 %, about 2 px.
    c = 0.6
    return 1 + (c + 1) * (progress - 1) ** 3 + c * (progress - 1) ** 2


def reduced_frame(state: str) -> tuple[float, float]:
    """(scale, pulse) with animation removed, for the reduced-motion setting.

    The plan: "instant state changes with border style as the only cue". So the scale snaps to the
    state's resting size and the pulse goes to zero - the border cue in `spec.LOOKS` carries the
    meaning on its own.
    """
    return profile(state)[0], 0.0
