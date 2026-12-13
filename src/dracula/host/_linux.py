"""Linux implementations of host primitives and desktop adapters (T6.1, T6.3, T6.4).

Uses standard desktop tools (`xdg-open`, `wl-copy`/`wl-paste`, `xclip`/`xsel`, `loginctl`,
`wpctl`/`pactl`, `playerctl`, `brightnessctl`, `wmctrl`/`xdotool`, `grim`/`scrot`, `paplay`/`aplay`)
and AT-SPI (`pyatspi` or `gi.repository.Atspi`) when present.

Session detection (`session_type()`) follows the X11/Wayland rules (`XDG_SESSION_TYPE`,
`WAYLAND_DISPLAY`, `DISPLAY`). Under Wayland, global hotkeys, input injection, and arbitrary
window enumeration/focus are degraded by the compositor security model; functions report that
explicitly rather than pretending to work.
"""

from __future__ import annotations

import configparser
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ..dracula import self_target
from ..errors import ToolError

WAYLAND_DEGRADED_NOTE = (
    "Wayland session detected: global hotkeys, input injection, and always-on-top orb guarantees "
    "are unavailable. Use CLI triggers (`dracula push-to-talk start|stop`, `dracula kill`) or an X11 session."
)


def session_type(env: Mapping[str, str] | None = None) -> str:
    """Detect Linux graphical session type: 'wayland', 'x11', or 'unknown'."""
    src = os.environ if env is None else env
    xdg = str(src.get("XDG_SESSION_TYPE", "") or "").strip().lower()
    if xdg in ("wayland", "x11"):
        return xdg
    if str(src.get("WAYLAND_DISPLAY", "") or "").strip():
        return "wayland"
    if str(src.get("DISPLAY", "") or "").strip():
        return "x11"
    return "unknown"


def is_wayland(env: Mapping[str, str] | None = None) -> bool:
    return session_type(env) == "wayland"


def is_x11(env: Mapping[str, str] | None = None) -> bool:
    return session_type(env) == "x11"


