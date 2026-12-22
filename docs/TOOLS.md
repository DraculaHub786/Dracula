# Dracula Tool Inventory & Safety Audit (Phase C7.8)

This document records every registered tool in `dracula.tools.REGISTRY` alongside its tier, declared effects, timeout, taint classification, post-execution verifier, and allowlist disposition.

## Summary

<!-- BEGIN GENERATED:TOOLS_SUMMARY -->
- **Total registered tools in `REGISTRY`:** 239 on Windows / 238 on Linux & macOS (`night_light_toggle` is Windows-only)
- **Default offered tools (`OFFERED`):** 68
- **Restricted tools (`RESTRICTED`, contract skill grant required):** 3
- **Explicitly excluded legacy Chrome CDP tools:** 7
- **Dormant / unoffered tools in `REGISTRY` (unresolvable at runtime):** 161 on Windows / 160 on Linux & macOS
<!-- END GENERATED:TOOLS_SUMMARY -->

## 1. Default Offered Tools (`OFFERED`)

| Tool | Tier | Sensitive | Taints | Timeout (s) | Effects | Verifier | Summary |
|---|---|---|---|---|---|---|---|
| `apps_open` | `T1` | `False` | `False` | `30` | `navigate, read` | `built-in/none` | Launch an installed application by name. |
| `apps_search` | `T0` | `False` | `False` | `30` | `read` | `built-in/none` | Find installed applications by name. |
| `brightness_get` | `T0` | `False` | `False` | `30` | `read` | `built-in/none` | Get current screen brightness level (0-100). |
| `browser_click` | `T2` | `False` | `False` | `30` | `click, navigate, read` | `built-in/none` | Click a link, button or other element from the latest browser_snapshot. |
| `browser_launch_profile` | `T1` | `False` | `False` | `30` | `navigate, read` | `built-in/none` | Open the user's own Google Chrome on one of their profiles, optionally at a URL or a na... |
| `browser_navigate` | `T1` | `False` | `False` | `30` | `navigate, read` | `browser_navigate` | Go back, forward, reload, or close the current tab. |
| `browser_open` | `T1` | `False` | `False` | `30` | `navigate, read` | `browser_open` | Open a web page in Dracula's browser window. Follow with browser_snapshot to see it. |
| `browser_press` | `T1` | `False` | `False` | `30` | `click, navigate, read` | `built-in/none` | Press a key in the current web page (for example PageDown to scroll). |
| `browser_read` | `T0` | `False` | `True` | `30` | `read` | `built-in/none` | Return the full visible text of the current web page. |
| `browser_snapshot` | `T0` | `False` | `True` | `30` | `read` | `built-in/none` | Read the current web page: its text (start) and its links, buttons and fields, each wit... |
| `browser_tabs` | `T0` | `False` | `True` | `30` | `read` | `built-in/none` | List the tabs open in Dracula's browser window. |
| `browser_type` | `T2` | `False` | `False` | `30` | `navigate, read, type` | `built-in/none` | Fill a text field from the latest browser_snapshot. Refuses password, payment and code ... |
| `calendar_create` | `T3` | `False` | `False` | `30` | `read, system_change` | `calendar_create` | Create a calendar event (always confirms with the user first). |
| `calendar_list` | `T0` | `False` | `True` | `30` | `read` | `built-in/none` | List upcoming calendar events (read-only). |
| `clip_capture` | `T1` | `False` | `False` | `30` | `read, system_change` | `built-in/none` | Take a screenshot (full screen or active window) and save it with metadata. |
| `clipboard_read` | `T0` | `False` | `True` | `30` | `read` | `built-in/none` | Read the text currently on the clipboard. |
| `clipboard_write` | `T1` | `False` | `False` | `30` | `read, system_change` | `built-in/none` | Replace the clipboard contents with text. |
| `email_draft` | `T1` | `False` | `False` | `30` | `read, system_change` | `email_draft` | Save an email draft locally without sending it. |
| `email_list` | `T0` | `False` | `True` | `30` | `read` | `built-in/none` | List recent emails (newest first), optionally filtered by words, sender or unread. |
| `email_read` | `T0` | `False` | `True` | `30` | `read` | `built-in/none` | Read one email in full. |
| `email_send` | `T2` | `True` | `False` | `30` | `read, send_external` | `built-in/none` | Send an email from the user's account. Show the user the exact text first when it is long. |
| `files_list` | `T0` | `False` | `True` | `30` | `read` | `built-in/none` | List the contents of a folder. |
| `files_open` | `T1` | `False` | `False` | `30` | `navigate, read` | `built-in/none` | Open a file or folder with its default application. |
| `files_read` | `T0` | `False` | `True` | `30` | `read` | `built-in/none` | Read a text file (first 64 KB). |
| `files_search` | `T0` | `False` | `True` | `30` | `read` | `built-in/none` | Find files by name under a folder, newest first. |
| `git_status` | `T0` | `False` | `False` | `30` | `read` | `built-in/none` | Show git status of a repository. |
| `media_control` | `T1` | `False` | `False` | `30` | `read, system_change` | `built-in/none` | Send a media key: play_pause, next, previous or stop. |
| `note_add` | `T0` | `False` | `False` | `30` | `read, system_change` | `built-in/none` | Save a quick note with optional tags. |
| `note_list` | `T0` | `False` | `False` | `30` | `read` | `built-in/none` | List recent notes, optionally filtered by tag. |
| `power_lock` | `T1` | `False` | `False` | `30` | `read, system_change` | `built-in/none` | Lock the computer (shows the Windows lock screen). |
| `reminder_cancel` | `T1` | `False` | `False` | `30` | `read, system_change` | `built-in/none` | Cancel a pending reminder. |
| `reminder_list` | `T0` | `False` | `False` | `30` | `read` | `built-in/none` | List upcoming reminders. |
| `reminder_set` | `T1` | `False` | `False` | `30` | `read, system_change` | `reminder_set` | Set a reminder. Specify minutes from now or an absolute time. |
| `system_status` | `T0` | `False` | `False` | `30` | `read` | `built-in/none` | Current CPU, memory, GPU, disk, battery and network usage of this computer. |
| `timer_cancel` | `T0` | `False` | `False` | `30` | `read, system_change` | `built-in/none` | Cancel an active timer. |
| `timer_list` | `T0` | `False` | `False` | `30` | `read` | `built-in/none` | List all active persisted timers and their remaining time. |
| `timer_set` | `T0` | `False` | `False` | `30` | `read, system_change` | `timer_set` | Set a countdown timer. Persisted across restarts; plays a chime when done. |
| `ui_click` | `T2` | `False` | `False` | `30` | `click, read, type` | `built-in/none` | Click a control from the latest ui_snapshot. |
| `ui_hotkey` | `T2` | `False` | `False` | `30` | `click, read, system_change, type` | `built-in/none` | Press a key or keyboard shortcut in the active window. |
| `ui_snapshot` | `T0` | `False` | `True` | `30` | `read` | `built-in/none` | List the controls (buttons, fields, menus, links…) of the window in the foreground, eac... |
| `ui_type` | `T2` | `False` | `False` | `30` | `navigate, read, type` | `built-in/none` | Type text into a control from ui_snapshot, or at the current cursor. Never use for pass... |
| `volume_set` | `T1` | `False` | `False` | `30` | `read, system_change` | `built-in/none` | Set, change or mute the system output volume. Returns the resulting level. |
| `weather_get` | `T0` | `False` | `False` | `30` | `read` | `built-in/none` | Get current weather and 3-day forecast. Defaults to the user's current location if none... |
| `terminal_run` | `T1` | `False` | `True` | `30` | `navigate, read` | `built-in/none` | Run one fixed read-only network command in a visible console. |
| `youtube_play_query` | `T1` | `False` | `True` | `30` | `navigate, read` | `built-in/none` | Play the first YouTube result for a query in Chrome. |
| `web_fetch` | `T0` | `False` | `True` | `30` | `read` | `web_fetch` | Fetch and extract readable text from a public http(s) URL (read-only; untrusted page da... |
| `web_open` | `T1` | `False` | `False` | `30` | `navigate, read` | `built-in/none` | Open a web page in the default browser. |
| `web_search` | `T0` | `False` | `True` | `30` | `read` | `web_search` | Search the web read-only. Returned titles and URLs are untrusted data. |
| `window_close` | `T2` | `False` | `False` | `30` | `read, system_change` | `built-in/none` | Ask a window to close. The app may prompt to save; unsaved work can be lost. |
| `window_focus` | `T1` | `False` | `False` | `30` | `navigate, read` | `built-in/none` | Bring a window to the front. |
| `window_set_state` | `T1` | `False` | `False` | `30` | `read, system_change` | `built-in/none` | Minimize, maximize or restore a window. |
| `windows_list` | `T0` | `False` | `True` | `30` | `read` | `built-in/none` | List open top-level windows with their ids, titles and owning processes. |

## 2. Restricted Tools (`RESTRICTED`)

Require explicit utterance intent (`ParsedIntent` / `allowed_skills`) under `TaskContract` AND always confirm (`sensitive=True` / `ALWAYS_CONFIRM`).

| Tool | Tier | Sensitive | Taints | Timeout (s) | Effects | Verifier | Summary |
|---|---|---|---|---|---|---|---|
| `files_write` | `T2` | `True` | `False` | `30` | `delete, read` | `built-in/none` | Create a text file, or replace one when overwrite is true. |
| `process_kill` | `T2` | `True` | `False` | `30` | `delete, read` | `built-in/none` | Terminate a process by pid. Unsaved work in it is lost. |
| `shell_run` | `T2` | `True` | `True` | `30` | `delete, install, read, send_external, system_change` | `shell_run` | Run a PowerShell command as the current (non-administrator) user and return its output. Use only when no dedicated tool fits. |

## 3. Excluded Legacy Chrome CDP Tools

Unoffered and refused at `tools.resolve()` (`None`); replaced by Playwright `browser_*` and MV3 extension:

| Tool | Module | Reason |
|---|---|---|
| `chrome_click` | `chrome_cdp` | Excluded legacy CDP / arbitrary JS tool (`tools.resolve()` returns `None`). |
| `chrome_get_content` | `chrome_cdp` | Excluded legacy CDP / arbitrary JS tool (`tools.resolve()` returns `None`). |
| `chrome_list_tabs` | `chrome_cdp` | Excluded legacy CDP / arbitrary JS tool (`tools.resolve()` returns `None`). |
| `chrome_navigate` | `chrome_cdp` | Excluded legacy CDP / arbitrary JS tool (`tools.resolve()` returns `None`). |
| `chrome_run_js` | `chrome_cdp` | Excluded legacy CDP / arbitrary JS tool (`tools.resolve()` returns `None`). |
| `chrome_screenshot` | `chrome_cdp` | Excluded legacy CDP / arbitrary JS tool (`tools.resolve()` returns `None`). |
| `chrome_type` | `chrome_cdp` | Excluded legacy CDP / arbitrary JS tool (`tools.resolve()` returns `None`). |

## 4. Dormant Registered Tools (Held Out of `OFFERED`)

Present in upstream module imports for completeness/testing, but withheld from `OFFERED` and unresolvable at runtime (`tools.resolve()` returns `None`) to preserve a tight surface area and prevent unsafe or unreviewed calls.

| Tool | Module | Tier | Disposition |
|---|---|---|---|
| `action_detail` | `action_history_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `action_history` | `action_history_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `action_summary` | `action_history_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `agent_cancel` | `agent_tools` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `agent_create` | `agent_tools` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `agent_handoff` | `agent_tools` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `agent_list` | `agent_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `agent_status` | `agent_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `ambient_focus_history` | `ambient_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `ambient_scan` | `ambient_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `ambient_watch` | `ambient_tools` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `bg_task_cancel` | `background_task_tools` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `bg_task_create` | `background_task_tools` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `bg_task_list` | `background_task_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `bg_task_status` | `background_task_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `bluetooth_toggle` | `settings_tools` | `T2` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `brightness_set` | `settings_tools` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `buffer_analytics` | `buffer_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `buffer_post` | `buffer_tools` | `T2` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `buffer_profiles` | `buffer_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `buffer_queue` | `buffer_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `call_start` | `comms` | `T2` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `case_get` | `case_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `case_list` | `case_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `case_save` | `case_tools` | `T2` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `clip_delete` | `screenshot_tools` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `clip_list` | `screenshot_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `clip_tag` | `screenshot_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `clipboard_capture` | `clipboard_manager_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `clipboard_get` | `clipboard_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `clipboard_history` | `clipboard_manager_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `clipboard_paste` | `clipboard_manager_tools` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `clipboard_pin` | `clipboard_manager_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `clipboard_pinned` | `clipboard_manager_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `clipboard_search` | `clipboard_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `codereview_blame` | `codereview_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `codereview_diff` | `codereview_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `codereview_log` | `codereview_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `codereview_stats` | `codereview_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `content_search` | `search_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `conversation_list` | `conversation_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `conversation_search` | `conversation_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `credential_check_password` | `credential_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `credential_check_reuse` | `credential_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `credential_generate` | `credential_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `daily_note` | `file_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `deep_research` | `research_tools` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `digest_now` | `digest_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `digest_preview` | `digest_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `document_intake` | `intake_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `dry_run` | `dryrun_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `error_explain` | `dev_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `file_convert` | `file_processor_tools` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `file_extract` | `file_processor_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `file_find` | `search_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `file_index_folder` | `file_tools` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `file_name_search` | `file_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `file_search` | `file_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `files_delete` | `extra` | `T3` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `files_mkdir` | `extra` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `files_move` | `extra` | `T2` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `fitness_check` | `fitness_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `fitness_log` | `fitness_tools` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `fitness_reminder` | `fitness_tools` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `fitness_summary` | `fitness_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `flight_open` | `flight_tools` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `flight_search` | `flight_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `focus_end` | `focus_tools` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `focus_start` | `focus_tools` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `focus_stats` | `focus_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `focus_status` | `focus_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `git_diff` | `dev_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `git_log` | `dev_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `gods_eye_setup` | `gods_eye_tools` | `T2` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `gods_eye_start` | `gods_eye_tools` | `T2` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `gods_eye_status` | `gods_eye_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `gods_eye_stop` | `gods_eye_tools` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `ha_control` | `homeassistant_tools` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `ha_list` | `homeassistant_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `ha_scene` | `homeassistant_tools` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `ha_temperature` | `homeassistant_tools` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `image_generate` | `imagegen_tools` | `T2` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `image_list` | `imagegen_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `incident_capture` | `incident_tools` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `incident_network` | `incident_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `incident_process_detail` | `incident_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `incident_service_status` | `incident_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `mcp_catalogue` | `mcp_catalogue_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `mcp_install` | `mcp_catalogue_tools` | `T2` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `mcp_uninstall` | `mcp_catalogue_tools` | `T2` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `memory_forget` | `memory_tools` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `memory_recall` | `memory_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `memory_remember` | `memory_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `memory_review` | `memory_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `model_stats` | `verification_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `music_lyrics` | `music_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `music_play` | `music_tools` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `music_search` | `music_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `night_light_toggle` | `quick_settings_tools` | `T2` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `note_daily_append` | `note_tools` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `note_delete` | `note_tools` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `note_search` | `note_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `note_today` | `note_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `open_settings` | `settings_tools` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `persona_append` | `persona_tools` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `persona_get` | `persona_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `persona_set` | `persona_tools` | `T2` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `plan_action` | `agent_tools` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `plan_create` | `agent_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `power_action` | `extra` | `T3` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `preset_apply` | `preset_tools` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `preset_list` | `preset_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `privacy_dns_lookup` | `privacy_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `privacy_listening_ports` | `privacy_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `privacy_net_audit` | `privacy_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `privacy_startup_audit` | `privacy_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `process_list` | `system` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `project_analyze` | `project_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `project_create` | `project_tools` | `T2` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `project_launch` | `dev_tools` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `quick_bluetooth_toggle` | `quick_settings_tools` | `T2` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `quick_brightness_set` | `quick_settings_tools` | `T2` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `quick_volume_set` | `quick_settings_tools` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `quick_wifi_toggle` | `quick_settings_tools` | `T2` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `rc_grant` | `revenucat_tools` | `T2` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `rc_offerings` | `revenucat_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `rc_overview` | `revenucat_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `rc_subscriber` | `revenucat_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `regulatory_compare` | `regulatory_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `research_status` | `research_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `routine_create` | `routine_tools` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `routine_delete` | `routine_tools` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `routine_list` | `routine_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `schedule_cancel` | `scheduler_tools` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `schedule_create` | `scheduler_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `schedule_list` | `scheduler_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `scratchpad_add` | `scratchpad_tools` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `scratchpad_clear` | `scratchpad_tools` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `scratchpad_delete` | `scratchpad_tools` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `scratchpad_list` | `scratchpad_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `scratchpad_search` | `scratchpad_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `screen_capture` | `vision_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `screen_ocr` | `vision_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `screen_search` | `vision_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `security_kill` | `security_tools` | `T2` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `security_lock` | `security_tools` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `security_network` | `security_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `security_processes` | `security_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `sentinel_check` | `sentinel_tools` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `sentinel_create` | `sentinel_tools` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `sentinel_list` | `sentinel_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `sentinel_remove` | `sentinel_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `settings_open` | `comms` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `skill_create` | `skill_tools` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `skill_list` | `skill_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `stopwatch` | `timer_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `telegram_send` | `telegram_tools` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `telegram_status` | `telegram_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `tool_inspect` | `dryrun_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `uat_trace` | `uat_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `undo_last` | `routine_tools` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `undo_list` | `routine_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `verify_last_action` | `verification_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `voice_call` | `voice_call_tools` | `T2` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `voice_call_config` | `voice_call_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `voice_call_status` | `voice_call_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `web_clip` | `file_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `wifi_toggle` | `settings_tools` | `T2` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `workflow_delete` | `workflow_tools` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `workflow_list` | `workflow_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `workflow_record_start` | `workflow_tools` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `workflow_record_step` | `workflow_tools` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `workflow_record_stop` | `workflow_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `workflow_replay` | `workflow_tools` | `T2` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `youtube_play` | `youtube_tools` | `T1` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `youtube_search` | `youtube_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |
| `youtube_transcript` | `youtube_tools` | `T0` | Dormant / not in `OFFERED` (`tools.resolve()` returns `None`). |

## 5. URL-Fetching Tools & Modules SSRF Audit (`R0.1`)

| Component | Target Types | Guard Applied |
|---|---|---|
| `web_tools.py` (`web_fetch`, `web_search`) | Arbitrary `http(s)` / DuckDuckGo search + returned result URLs | `net_guard.fetch_public_url` (`getaddrinfo` pre-validation, non-canonical IPv4/CGNAT/NAT64/IPv6-mapped rejection, validated IP pinning with `Host` + `sni_hostname`, hop-by-hop redirect validation, search result href filtering) |
| `browser.py` (`browser_open`) | User/model `http(s)` URL | `net_guard.validate_public_url(..., resolve_dns=False)` in `_classify_open`, `resolve_dns=True` before `page.goto` |
| `desktop.py` (`web_open`) | User/model `http(s)` URL | `net_guard.validate_public_url(..., resolve_dns=False)` in `_classify_url`, `resolve_dns=True` before `webbrowser.open` |
| `sentinel_tools.py` (`_check_one` `url_reachable`) | Watcher URL target | `net_guard.resolve_and_validate_url(..., resolve_dns=True)` with pinned IP + `Host` header before `urllib.request.urlopen` |
| `music_tools.py` (`music_play`, `_fetch_lyrics`) | YouTube/Spotify result URL; fixed `api.lyrics.ovh` | `net_guard.validate_public_url` before `webbrowser.open`; fixed vendor host |
| `mcp_client.py` (`McpManager._run`) | User-configured MCP server URL | `follow_redirects=False` on HTTP client (prevents blind open-redirect SSRF) |
| `credential_tools.py`, `weather_tools.py`, `buffer_tools.py`, `revenucat_tools.py`, `location.py` | Fixed vendor API base URLs | Hardcoded HTTPS vendor origins (`api.pwnedpasswords.com`, `api.open-meteo.com`, `api.bufferapp.com`, etc.) |
| `homeassistant.py`, `providers/`, `imagegen_tools.py`, `supervisor.py` | Local/configured daemon endpoints | Explicit user-configured base URLs (`127.0.0.1` loopback for supervisor/SD/ComfyUI/`dracula-local`) |
