# path: tests/dracula/test_phase_c0.py
"""Phase C0 completion checks (C0.1, C0.2, C0.5, C0.6, C0.7, C0.8, C0.10)."""

from __future__ import annotations

import importlib
import json
import logging
import pkgutil
import sys
import tomllib
from pathlib import Path

import httpx2
import pytest

import dracula
from dracula import __main__ as cli
from dracula.config import ROOT
from dracula.dracula.integrations import BrowserUseAdapter, UFO2Adapter
from dracula.tools import computer, music_tools, weather_tools, youtube_tools
from dracula.tools.registry import ToolError


def test_c01_weather_get_uses_httpx2_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        if "geocoding-api.open-meteo.com" in str(request.url):
            return httpx2.Response(200, json={"results": [{"latitude": 28.6, "longitude": 77.2, "name": "Delhi", "country": "IN"}]})
        return httpx2.Response(
            200,
            json={
                "current": {"temperature_2m": 24, "relative_humidity_2m": 50, "apparent_temperature": 24, "wind_speed_10m": 8, "weather_code": 0},
                "daily": {"time": ["2026-12-13"], "temperature_2m_max": [26], "temperature_2m_min": [12], "weather_code": [0], "precipitation_probability_max": [0]},
            },
        )

    transport = httpx2.MockTransport(handler)
    real_client = httpx2.Client
    monkeypatch.setattr(httpx2, "Client", lambda *a, **kw: real_client(transport=transport, **kw))
    out = weather_tools._fetch_weather("Delhi", "metric")
    assert out["location"] == "Delhi, IN"
    assert out["current"]["condition"] == "Clear sky"


def test_c01_all_dracula_modules_import_without_missing_core_deps() -> None:
    pkg_dir = Path(dracula.__file__).resolve().parent
    failures: list[str] = []
    for mod in pkgutil.walk_packages([str(pkg_dir)], prefix="dracula."):
        # Windows-only/macOS-only platform modules import OS frameworks guarded by host checks.
        if mod.name.endswith(("._windows", "._macos", ".mcp_oauth")) and (
            (mod.name.endswith("._windows") and sys.platform != "win32")
            or (mod.name.endswith("._macos") and sys.platform != "darwin")
        ):
            continue
        try:
            importlib.import_module(mod.name)
        except Exception as exc:  # pragma: no cover - assertion prints all failures
            failures.append(f"{mod.name}: {type(exc).__name__}: {exc}")
    assert not failures, "\n".join(failures)


def test_c02_pyproject_declares_core_and_extras_and_requirements_in_sync() -> None:
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    core = "\n".join(data["project"]["dependencies"])
    assert "pyyaml" in core
    extras = data["project"]["optional-dependencies"]
    assert set(extras) >= {"wake", "ocr", "docs", "media", "telephony", "tray", "tts-local", "cloud-speech", "telegram", "all"}

    import importlib.util
    spec = importlib.util.spec_from_file_location("gen_requirements", ROOT / "scripts" / "gen_requirements.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.main(["--check"]) == 0


def test_c02_missing_yt_dlp_raises_tool_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "yt_dlp", None)
    with pytest.raises(ToolError, match="media"):
        music_tools._ytmusic_search("lofi", 3, "song")
    with pytest.raises(ToolError, match="media"):
        youtube_tools._search("python", 3)


def test_c05_specialist_adapters_isolate_active_pids() -> None:
    a = BrowserUseAdapter()
    b = BrowserUseAdapter()
    u = UFO2Adapter()
    assert a._active_pids is not b._active_pids
    assert a._active_pids is not u._active_pids


def test_c06_linux_hotkey_classification_and_refusals(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(computer.host, "IS_MAC", False)
    monkeypatch.setattr(computer.host, "IS_WINDOWS", False)
    monkeypatch.setattr(computer.host, "IS_LINUX", True)

    for lock in ("super+l", "win+l", "ctrl+alt+l"):
        tier, _ = computer._classify_hotkey(computer.HotkeyArgs(keys=lock))
        assert tier == computer.Tier.T1

    assert computer._classify_hotkey(computer.HotkeyArgs(keys="ctrl+s"))[0] == computer.Tier.T2

    for bad in ("ctrl+alt+f1", "ctrl+alt+f12", "ctrl+alt+backspace", "ctrl+alt+delete", "ctrl+banana"):
        with pytest.raises(ToolError):
            computer._classify_hotkey(computer.HotkeyArgs(keys=bad))


def test_c07_version_single_source_across_python_and_ui() -> None:
    py_ver = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    ui_ver = json.loads((ROOT / "ui" / "package.json").read_text(encoding="utf-8"))["version"]
    assert dracula.__version__ == py_ver == ui_ver


def test_c08_json_log_formatter_emits_valid_redacted_json() -> None:
    fmt = cli._JsonFormatter()
    filt = cli._RedactFilter()
    record = logging.LogRecord(
        name="dracula",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="Token sk-secretvalue1234567890 failed for 'quoted'\nnewline",
        args=(),
        exc_info=None,
    )
    filt.filter(record)
    line = fmt.format(record)
    parsed = json.loads(line)
    assert parsed["logger"] == "dracula"
    assert parsed["level"] == "INFO"
    assert "sk-secretvalue1234567890" not in parsed["msg"]


def test_c10_obsolete_root_stubs_removed() -> None:
    for removed in ("placefiles.py", "SPEC.md", "initial task.md"):
        assert not (ROOT / removed).exists()


def test_c09_doctor_warns_instead_of_failing_on_headless_audio_keyring(monkeypatch: pytest.MonkeyPatch) -> None:
    import keyring
    import sounddevice
    from keyring.errors import KeyringLocked, NoKeyringError

    from dracula import doctor

    class _FailKeyring:
        pass

    monkeypatch.setattr(keyring, "get_keyring", lambda: _FailKeyring())
    for exc_cls in (NoKeyringError, KeyringLocked):
        monkeypatch.setattr(keyring, "set_password", lambda *a, _c=exc_cls: (_ for _ in ()).throw(_c("none")))
        status, detail = doctor._keystore()
        assert status == doctor.WARN and "keyring" in detail.lower()

    monkeypatch.setattr(sounddevice, "query_devices", lambda: (_ for _ in ()).throw(sounddevice.PortAudioError("no ALSA")))
    mic_status, mic_detail = doctor._microphone()
    assert mic_status == doctor.WARN and "unavailable" in mic_detail.lower()
