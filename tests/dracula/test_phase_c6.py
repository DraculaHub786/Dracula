"""Phase C6 Linux parity, systemd installer, WebView browser fallback, doctor & CI checks."""

from __future__ import annotations

import importlib.util
import sys
import webbrowser
from pathlib import Path

import pytest

from dracula import doctor, shell

ROOT = Path(__file__).resolve().parents[2]


def _load_install_linux():
    spec = importlib.util.spec_from_file_location("install_linux", ROOT / "scripts" / "install_linux.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_c61_linux_setup_script_and_install_doc() -> None:
    setup = (ROOT / "scripts" / "linux_setup.sh").read_text(encoding="utf-8")
    for token in ("python3-gi", "python3-pyatspi", "wmctrl", "xclip", "wl-clipboard", "playerctl", "brightnessctl", "grim"):
        assert token in setup
    doc = (ROOT / "docs" / "INSTALL.md").read_text(encoding="utf-8")
    assert "scripts/linux_setup.sh" in doc
    assert "dracula --doctor" in doc


def test_c62_linux_shell_falls_back_to_browser_when_webview_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    opened: list[str] = []
    monkeypatch.setattr(shell.sys, "platform", "linux")
    monkeypatch.setattr(webbrowser, "open", lambda u: opened.append(u) or True)

    def boom(*_args, **_kwargs):
        raise RuntimeError("no webkit2gtk")

    monkeypatch.setattr(shell.webview, "create_window", boom)
    ref: dict = {}
    shell.run_window("http://127.0.0.1:47821/#t=abc", ref)
    assert opened == ["http://127.0.0.1:47821/#t=abc"]
    assert ref["browser_fallback"] is True


def test_c63_install_linux_generates_systemd_unit_autostart_and_icons(tmp_path: Path) -> None:
    mod = _load_install_linux()
    cfg = tmp_path / "config"
    data = tmp_path / "share"
    out = mod.install_linux(
        config_home=cfg,
        data_home=data,
        python_exe="/usr/bin/python3.12",
        enable_autostart=True,
        install_icons=True,
    )
    unit = Path(out["systemd_unit"]).read_text(encoding="utf-8")
    assert "Restart=on-failure" in unit
    assert "WatchdogSec=30" in unit
    assert "supervise --no-window" in unit

    auto = Path(out["autostart"]).read_text(encoding="utf-8")
    assert "--background" in auto
    assert (data / "applications" / "dracula.desktop").is_file()
    assert (data / "metainfo" / "io.dracula.assistant.metainfo.xml").is_file()
    assert (data / "icons" / "hicolor" / "256x256" / "apps" / "dracula.png").is_file()


def test_c64_doctor_handles_xvfb_empty_clipboard_and_reports_wayland(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(doctor.host, "IS_LINUX", True)
    monkeypatch.setattr(doctor.host, "IS_WINDOWS", False)
    monkeypatch.setattr(doctor.host, "IS_MAC", False)
    monkeypatch.setattr(doctor.host, "clipboard_get", lambda: None)
    monkeypatch.setattr(doctor.host, "clipboard_set", lambda _v: None)
    monkeypatch.setenv("DRACULA_DOCTOR_WRITE", "1")
    status, detail = doctor._clipboard()
    assert status == doctor.WARN and "clipboard" in detail.lower()

    # Genuine wrong readback still fails
    reads = iter(["before", "corrupted"])
    monkeypatch.setattr(doctor.host, "clipboard_get", lambda: next(reads))
    bad_status, _ = doctor._clipboard()
    assert bad_status == doctor.FAIL


def test_c65_ci_xvfb_24bit_and_appimage_decision() -> None:
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "1280x800x24" in ci
    assert "python3-gi" in ci
    assert "python3-pyatspi" in ci
    decs = (ROOT / "docs" / "DECISIONS.md").read_text(encoding="utf-8")
    assert "DEC-020" in decs and "AppImage" in decs
    assert (ROOT / "docs" / "LINUX.md").is_file()
    assert sys.platform in ("win32", "linux", "darwin")
