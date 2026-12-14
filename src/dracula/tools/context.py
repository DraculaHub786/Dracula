"""Runtime hooks the core gives to tools (set once by the gateway at start-up)."""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any

from ..config import DEFAULT_SETTINGS


def default_settings() -> dict[str, Any]:
    return copy.deepcopy(DEFAULT_SETTINGS)


_settings: Callable[[], dict[str, Any]] = default_settings

# The browser bridge (T5.2). `None` until the Hub starts it, and again after it stops - which is
# exactly the meaning the tools need: no bridge and "no browser connected" are the same situation,
# and saying so is more honest than a placeholder answering every call with "not implemented".
_browser_bridge: Any = None


def bind_settings(provider: Callable[[], dict[str, Any]]) -> None:
    global _settings
    _settings = provider


def settings() -> dict[str, Any]:
    return _settings()


def set_browser_bridge(bridge: Any) -> None:
    """Bind or clear the bridge. Called by the Hub's start-up and shutdown, and by nothing else."""
    global _browser_bridge
    _browser_bridge = bridge


def browser_bridge() -> Any:
    """The live bridge, or None when the core is not running one.

    Deliberately not an error. Every browser tool has a sentence for "no browser is connected", and
    a tool called before the Hub finishes starting is in exactly that state.
    """
    return _browser_bridge
