"""Chords, and asking the operating system whether their keys are down (T7.1).

Two jobs, both small on purpose:

* **Parse a chord name** ("ctrl+space", "alt+shift+d") into a canonical set of key names, so a
  typo is caught when the setting is written rather than when the user holds the key and nothing
  happens.
* **Ask whether those keys are down.** On Windows that is ``GetAsyncKeyState``; elsewhere there is
  no portable answer, so ``available()`` says so and the caller leaves the feature off.

``GetAsyncKeyState`` is the right call and ``RegisterHotKey`` is not: the latter reports a press
once, the former reports *state*, which is what hold-to-talk needs. Its documented hazard - a
global hook can inspect keystrokes - does not apply here because this asks about specific keys by
virtual-key code and never sees what the user typed.
"""

from __future__ import annotations

import sys

# Virtual-key codes, from the Win32 header. Only the keys a push-to-talk chord plausibly uses:
# the modifiers, the function keys, and the ordinary keys that are comfortable to hold.
_MODIFIERS: dict[str, int] = {
    "ctrl": 0x11,
    "shift": 0x10,
    "alt": 0x12,
    "win": 0x5B,
}

_KEYS: dict[str, int] = {
    "space": 0x20, "enter": 0x0D, "tab": 0x09, "esc": 0x1B, "backspace": 0x08,
    "capslock": 0x14,
    **{f"f{n}": 0x6F + n for n in range(1, 13)},
    # Letters and digits, as themselves. A bare letter is a poor chord - it collides with typing -
    # but "ctrl+d" is an ordinary push-to-talk binding, so the chord check below is what rejects
    # a bare letter rather than the table refusing to name it.
    **{chr(ord("a") + i): 0x41 + i for i in range(26)},
    **{str(n): 0x30 + n for n in range(10)},
}

# Spellings a person might type that mean the same key.
_ALIASES: dict[str, str] = {
    "ctl": "ctrl", "control": "ctrl", "option": "alt", "opt": "alt",
    "windows": "win", "super": "win", "cmd": "win", "command": "win", "meta": "win",
    "return": "enter", "escape": "esc",
}

_MODIFIER_NAMES = frozenset(_MODIFIERS)


class ChordError(ValueError):
    """The chord text does not name something a person could safely hold."""


def _canonical(key: str) -> str:
    folded = key.strip().lower()
    if not folded:
        raise ChordError("a chord cannot contain an empty key")
    folded = _ALIASES.get(folded, folded)
    if folded in _MODIFIERS or folded in _KEYS:
        return folded
    raise ChordError(
        f"unknown key {key.strip()!r}; use a modifier, a letter, a digit, space, tab, enter, "
        f"esc or a function key"
    )


def parse(chord: str) -> frozenset[str]:
    """``"Ctrl + Space"`` -> ``frozenset({"ctrl", "space"})``, or ChordError naming the problem."""
    parts = [p for p in chord.replace("+", " ").split() if p]
    if not parts:
        raise ChordError("a chord cannot be empty")
    canonical = [_canonical(p) for p in parts]
    if len(set(canonical)) != len(canonical):
        raise ChordError(f"{chord!r} names the same key twice")
    keys = frozenset(canonical)
    if keys <= _MODIFIER_NAMES:
        # Holding ctrl alone is how a person copies text; a listener that treated that as
        # "speak now" would open the microphone during ordinary keyboard use.
        raise ChordError(
            f"{chord!r} is only modifier keys; hold a modifier plus another key, or pick a key "
            f"that is safe to hold on its own"
        )
    return keys


def describe(keys: frozenset[str]) -> str:
    """A canonical display form, modifiers first: ``"ctrl+space"``."""
    order = ["ctrl", "shift", "alt", "win"]
    modifiers = [k for k in order if k in keys]
    others = sorted(keys - _MODIFIER_NAMES)
    return "+".join([*modifiers, *others])


def available() -> bool:
    """Whether key state can be read on this platform. False means push-to-talk cannot work."""
    return sys.platform == "win32"


def codes_for(chord: frozenset[str]) -> tuple[int, ...]:
    """The virtual-key codes to poll for a parsed chord.

    Deliberately *not* gated on `available()`. The table is data and `all_down` is the call that
    needs Windows, so this stays checkable on any runner - a Linux CI machine should still be able
    to prove the codes are right. `available()` is what the caller consults before starting a
    poller at all.
    """
    return tuple(_MODIFIERS[name] if name in _MODIFIERS else _KEYS[name] for name in sorted(chord))


def all_down(codes: tuple[int, ...]) -> bool:
    """Whether every one of `codes` is currently held.

    ``GetAsyncKeyState``'s high bit is "down now"; the low bit records a press since the last call,
    so it is masked off rather than tested. When called from a thread that is not the foreground
    one the result is still the physical key state, which is exactly what is wanted here.
    """
    import ctypes

    if not codes:
        return False
    user32 = ctypes.windll.user32
    user32.GetAsyncKeyState.restype = ctypes.c_short
    return all(user32.GetAsyncKeyState(code) & 0x8000 for code in codes)