def _run(
    argv: list[str],
    *,
    text_in: str | None = None,
    timeout: float = 15.0,
) -> subprocess.CompletedProcess[str]:
    quiet = bool(text_in is not None and argv and Path(argv[0]).name in {"xclip", "xsel", "wl-copy"})
    io_kwargs: dict[str, Any] = (
        {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
        if quiet
        else {"capture_output": True}
    )
    try:
        return subprocess.run(
            argv,
            input=text_in,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
            stdin=subprocess.DEVNULL if text_in is None else None,
            **io_kwargs,
        )
    except FileNotFoundError as exc:
        raise ToolError(f"{Path(argv[0]).name} is not installed on this Linux system.") from exc
    except subprocess.TimeoutExpired as exc:
        raise ToolError(f"{Path(argv[0]).name} did not answer within {int(timeout)} s.") from exc


def _which(name: str) -> str | None:
    return shutil.which(name)


def open_target(target: str) -> None:
    done = _run(["xdg-open", target], timeout=10)
    if done.returncode != 0:
        raise OSError((done.stderr or "xdg-open failed").strip()[:200])


def clipboard_get() -> str | None:
    if is_wayland() and _which("wl-paste"):
        done = _run(["wl-paste", "--no-newline"], timeout=5)
        return done.stdout if done.returncode == 0 and done.stdout else None
    if _which("xclip"):
        done = _run(["xclip", "-selection", "clipboard", "-o"], timeout=5)
        return done.stdout if done.returncode == 0 and done.stdout else None
    if _which("xsel"):
        done = _run(["xsel", "--clipboard", "--output"], timeout=5)
        return done.stdout if done.returncode == 0 and done.stdout else None
    if _which("wl-paste"):
        done = _run(["wl-paste", "--no-newline"], timeout=5)
        return done.stdout if done.returncode == 0 and done.stdout else None
    raise ToolError("Clipboard requires wl-clipboard (Wayland) or xclip/xsel (X11).")


def clipboard_set(text: str) -> None:
    if is_wayland() and _which("wl-copy"):
        done = _run(["wl-copy"], text_in=text, timeout=5)
        if done.returncode != 0:
            raise ToolError("Could not update Wayland clipboard via wl-copy.")
        return
    if _which("xclip"):
        done = _run(["xclip", "-selection", "clipboard", "-i"], text_in=text, timeout=5)
        if done.returncode != 0:
            raise ToolError("Could not update X11 clipboard via xclip.")
        return
    if _which("xsel"):
        done = _run(["xsel", "--clipboard", "--input"], text_in=text, timeout=5)
        if done.returncode != 0:
            raise ToolError("Could not update X11 clipboard via xsel.")
        return
    if _which("wl-copy"):
        done = _run(["wl-copy"], text_in=text, timeout=5)
        if done.returncode != 0:
            raise ToolError("Could not update clipboard via wl-copy.")
        return
    raise ToolError("Clipboard requires wl-clipboard (Wayland) or xclip/xsel (X11).")


def play_wav(wav: bytes) -> None:
    player = _which("paplay") or _which("pw-play") or _which("aplay")
    if not player:
        return
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        tmp.write(wav)
        path = tmp.name
    try:
        _run([player, path], timeout=180)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def lock_screen() -> None:
    if _which("loginctl"):
        done = _run(["loginctl", "lock-session"], timeout=10)
        if done.returncode == 0:
            return
    if _which("xdg-screensaver"):
        done = _run(["xdg-screensaver", "lock"], timeout=10)
        if done.returncode == 0:
            return
    raise ToolError("Could not lock the Linux session (loginctl / xdg-screensaver failed).")


def power(action: str) -> dict[str, Any]:
    if action == "cancel":
        if _which("shutdown"):
            done = _run(["shutdown", "-c"], timeout=10)
            if done.returncode != 0:
                raise ToolError((done.stderr or "Could not cancel scheduled shutdown.").strip()[:200])
        return {"action": "cancel", "delay_s": 0}
    if action == "sleep":
        done = _run(["systemctl", "suspend"], timeout=15)
        if done.returncode != 0:
            raise ToolError((done.stderr or "systemctl suspend failed.").strip()[:200])
        return {"action": "sleep", "delay_s": 0}
    if action == "sign_out":
        user = os.environ.get("USER") or ""
        if not user or not _which("loginctl"):
            raise ToolError("Could not sign out: loginctl or USER unavailable.")
        done = _run(["loginctl", "terminate-user", user], timeout=15)
        if done.returncode != 0:
            raise ToolError((done.stderr or "loginctl terminate-user failed.").strip()[:200])
        return {"action": "sign_out", "delay_s": 0}
    cmd = ["systemctl", "reboot" if action == "restart" else "poweroff"]
    done = _run(cmd, timeout=15)
    if done.returncode != 0:
        raise ToolError((done.stderr or f"{cmd[1]} failed.").strip()[:200])
    return {"action": action, "delay_s": 0}


def foreground_app() -> dict[str, Any] | None:
    if is_wayland() or not _which("xdotool"):
        return None
    wid_res = _run(["xdotool", "getactivewindow"], timeout=5)
    if wid_res.returncode != 0 or not wid_res.stdout.strip().isdigit():
        return None
    wid = wid_res.stdout.strip()
    title_res = _run(["xdotool", "getwindowname", wid], timeout=5)
    pid_res = _run(["xdotool", "getwindowpid", wid], timeout=5)
    pid = int(pid_res.stdout.strip()) if pid_res.returncode == 0 and pid_res.stdout.strip().isdigit() else 0
    proc_name = ""
    if pid:
        try:
            import psutil

            proc_name = psutil.Process(pid).name()
        except Exception:
            proc_name = ""
    return {"title": title_res.stdout.strip(), "process": proc_name, "pid": pid}


# -- volume & media ---------------------------------------------------------------------------------

def volume_state() -> tuple[int | None, bool]:
    if _which("wpctl"):
        done = _run(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"], timeout=5)
        if done.returncode == 0:
            m = re.search(r"Volume:\s*([0-9]+(?:\.[0-9]+)?)", done.stdout)
            if m:
                level = round(float(m.group(1)) * 100)
                return max(0, min(100, level)), "[MUTED]" in done.stdout
    if _which("pactl"):
        vol_res = _run(["pactl", "get-sink-volume", "@DEFAULT_SINK@"], timeout=5)
        mute_res = _run(["pactl", "get-sink-mute", "@DEFAULT_SINK@"], timeout=5)
        if vol_res.returncode == 0:
            m = re.search(r"(\d+)%", vol_res.stdout)
            if m:
                muted = "yes" in mute_res.stdout.lower() if mute_res.returncode == 0 else False
                return max(0, min(100, int(m.group(1)))), muted
    return None, False


def volume(percent: int | None, change: int | None, mute: bool | None) -> dict[str, Any]:
    current, _ = volume_state()
    if current is None:
        raise ToolError("No Linux audio sink control found (install wpctl or pactl).")
    target = percent if percent is not None else (current + change if change is not None else None)
    if target is not None:
        target = max(0, min(100, target))
        if _which("wpctl"):
            done = _run(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{target / 100:.2f}"], timeout=5)
            if done.returncode != 0:
                raise ToolError((done.stderr or "wpctl set-volume failed.").strip()[:200])
        else:
            done = _run(["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{target}%"], timeout=5)
            if done.returncode != 0:
                raise ToolError((done.stderr or "pactl set-sink-volume failed.").strip()[:200])
    if mute is not None:
        if _which("wpctl"):
            _run(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "1" if mute else "0"], timeout=5)
        else:
            _run(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "1" if mute else "0"], timeout=5)
    after, muted = volume_state()
    return {"volume_percent": after if after is not None else (target or current), "muted": muted}


def media_key(action: str) -> None:
    mapping = {
        "play_pause": "play-pause",
        "next": "next",
        "previous": "previous",
        "stop": "stop",
    }
    if action not in mapping:
        raise ToolError(f"Unknown media action {action!r}.")
    if _which("playerctl"):
        done = _run(["playerctl", mapping[action]], timeout=5)
        if done.returncode == 0:
            return
    if not is_wayland() and _which("xdotool"):
        xf86 = {
            "play_pause": "XF86AudioPlay",
            "next": "XF86AudioNext",
            "previous": "XF86AudioPrev",
            "stop": "XF86AudioStop",
        }[action]
        done = _run(["xdotool", "key", xf86], timeout=5)
        if done.returncode == 0:
            return
    raise ToolError("Media control requires playerctl (or xdotool on X11).")


# -- brightness -------------------------------------------------------------------------------------

def get_brightness() -> int:
    if not _which("brightnessctl"):
        raise ToolError("Brightness control requires brightnessctl on Linux.")
    cur = _run(["brightnessctl", "get"], timeout=5)
    mx = _run(["brightnessctl", "max"], timeout=5)
    if cur.returncode == 0 and mx.returncode == 0:
        try:
            max_val = int(mx.stdout.strip())
            cur_val = int(cur.stdout.strip())
            if max_val > 0:
                return max(0, min(100, round(cur_val * 100 / max_val)))
        except ValueError:
            pass
    raise ToolError("Could not read brightness via brightnessctl.")


def set_brightness(level: int) -> None:
    if not _which("brightnessctl"):
        raise ToolError("Brightness control requires brightnessctl on Linux.")
    clamped = max(0, min(100, int(level)))
    done = _run(["brightnessctl", "set", f"{clamped}%"], timeout=5)
    if done.returncode != 0:
        raise ToolError((done.stderr or "brightnessctl set failed.").strip()[:200])


# -- applications (.desktop) ------------------------------------------------------------------------

def _desktop_dirs() -> list[Path]:
    home = Path.home()
    xdg_data_home = Path(os.environ.get("XDG_DATA_HOME") or home / ".local" / "share")
    xdg_data_dirs = os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
    dirs = [xdg_data_home / "applications"]
    for base in xdg_data_dirs.split(os.pathsep):
        if base:
            dirs.append(Path(base) / "applications")
    dirs.append(Path("/var/lib/flatpak/exports/share/applications"))
    dirs.append(Path("/var/lib/snapd/desktop/applications"))
    return dirs


def _clean_desktop_exec(raw_exec: str) -> list[str]:
    tokens = shlex.split(raw_exec)
    return [tok for tok in tokens if not (tok.startswith("%") and len(tok) == 2)]


def list_apps(directories: list[Path] | None = None) -> list[dict[str, str]]:
    apps: list[dict[str, str]] = []
    seen_ids: set[str] = set()
    for folder in (directories if directories is not None else _desktop_dirs()):
        if not folder.is_dir():
            continue
        for entry in sorted(folder.glob("*.desktop")):
            if entry.name in seen_ids:
                continue
            parser = configparser.ConfigParser(interpolation=None)
            try:
                parser.read(entry, encoding="utf-8")
            except (configparser.Error, OSError):
                continue
            if "Desktop Entry" not in parser:
                continue
            sec = parser["Desktop Entry"]
            if sec.get("NoDisplay", "").lower() == "true" or sec.get("Hidden", "").lower() == "true":
                continue
            if sec.get("Type", "Application") != "Application":
                continue
            name = sec.get("Name", "").strip()
            exec_cmd = sec.get("Exec", "").strip()
            if not name or not exec_cmd:
                continue
            seen_ids.add(entry.name)
            apps.append({"name": name, "app_id": entry.stem, "exec": exec_cmd})
    return apps


def launch_app(app_id: str, exec_cmd: str = "") -> None:
    if _which("gtk-launch"):
        done = _run(["gtk-launch", app_id], timeout=10)
        if done.returncode == 0:
            return
    argv = _clean_desktop_exec(exec_cmd) if exec_cmd else [app_id]
    if not argv:
        raise ToolError(f"Application {app_id!r} has no launch command.")
    subprocess.Popen(
        argv,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


# -- windows (X11 via wmctrl / xdotool; degraded on Wayland) ---------------------------------------

def list_windows() -> tuple[list[dict[str, Any]], str]:
    if is_wayland():
        return [], WAYLAND_DEGRADED_NOTE
    if not _which("wmctrl"):
        raise ToolError("Window control on X11 requires wmctrl.")
    done = _run(["wmctrl", "-l", "-p"], timeout=5)
    if done.returncode != 0:
        raise ToolError((done.stderr or "wmctrl -l -p failed.").strip()[:200])
    fg = foreground_app()
    fg_title = fg["title"] if fg else ""
    rows: list[dict[str, Any]] = []
    for line in done.stdout.splitlines():
        parts = line.split(None, 4)
        if len(parts) < 5:
            continue
        wid_hex, _desk, pid_str, _host, title = parts
        try:
            wid = int(wid_hex, 16)
        except ValueError:
            continue
        pid = int(pid_str) if pid_str.isdigit() else 0
        proc_name = ""
        if pid > 0:
            try:
                import psutil

                proc_name = psutil.Process(pid).name()
            except Exception:
                proc_name = ""
        rows.append({
            "id": wid,
            "title": title,
            "process": proc_name,
            "minimized": False,
            "focused": bool(fg_title and title == fg_title),
        })
    return rows, ""


def window_action(win: dict[str, Any], action: str) -> None:
    if is_wayland():
        raise ToolError(WAYLAND_DEGRADED_NOTE)
    wid = hex(int(win["id"]))
    if action == "focus":
        done = _run(["wmctrl", "-i", "-a", wid], timeout=5)
    elif action == "minimize":
        if _which("xdotool"):
            done = _run(["xdotool", "windowminimize", str(int(win["id"]))], timeout=5)
        else:
            done = _run(["wmctrl", "-i", "-r", wid, "-b", "add,hidden"], timeout=5)
    elif action == "maximize":
        done = _run(["wmctrl", "-i", "-r", wid, "-b", "add,maximized_vert,maximized_horz"], timeout=5)
    elif action == "restore":
        done = _run(["wmctrl", "-i", "-r", wid, "-b", "remove,hidden,maximized_vert,maximized_horz"], timeout=5)
    elif action == "close":
        done = _run(["wmctrl", "-i", "-c", wid], timeout=5)
    else:
        raise ToolError(f"Unsupported window action {action!r}.")
    if done.returncode != 0:
        raise ToolError((done.stderr or f"wmctrl failed for {action}").strip()[:200])


def window_rect() -> tuple[int, int, int, int] | None:
    if is_wayland() or not _which("xdotool"):
        return None
    wid_res = _run(["xdotool", "getactivewindow"], timeout=5)
    if wid_res.returncode != 0 or not wid_res.stdout.strip().isdigit():
        return None
    geom = _run(["xdotool", "getwindowgeometry", "--shell", wid_res.stdout.strip()], timeout=5)
    if geom.returncode != 0:
        return None
    vals: dict[str, int] = {}
    for line in geom.stdout.splitlines():
        if "=" in line:
            k, _, v = line.partition("=")
            if v.strip().isdigit():
                vals[k.strip()] = int(v.strip())
    if {"X", "Y", "WIDTH", "HEIGHT"} <= vals.keys():
        return (vals["X"], vals["Y"], vals["WIDTH"], vals["HEIGHT"])
    return None


def capture_screen_to(path: Path, region: str = "full") -> None:
    if is_wayland():
        if not _which("grim"):
            raise ToolError("Wayland screen capture requires grim.")
        done = _run(["grim", str(path)], timeout=10)
        if done.returncode != 0:
            raise ToolError((done.stderr or "grim failed.").strip()[:200])
        return
    if _which("scrot"):
        argv = ["scrot", "-u", str(path)] if region == "active" else ["scrot", str(path)]
        done = _run(argv, timeout=10)
        if done.returncode == 0:
            return
    if _which("import"):
        target = "active" if region == "active" else "root"
        if target == "active" and _which("xdotool"):
            wid = _run(["xdotool", "getactivewindow"], timeout=5).stdout.strip()
            if wid:
                done = _run(["import", "-window", wid, str(path)], timeout=10)
                if done.returncode == 0:
                    return
        done = _run(["import", "-window", "root", str(path)], timeout=10)
        if done.returncode == 0:
            return
    from PIL import ImageGrab

    if region == "active":
        rect = window_rect()
        img = ImageGrab.grab(bbox=(rect[0], rect[1], rect[0] + rect[2], rect[1] + rect[3])) if rect else ImageGrab.grab()
    else:
        img = ImageGrab.grab()
    img.save(str(path), "PNG")


# -- AT-SPI UI automation (T6.4) --------------------------------------------------------------------

_ATSPI_INTERACTIVE = {
    "push button": "button",
    "toggle button": "button",
    "text": "edit",
    "password text": "password",
    "entry": "edit",
    "menu item": "menuitem",
    "check menu item": "menuitem",
    "list item": "item",
    "page tab": "tab",
    "check box": "checkbox",
    "combo box": "combo",
    "link": "link",
    "tree item": "treeitem",
    "radio button": "radio",
    "slider": "slider",
    "spin button": "spinner",
}


def _load_pyatspi() -> Any:
    try:
        import pyatspi  # type: ignore[import-not-found]

        return pyatspi
    except ImportError as exc:
        raise ToolError(
            "Linux UI automation requires python3-pyatspi (and AT-SPI2 enabled in your desktop session)."
        ) from exc


def _atspi_is_password(acc: Any) -> bool:
    try:
        role_name = str(acc.getRoleName() or "").lower()
    except Exception:
        role_name = ""
    return "password" in role_name


def _atspi_active_frame(desktop: Any) -> Any:
    for app in desktop:
        try:
            for child in app:
                try:
                    states = child.getState()
                    if any("ACTIVE" in str(s).upper() or "FOCUSED" in str(s).upper() for s in states.getStates()):
                        return child
                except Exception:
                    continue
        except Exception:
            continue
    for app in desktop:
        try:
            if len(app) > 0:
                return app[0]
        except Exception:
            continue
    return None


def _atspi_walk(root: Any, limit: int = 140) -> tuple[list[dict[str, Any]], list[str], list[Any]]:
    elements: list[dict[str, Any]] = []
    texts: list[str] = []
    nodes: list[Any] = []
    stack = [root]
    visited = 0
    while stack and len(elements) < limit and visited < 4000:
        acc = stack.pop(0)
        visited += 1
        try:
            role_name = str(acc.getRoleName() or "").lower()
            name = str(getattr(acc, "name", "") or "").strip()
        except Exception:
            continue

        if role_name == "label" and name and len(texts) < 60:
            texts.append(name[:200])

        short = _ATSPI_INTERACTIVE.get(role_name)
        if short == "password" or _atspi_is_password(acc):
            # T6.4: password fields are skipped/never exposed with values.
            item = {"ref": f"e{len(elements) + 1}", "type": "edit", "name": name[:120], "password_field": True}
            elements.append(item)
            nodes.append(acc)
        elif short:
            item = {"ref": f"e{len(elements) + 1}", "type": short, "name": name[:120]}
            if short in ("edit", "combo"):
                try:
                    ti = acc.queryText()
                    val = ti.getText(0, min(ti.characterCount, 200))
                    if val:
                        item["value"] = val
                except Exception:
                    pass
            if name or "value" in item or short in ("edit", "combo"):
                elements.append(item)
                nodes.append(acc)

        try:
            stack.extend(acc)
        except Exception:
            continue
    return elements, texts, nodes


def atspi_snapshot(desktop: Any = None, max_elements: int = 140) -> dict[str, Any]:
    if desktop is None:
        pyatspi = _load_pyatspi()
        desktop = pyatspi.Registry.getDesktop(0)
    frame = _atspi_active_frame(desktop)
    if frame is None:
        raise ToolError("No accessible application window found via AT-SPI.")
    win_name = str(getattr(frame, "name", "") or "")[:160]
    app_name = ""
    pid = None
    try:
        app = frame.getApplication()
        app_name = str(getattr(app, "name", "") or "")
        if hasattr(app, "get_process_id"):
            pid = int(app.get_process_id())
    except Exception:
        pass
    elements, texts, raw_nodes = _atspi_walk(frame, limit=max_elements)
    enriched = []
    for item, acc in zip(elements, raw_nodes, strict=False):
        entry = dict(item)
        entry["_acc"] = acc
        entry["_window"] = win_name
        entry["_pid"] = pid
        enriched.append(entry)
    return {"window": win_name, "class": app_name, "elements": enriched, "visible_text": texts}


def atspi_click(target: dict[str, Any], *, right: bool = False, double: bool = False) -> dict[str, Any]:
    self_target.assert_not_self(str(target.get("_window") or target.get("name") or ""), target.get("_pid"))
    acc = target.get("_acc")
    name = str(target.get("name") or target.get("type") or "")[:80]
    if not right and not double and acc is not None:
        try:
            action = acc.queryAction()
            if action.nActions > 0 and action.doAction(0):
                return {"clicked": name, "method": "atspi"}
        except Exception:
            pass
    if is_wayland() or not _which("xdotool"):
        raise ToolError("Mouse fallback click requires X11 and xdotool (Wayland blocks synthetic clicks).")
    try:
        comp = acc.queryComponent()
        ext = comp.getExtents(0)
        cx, cy = int(ext.x + ext.width / 2), int(ext.y + ext.height / 2)
    except Exception as exc:
        raise ToolError(f"Could not locate “{name}” on screen for clicking.") from exc
    _run(["xdotool", "mousemove", str(cx), str(cy)], timeout=5)
    btn = "3" if right else "1"
    args = ["xdotool", "click"] + (["--repeat", "2", btn] if double else [btn])
    done = _run(args, timeout=5)
    if done.returncode != 0:
        raise ToolError((done.stderr or "xdotool click failed.").strip()[:200])
    return {"clicked": name, "method": "mouse"}


def atspi_type(target: dict[str, Any] | None, text: str, *, clear: bool = False, enter: bool = False) -> dict[str, Any]:
    if target is not None:
        self_target.assert_not_self(str(target.get("_window") or target.get("name") or ""), target.get("_pid"))
        if target.get("password_field") or (target.get("_acc") is not None and _atspi_is_password(target["_acc"])):
            raise ToolError("That is a password field. Jarvis does not type passwords — enter it yourself.")
        acc = target.get("_acc")
        if acc is not None:
            try:
                acc.queryComponent().grabFocus()
            except Exception:
                pass
            time.sleep(0.05)
    if is_wayland() or not _which("xdotool"):
        raise ToolError("Keyboard typing requires X11 and xdotool (Wayland blocks synthetic input).")
    if clear:
        _run(["xdotool", "key", "ctrl+a", "BackSpace"], timeout=5)
    if text.isascii():
        done = _run(["xdotool", "type", "--clearmodifiers", "--delay", "4", text], timeout=15)
        if done.returncode != 0:
            raise ToolError((done.stderr or "xdotool type failed.").strip()[:200])
    else:
        # Non-Latin text (e.g. Devanagari) uses clipboard paste while preserving the user's clipboard.
        previous = clipboard_get()
        try:
            clipboard_set(text)
            done = _run(["xdotool", "key", "ctrl+v"], timeout=5)
            if done.returncode != 0:
                raise ToolError((done.stderr or "xdotool paste failed.").strip()[:200])
        finally:
            if previous is not None:
                try:
                    clipboard_set(previous)
                except Exception:
                    pass
    if enter:
        _run(["xdotool", "key", "Return"], timeout=5)
    into = str(target.get("name") or target.get("type") or "focus")[:80] if target else "focus"
    return {"typed_chars": len(text), "into": into}


def atspi_hotkey(keys: str) -> dict[str, Any]:
    fg = foreground_app()
    if fg:
        self_target.assert_not_self(fg.get("title", ""), fg.get("pid"))
    if is_wayland() or not _which("xdotool"):
        raise ToolError("Keyboard shortcuts require X11 and xdotool (Wayland blocks synthetic input).")
    parts = [p.strip().lower() for p in keys.split("+") if p.strip()]
    mapped = []
    aliases = {
        "ctrl": "ctrl", "control": "ctrl", "alt": "alt", "shift": "shift", "win": "Super_L",
        "super": "Super_L", "enter": "Return", "return": "Return", "esc": "Escape", "escape": "Escape",
        "tab": "Tab", "space": "space", "backspace": "BackSpace", "delete": "Delete", "del": "Delete",
    }
    for part in parts:
        mapped.append(aliases.get(part, part))
    combo = "+".join(mapped)
    done = _run(["xdotool", "key", "--clearmodifiers", combo], timeout=5)
    if done.returncode != 0:
        raise ToolError((done.stderr or f"xdotool key {combo} failed.").strip()[:200])
    return {"sent": keys}
