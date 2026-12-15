"""Fast-path intent matcher: skip the LLM for simple, unambiguous commands (FR-A7).

Every pattern must name a tool that is both **registered** and **offered to the model**
(`tools.registry.OFFERED`). The inherited table broke that rule: `app_launch`,
`system_lock` and `system_sleep` do not exist, and `shell_run` is Restricted, so those
patterns silently fell through to the model after a wasted lookup. A test now enforces
the rule so it cannot drift again.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Match:
    tool: str
    args: dict[str, Any]
    spoken: str


_PATTERNS: list[tuple[re.Pattern[str], str, dict[str, Any] | None, str]] = []


def _p(pattern: str, tool: str, args: dict[str, Any] | None, spoken: str) -> None:
    _PATTERNS.append((re.compile(pattern, re.IGNORECASE), tool, args, spoken))


# Volume
_p(r"^(?:set\s+)?volume\s+(?:to\s+)?(\d{1,3})(?:\s*%)?$", "volume_set",
   None, "Setting volume to {0}%.")
_p(r"^(?:turn\s+)?(?:volume\s+)?(?:up|louder)(?:\s+(\d{1,3}))?$", "volume_set",
   None, "Turning volume up.")
_p(r"^(?:turn\s+)?(?:volume\s+)?(?:down|quieter|softer)(?:\s+(\d{1,3}))?$", "volume_set",
   None, "Turning volume down.")
_p(r"^mute$", "volume_set", {"mute": True}, "Muted.")
_p(r"^unmute$", "volume_set", {"mute": False}, "Unmuted.")

# Media playback
_p(r"^(?:play|resume|unpause)$", "media_control", {"action": "play_pause"}, "Playing.")
_p(r"^pause$", "media_control", {"action": "play_pause"}, "Paused.")
_p(r"^(?:next\s+(?:track|song)|skip)$", "media_control", {"action": "next"}, "Skipping to next track.")
_p(r"^(?:prev(?:ious)?\s+(?:track|song)|go\s+back)$", "media_control", {"action": "previous"}, "Previous track.")
_p(r"^stop\s+(?:music|playback|playing)$", "media_control", {"action": "stop"}, "Stopped playback.")

# Weather, timers, stopwatch and screenshots are deliberately NOT matched here yet.
# Their tools are registered but not in the allowlist: Appendix A leaves the domain
# modules in "review before enabling, one module at a time", so a matched call could
# never resolve. Matching them produced a silent model turn. Each pattern returns the
# moment its module is reviewed into `OFFERED`.

# Time. This used shell_run, which is Restricted and so never resolvable without a
# contract grant; system_status already reports local time and needs no privilege.
_p(r"^what(?:'s| is) the time\??$", "system_status", {}, "Checking the time.")
_p(r"^what time is it\??$", "system_status", {}, "Checking the time.")

# Power. power_lock exists and is offered. There is no sleep tool in the allowlist,
# so a sleep request goes to the model rather than being matched here.
_p(r"^(?:lock|lock\s+(?:the\s+)?(?:pc|computer|screen))$", "power_lock", {}, "Locking the screen.")

# Apps. apps_open is the real name and its argument is `name`. Skip compound "open X and do Y" requests.
_p(r"^open\s+((?:(?!\s+(?:and|then)\s+).)+)$", "apps_open", None, "Opening {0}.")
_p(r"^(?:launch|start|run)\s+((?:(?!\s+(?:and|then)\s+).)+)$", "apps_open", None, "Launching {0}.")
_p(r"^close\s+((?:(?!\s+(?:and|then)\s+).)+)$", "window_close", None, "Closing {0}.")

# Clipboard
_p(r"^(?:what(?:'s| is) (?:in|on) (?:my )?clipboard|show clipboard|paste)$",
   "clipboard_read", {}, "Reading clipboard.")


def _build_args(pattern_args: dict[str, Any] | None, tool: str, groups: tuple[str, ...]) -> dict[str, Any]:
    if pattern_args is not None and not groups:
        return dict(pattern_args)

    if tool == "volume_set":
        if groups and groups[0]:
            val = int(groups[0])
            return {"percent": min(val, 100)}
        if pattern_args and "mute" in pattern_args:
            return dict(pattern_args)
        return {"change": 10} if "up" in str(groups) else {"change": -10}

    if tool == "apps_open" and groups and groups[0]:
        return {"name": groups[0].strip()}

    # window_close takes `title_contains`; the old `title` key failed validation.
    if tool == "window_close" and groups and groups[0]:
        return {"title_contains": groups[0].strip()}

    return dict(pattern_args) if pattern_args else {}


def _build_spoken(template: str, groups: tuple[str, ...]) -> str:
    try:
        return template.format(*groups) if groups else template
    except (IndexError, KeyError):
        return template


def match(text: str) -> Match | None:
    text = text.strip()
    if not text or len(text) > 200:
        return None
    for pattern, tool_name, args_template, spoken_template in _PATTERNS:
        m = pattern.match(text)
        if m:
            groups = m.groups()
            args = _build_args(args_template, tool_name, groups)
            spoken = _build_spoken(spoken_template, groups)
            log.debug("fast-path matched %r -> %s(%s)", text, tool_name, args)
            return Match(tool=tool_name, args=args, spoken=spoken)
    return None
