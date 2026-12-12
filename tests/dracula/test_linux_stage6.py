# path: tests/dracula/test_linux_stage6.py
"""Stage 6 (T6.1-T6.6): Linux host adapter, policy paths, tools, AT-SPI, Wayland triggers, and X11 e2e.

Runs on both Windows (with mocked Linux binaries/AT-SPI/environment) and Linux.
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import wave
from pathlib import Path, PurePosixPath
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from dracula import __main__ as cli
from dracula import doctor, host, hotkeys, policy
from dracula.dracula.browser.aliases import Site
from dracula.dracula.browser.dictation import DictationState, PromptDictation
from dracula.dracula.browser.handoff import LoginHandoff, LoginPacks
from dracula.dracula.browser.packs import load_pack
from dracula.dracula.browser.scope import Extension
from dracula.dracula.contract import build_contract
from dracula.errors import ToolError
from dracula.gateway import Hub, create_app
from dracula.host import _linux as linux
from dracula.providers.router import Router
from dracula.store import Store
from dracula.tools import computer, desktop, media, quick_settings_tools


def test_t61_session_type_detection() -> None:
    assert linux.session_type({"XDG_SESSION_TYPE": "wayland"}) == "wayland"
    assert linux.session_type({"XDG_SESSION_TYPE": "X11"}) == "x11"
    assert linux.session_type({"WAYLAND_DISPLAY": "wayland-0"}) == "wayland"
    assert linux.session_type({"DISPLAY": ":0"}) == "x11"
    assert linux.session_type({}) == "unknown"


def test_t61_linux_host_primitives_with_mocked_commands(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[list[str], str | None]] = []

    def fake_run(argv: list[str], *, text_in: str | None = None, timeout: float = 15.0):
        calls.append((argv, text_in))
        if argv[:2] == ["wl-paste", "--no-newline"]:
            return subprocess.CompletedProcess(argv, 0, stdout="नमस्ते", stderr="")
        if argv[:2] == ["xdotool", "getactivewindow"]:
            return subprocess.CompletedProcess(argv, 0, stdout="4242\n", stderr="")
        if argv[:2] == ["xdotool", "getwindowname"]:
            return subprocess.CompletedProcess(argv, 0, stdout="Firefox\n", stderr="")
        if argv[:2] == ["xdotool", "getwindowpid"]:
            return subprocess.CompletedProcess(argv, 0, stdout="0\n", stderr="")
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    monkeypatch.setattr(linux, "_run", fake_run)
    monkeypatch.setattr(linux, "_which", lambda name: f"/usr/bin/{name}")

    linux.open_target("https://example.com")
    assert calls[-1][0] == ["xdg-open", "https://example.com"]

    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
    assert linux.clipboard_get() == "नमस्ते"
    linux.clipboard_set("hello")
    assert calls[-1] == (["wl-copy"], "hello")

    linux.lock_screen()
    assert calls[-1][0] == ["loginctl", "lock-session"]

    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(22050)
        w.writeframes(b"\x00\x00" * 100)
    linux.play_wav(buf.getvalue())
    assert calls[-1][0][0] == "/usr/bin/paplay"

    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    fg = linux.foreground_app()
    assert fg == {"title": "Firefox", "process": "", "pid": 0}


def test_t62_linux_roots_and_sensitive_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    roots = policy.system_roots_for("linux")
    assert "/etc" in roots and "/usr" in roots and "/tmp" not in roots
    monkeypatch.setattr(policy, "_SYSTEM_ROOTS", roots)
    monkeypatch.setattr(policy.os, "sep", "/")
    assert policy.is_system_path(PurePosixPath("/etc/passwd")) is True
    assert policy.is_system_path(PurePosixPath("/home/user/notes.txt")) is False

    for path_parts in (
        ("/home", "user", ".config", "google-chrome", "Default", "Cookies"),
        ("/home", "user", ".config", "chromium", "Default", "Preferences"),
        ("/home", "user", ".ssh", "id_ed25519"),
        ("/home", "user", ".password-store", "bank.gpg"),
    ):
        assert policy.is_sensitive_path(PurePosixPath(*path_parts)) is True


@pytest.mark.asyncio
async def test_t63_linux_tools_volume_media_apps_windows_brightness(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    # Desktop .desktop parsing
    app_dir = tmp_path / "apps"
    app_dir.mkdir()
    (app_dir / "org.mozilla.firefox.desktop").write_text(
        "[Desktop Entry]\nType=Application\nName=Firefox\nExec=firefox %u\n", encoding="utf-8"
    )
    (app_dir / "hidden.desktop").write_text(
        "[Desktop Entry]\nType=Application\nName=Hidden\nExec=hidden\nNoDisplay=true\n", encoding="utf-8"
    )
    apps = linux.list_apps([app_dir])
    assert [a["name"] for a in apps] == ["Firefox"]
    assert linux._clean_desktop_exec("firefox %u") == ["firefox"]

    # Volume, media, brightness, windows via host.linux under simulated IS_LINUX
    monkeypatch.setattr(host, "IS_WINDOWS", False)
    monkeypatch.setattr(host, "IS_MAC", False)
    monkeypatch.setattr(host, "IS_LINUX", True, raising=False)
    monkeypatch.setattr(host, "linux", linux, raising=False)
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")

    state = {"vol": 0.4, "muted": False, "brightness": 75, "media": [], "focused": []}

    def fake_run(argv: list[str], *, text_in: str | None = None, timeout: float = 15.0):
        if argv[:2] == ["wpctl", "get-volume"]:
            m = " [MUTED]" if state["muted"] else ""
            return subprocess.CompletedProcess(argv, 0, stdout=f"Volume: {state['vol']:.2f}{m}\n", stderr="")
        if argv[:2] == ["wpctl", "set-volume"]:
            state["vol"] = float(argv[3])
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
        if argv[:2] == ["wpctl", "set-mute"]:
            state["muted"] = argv[3] == "1"
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
        if argv[0] == "playerctl":
            state["media"].append(argv[1])
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
        if argv[:2] == ["brightnessctl", "get"]:
            return subprocess.CompletedProcess(argv, 0, stdout=f"{state['brightness']}\n", stderr="")
        if argv[:2] == ["brightnessctl", "max"]:
            return subprocess.CompletedProcess(argv, 0, stdout="100\n", stderr="")
        if argv[:2] == ["brightnessctl", "set"]:
            state["brightness"] = int(argv[2].rstrip("%"))
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
        if argv[:3] == ["wmctrl", "-l", "-p"]:
            return subprocess.CompletedProcess(argv, 0, stdout="0x00000010  0 0 host Terminal\n", stderr="")
        if argv[:3] == ["wmctrl", "-i", "-a"]:
            state["focused"].append(argv[3])
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
        if argv[:2] == ["xdotool", "getactivewindow"]:
            return subprocess.CompletedProcess(argv, 0, stdout="16\n", stderr="")
        if argv[:2] == ["xdotool", "getwindowname"]:
            return subprocess.CompletedProcess(argv, 0, stdout="Terminal\n", stderr="")
        if argv[:2] == ["xdotool", "getwindowpid"]:
            return subprocess.CompletedProcess(argv, 0, stdout="0\n", stderr="")
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    monkeypatch.setattr(linux, "_run", fake_run)
    monkeypatch.setattr(linux, "_which", lambda name: f"/usr/bin/{name}")

    vol_res = await media.volume_set(media.VolumeArgs(percent=65, mute=True))
    assert vol_res == {"volume_percent": 65, "muted": True}

    med_res = await media.media_control(media.MediaArgs(action="play_pause"))
    assert med_res == {"sent": "play_pause"}
    assert state["media"] == ["play-pause"]

    b_get = await quick_settings_tools.brightness_get(quick_settings_tools.BrightnessGetArgs())
    assert b_get == {"brightness": 75}
    b_set = await quick_settings_tools.brightness_set(quick_settings_tools.BrightnessSetArgs(level=50))
    assert b_set == {"brightness": 50}
    assert state["brightness"] == 50

    wins = await desktop.windows_list(desktop.NoArgs())
    assert wins == [{"id": 16, "title": "Terminal", "process": "", "minimized": False, "focused": True}]
    foc = await desktop.window_focus(desktop.WindowArgs(title_contains="Term"))
    assert foc == {"focused": "Terminal"}
    assert state["focused"] == ["0x10"]


def test_t64_atspi_lists_3_apps_clicks_and_refuses_passwords(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeAction:
        nActions = 1

        def __init__(self, log: list[str], name: str) -> None:
            self.log = log
            self.name = name

        def doAction(self, idx: int) -> bool:
            self.log.append(f"click:{self.name}")
            return True

    class FakeText:
        def __init__(self, text: str) -> None:
            self._text = text
            self.characterCount = len(text)

        def getText(self, start: int, end: int) -> str:
            return self._text[start:end]

    class FakeStateSet:
        def __init__(self, states: list[str]) -> None:
            self._states = states

        def getStates(self) -> list[str]:
            return self._states

    class FakeNode:
        def __init__(self, role: str, name: str, *, children=None, states=None, text="", app=None, log=None):
            self._role = role
            self.name = name
            self._children = list(children or [])
            self._states = states or []
            self._text = text
            self._app = app
            self._log = log if log is not None else []

        def getRoleName(self) -> str:
            return self._role

        def getState(self) -> FakeStateSet:
            return FakeStateSet(self._states)

        def queryAction(self) -> FakeAction:
            return FakeAction(self._log, self.name)

        def queryText(self) -> FakeText:
            return FakeText(self._text)

        def getApplication(self):
            return self._app

        def __iter__(self):
            return iter(self._children)

        def __len__(self) -> int:
            return len(self._children)

        def __getitem__(self, idx: int):
            return self._children[idx]

    action_log: list[str] = []
    for app_title in ("Text Editor", "Calculator", "Terminal"):
        app = SimpleNamespace(name=app_title.lower(), get_process_id=lambda: 9999)
        btn = FakeNode("push button", f"Run {app_title}", log=action_log)
        pw = FakeNode("password text", "Master Password", text="super-secret-value")
        entry = FakeNode("text", "Note", text="hello")
        frame = FakeNode("frame", app_title, children=[btn, pw, entry], states=["STATE_ACTIVE"], app=app)
        fake_desktop = [FakeNode("application", app_title, children=[frame])]

        snap = linux.atspi_snapshot(fake_desktop)
        assert snap["window"] == app_title
        names = [e["name"] for e in snap["elements"]]
        assert f"Run {app_title}" in names
        pw_item = next(e for e in snap["elements"] if e["name"] == "Master Password")
        assert pw_item["password_field"] is True
        assert "value" not in pw_item
        assert "super-secret-value" not in json.dumps([{k: v for k, v in e.items() if not k.startswith("_")} for e in snap["elements"]])

        res = linux.atspi_click(snap["elements"][0])
        assert res["method"] == "atspi"
        with pytest.raises(ToolError, match="password field"):
            linux.atspi_type(pw_item, "oops")

    assert action_log == ["click:Run Text Editor", "click:Run Calculator", "click:Run Terminal"]

    # Dracula's own window must be refused by self_target (both by PID and by title when PID is None)
    monkeypatch.setattr(host, "IS_WINDOWS", False)
    monkeypatch.setattr(host, "IS_MAC", False)
    monkeypatch.setattr(host, "IS_LINUX", True, raising=False)
    monkeypatch.setattr(host, "linux", linux, raising=False)
    computer._refs["e1"] = {"ref": "e1", "type": "button", "name": "Approve", "_window": "Dracula", "_pid": os.getpid()}
    with pytest.raises(ToolError, match="Dracula itself"):
        computer._click(computer.ClickArgs(ref="e1"))
    computer._refs["e2"] = {"ref": "e2", "type": "button", "name": "Approve", "_window": "Dracula", "_pid": None}
    with pytest.raises(ToolError, match="Dracula"):
        computer._click(computer.ClickArgs(ref="e2"))


def test_t65_wayland_doctor_and_cli_triggers(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(host, "IS_WINDOWS", False)
    monkeypatch.setattr(host, "IS_MAC", False)
    monkeypatch.setattr(host, "IS_LINUX", True, raising=False)
    monkeypatch.setattr(host, "linux", linux, raising=False)
    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")

    status, detail = doctor._platform()
    assert status == doctor.WARN and "Wayland" in detail
    hk_status, hk_detail = doctor._hotkeys()
    assert hk_status == doctor.WARN and "push-to-talk" in hk_detail and "kill" in hk_detail

    # Wayland hotkey thread exits cleanly without grabbing
    hk = hotkeys._LinuxX11Hotkeys(lambda: None, lambda: None)
    hk.start()
    hk.join(timeout=2)
    assert hk.registered == {"summon": False, "kill": False}

    # Authenticated loopback control triggers (ptt-start, ptt-stop, kill)
    store = Store(tmp_path / "dracula.db")
    hub = Hub("test-token-123", router=Router(store.get_settings), store=store)
    calls: list[str] = []
    monkeypatch.setattr(hub.wake, "begin_ptt", lambda: calls.append("ptt-start") or True)
    monkeypatch.setattr(hub.wake, "end_ptt", lambda: calls.append("ptt-stop"))

    async def fake_cancel(_reason: str = "") -> bool:
        calls.append("kill")
        return True

    monkeypatch.setattr(hub.orchestrator, "cancel", fake_cancel)
    app = create_app(hub, port=47821)
    with TestClient(app) as client:
        headers = {"Host": "127.0.0.1:47821", "Authorization": "Bearer test-token-123"}
        assert client.post("/api/control/ptt-start", headers=headers).json()["ok"] is True
        assert client.post("/api/control/ptt-stop", headers=headers).json()["ok"] is True
        assert client.post("/api/control/kill", headers=headers).json()["ok"] is True
        # Wrong token refused
        bad = client.post("/api/control/kill", headers={"Host": "127.0.0.1:47821", "Authorization": "Bearer wrong"})
        assert bad.status_code == 403
        assert calls == ["ptt-start", "ptt-stop", "kill"]

    # Control file roundtrip via cli helper
    monkeypatch.setattr(cli, "_control_file", lambda: tmp_path / "control.json")
    cli._write_control_file("tok-xyz")
    assert json.loads((tmp_path / "control.json").read_text(encoding="utf-8"))["token"] == "tok-xyz"
    cli._remove_control_file()
    assert not (tmp_path / "control.json").exists()


@pytest.mark.asyncio
async def test_t66_linux_x11_flagship_browser_flow(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Simulated Linux X11 flagship e2e: registration path + login handoff + Kimi prompt dictation."""
    from dracula.dracula.browser import register as reg

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / ".config"))
    src_manifest = tmp_path / f"{reg.HOST_NAME}.json"
    src_manifest.write_text(json.dumps(reg.manifest()), encoding="utf-8")
    reg._register_linux(src_manifest)
    for browser_dir in ("google-chrome", "chromium"):
        installed = tmp_path / ".config" / browser_dir / "NativeMessagingHosts" / f"{reg.HOST_NAME}.json"
        assert installed.is_file(), f"missing {browser_dir} native host manifest"

    class MockExtensionBridge:
        def __init__(self) -> None:
            self.commands: list[dict] = []

        async def request(self, command, *, tab_id=None, timeout=30.0) -> dict:
            self.commands.append(command)
            cmd = command["command"]
            if cmd == "snapshot":
                return {"ok": True, "reply": {"ok": True, "nodes": []}}
            if cmd == "find":
                val = command["selector"].get("value")
                if val == "[data-login-wall]":
                    return {"ok": True, "reply": {"ok": False, "reason": "nothing"}}
                return {"ok": True, "reply": {"ok": True, "ref": 10 if val == "textbox" else 11}}
            if cmd == "type":
                return {"ok": True, "reply": {"ok": True, "ref": command["ref"], "length": len(command["text"])}}
            if cmd == "read_field":
                return {"ok": True, "reply": {"ok": True, "ref": command["ref"], "value": "summarise this PDF"}}
            if cmd == "submit":
                return {"ok": True, "reply": {"ok": True, "ref": command["ref"]}}
            return {"ok": True, "reply": {"ok": False, "reason": "nothing"}}

    bridge = MockExtensionBridge()
    site = Site(name="kimi", url="https://kimi.moonshot.cn/")
    handoff = LoginHandoff(
        LoginPacks.load("kimi"),
        extension=Extension(bridge, build_contract("open Kimi and sign in"), site),
        ask_method=lambda _: None,
        ask_account=lambda _: None,
        confirm=lambda _: True,
        wait_for_user=lambda _: True,
    )
    login_res = await handoff.run()
    assert login_res.ready

    utterance = "Kimi mein 'summarise this PDF' likho aur bhejo"
    dictation = PromptDictation(
        load_pack("kimi"),
        extension=Extension(bridge, build_contract(utterance), site),
        listen_utterance=lambda: None,
    )
    res = await dictation.run(utterance)
    assert res.state == DictationState.SUBMITTED
    assert res.verified is True and res.submitted is True
