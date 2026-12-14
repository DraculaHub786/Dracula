"""Shared pytest isolation fixtures (R1.5)."""

from __future__ import annotations

import pytest

from dracula.tools import context as tool_context
from dracula.tools import timer_tools


@pytest.fixture(autouse=True)
def _isolate_global_tool_context():
    """Prevent leaked Hub/Store closures in `tools.context` across randomized test order."""
    prev_settings = tool_context._settings
    prev_bridge = tool_context._browser_bridge
    prev_hub = getattr(tool_context, "_hub", None)
    try:
        yield
    finally:
        tool_context.bind_settings(prev_settings)
        tool_context.set_browser_bridge(prev_bridge)
        tool_context._hub = prev_hub  # type: ignore[attr-defined]
        if timer_tools._fallback_manager is not None:
            timer_tools._fallback_manager.close()
            timer_tools._fallback_manager = None
