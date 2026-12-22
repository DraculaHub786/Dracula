"""T0.5 - the registry must expose only allowlisted tools.

The model sees the schemas this module returns, and the orchestrator resolves
every call through the same allowlist, so a tool that is not listed cannot be
offered to the model and cannot be executed even if the model names it.

Appendix A of the work order defines three groups:

  keep      - offered and callable now
  fallback  - offered and callable, but only as the documented separate-profile
              browser fallback
  restrict  - callable only when the Task Contract grants them explicitly, so
              they are NOT offered by default

Everything else is off by default, including the CDP Chrome tools, which cannot
reach the user's real Chrome profile.
"""

from __future__ import annotations

from dracula import tools

# Appendix A "Keep now" - 21 tools.
KEEP = frozenset({
    "system_status", "apps_search", "apps_open",
    "windows_list", "window_focus", "window_set_state", "window_close",
    "web_open",
    "clipboard_read", "clipboard_write",
    "power_lock",
    "volume_set", "media_control",
    "files_list", "files_search", "files_read", "files_open",
    "ui_snapshot", "ui_click", "ui_type", "ui_hotkey",
})

# T3.2 & T10.8 add reviewed tools after Appendix A. Keeping them separate preserves the Appendix A record verbatim.
ADDED_AFTER_APPENDIX_A = frozenset({
    "browser_launch_profile",
    "brightness_get",
    "clip_capture",
    "timer_set",
    "timer_list",
    "note_add",
    "note_list",
    "weather_get",
    "git_status",
    "web_search",
    "web_fetch", "terminal_run", "youtube_play_query",
    "timer_cancel",
    "reminder_set",
    "reminder_list",
    "reminder_cancel",
    "calendar_list",
    "calendar_create",
    "email_list",
    "email_read",
    "email_draft",
    "email_send",
})

# Upgrade: file management, screen reading and system control that existed but were unreachable.
# Every one has declared effects; the destructive ones are sensitive=True and always ask a person.
ADDED_BY_UPGRADE = frozenset({
    "files_mkdir", "files_move", "files_delete", "file_extract", "file_convert",
    "screen_capture", "screen_ocr", "process_list",
    "brightness_set", "open_settings", "memory_remember", "memory_recall", "stopwatch",
    "power_action", "wifi_toggle", "bluetooth_toggle",
})

# Appendix A "Keep as the separate-profile fallback only" - 8 tools.
BROWSER_FALLBACK = frozenset({
    "browser_open", "browser_snapshot", "browser_read", "browser_click",
    "browser_type", "browser_press", "browser_navigate", "browser_tabs",
})

# Appendix A "Restrict" - callable only under an explicit contract grant.
RESTRICTED = frozenset({"files_write", "shell_run", "process_kill"})

# Appendix A "Remove from the default set" - must never be offered.
REMOVED = frozenset({
    "chrome_run_js", "chrome_list_tabs", "chrome_navigate", "chrome_get_content",
    "chrome_screenshot", "chrome_click", "chrome_type",
})


def test_default_allowlist_is_exactly_keep_plus_browser_fallback():
    expected = KEEP | BROWSER_FALLBACK | ADDED_AFTER_APPENDIX_A | ADDED_BY_UPGRADE
    actual = tools.default_allowlist()
    print(f"\nallowlisted: {len(actual)} of {len(tools.REGISTRY)} registered")
    print(f"  keep      {len(KEEP)}")
    print(f"  fallback  {len(BROWSER_FALLBACK)}")
    print(f"  added by a later task {len(ADDED_AFTER_APPENDIX_A)}")
    print(f"  restricted, not offered {len(RESTRICTED)}")
    assert actual == expected


def test_every_allowlisted_name_exists_in_the_registry():
    missing = sorted((KEEP | BROWSER_FALLBACK | RESTRICTED | ADDED_AFTER_APPENDIX_A | ADDED_BY_UPGRADE)
                     - tools.REGISTRY.keys())
    assert not missing, f"allowlist names that are not registered: {missing}"


def test_exposed_schemas_equal_the_allowlist():
    exposed = {s["name"] for s in tools.schemas()}
    print(f"\nexposed to the model: {len(exposed)}")
    assert exposed == KEEP | BROWSER_FALLBACK | ADDED_AFTER_APPENDIX_A | ADDED_BY_UPGRADE


def test_browser_launch_profile_can_only_navigate():
    """T3.4 depends on this: the flagship utterance grants launch and navigate, and a click or
    type must then be refused. If this tool ever declared `click` or `type`, the gate would let
    the launch hand over more than the user asked for."""
    assert tools.effects_for("browser_launch_profile") == frozenset({"read", "navigate"})
    assert tools.resolve("browser_launch_profile") is not None


def test_chrome_run_js_is_not_exposed_and_cannot_be_resolved():
    assert "chrome_run_js" not in {s["name"] for s in tools.schemas()}
    assert tools.resolve("chrome_run_js") is None


def test_every_removed_chrome_tool_is_unreachable():
    for name in REMOVED:
        assert name not in {s["name"] for s in tools.schemas()}, name
        assert tools.resolve(name) is None, name


def test_restricted_tools_are_not_offered_by_default():
    exposed = {s["name"] for s in tools.schemas()}
    assert not (RESTRICTED & exposed)
    # They stay registered so a contract grant can reach them, but the default
    # resolver refuses them.
    for name in RESTRICTED:
        assert name in tools.REGISTRY, name
        assert tools.resolve(name) is None, name


def test_restricted_tools_are_offered_only_when_the_orchestrator_passes_them():
    names = {s["name"] for s in tools.schemas(extra=frozenset({"files_write", "process_kill"}))}
    assert {"files_write", "process_kill"} <= names
    assert "shell_run" not in names  # shell stays off unless settings["shell_enabled"]


def test_a_granted_restricted_tool_can_be_resolved():
    tool = tools.resolve("shell_run", granted=frozenset({"shell_run"}))
    assert tool is not None and tool.name == "shell_run"


def test_unlisted_tools_are_unreachable():
    allowed = tools.default_allowlist() | RESTRICTED
    unlisted = sorted(tools.REGISTRY.keys() - allowed)
    assert len(unlisted) > 100  # the tree really does register many more
    for name in unlisted[:20]:
        assert tools.resolve(name) is None, name
