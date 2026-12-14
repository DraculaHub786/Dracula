"""Verification suites for R5–R9 release-gate behaviors."""

from __future__ import annotations

import socket
from typing import Any

import httpx2 as httpx
import pytest

from dracula import speech
from dracula.config import DEFAULT_SETTINGS, ROOT
from dracula.providers.base import Completion, TextDelta
from dracula.providers.router import Router


def _local_settings() -> dict[str, Any]:
    s = dict(DEFAULT_SETTINGS)
    s["privacy_mode"] = "local"
    s["voice"] = {**DEFAULT_SETTINGS["voice"], "stt_engine": "gemini", "tts_engine": "edge_tts"}
    return s


@pytest.mark.asyncio
async def test_r53_privacy_local_makes_zero_non_loopback_outbound_connections(monkeypatch: pytest.MonkeyPatch) -> None:
    """R5.3: privacy_mode='local' blocks all cloud LLM, STT, and TTS/EdgeTTS outbound sockets."""
    outbound_targets: list[str] = []
    real_create_conn = socket.create_connection

    def _guard_socket(address: tuple[str, int], *args: Any, **kwargs: Any):
        host = str(address[0])
        if host not in ("127.0.0.1", "localhost", "::1"):
            outbound_targets.append(f"socket://{host}:{address[1]}")
            raise AssertionError(f"forbidden non-loopback socket connection: {host}:{address[1]}")
        return real_create_conn(address, *args, **kwargs)

    def _guard_httpx(self: httpx.Client, request: httpx.Request, *args: Any, **kwargs: Any):
        host = request.url.host or ""
        if host not in ("127.0.0.1", "localhost", "::1"):
            outbound_targets.append(str(request.url))
            raise AssertionError(f"forbidden outbound HTTP request: {request.url}")
        raise httpx.ConnectError("mock offline local port", request=request)

    monkeypatch.setattr(socket, "create_connection", _guard_socket)
    monkeypatch.setattr(httpx.Client, "send", _guard_httpx)

    router = Router(_local_settings)
    await router.probe()
    assert router.candidates() == []

    # Cloud STT / TTS / EdgeTTS are all blocked cleanly under privacy_mode="local"
    with pytest.raises(RuntimeError, match="local"):
        speech.transcribe(b"\x00\x00" * 320, "gemini", _local_settings(), language="en")
    with pytest.raises(RuntimeError, match="local|failed"):
        speech.synthesize("Hello", "edge_tts", _local_settings())
    assert outbound_targets == []


@pytest.mark.asyncio
async def test_r54_daily_token_cap_stops_subsequent_calls_deterministically() -> None:
    """R5.4: Router stops subsequent calls with kind='budget' once daily_token_cap is reached."""
    settings = {**DEFAULT_SETTINGS, "privacy_mode": "cloud", "routing": {**DEFAULT_SETTINGS["routing"], "daily_token_cap": 100}}
    call_count = 0

    class _FakeProvider:
        async def stream(self, _model: str, _sys: str, _msgs: list, _tools: list):
            nonlocal call_count
            call_count += 1
            yield TextDelta("ok")
            yield Completion(text="ok", stop="end", input_tokens=60, output_tokens=50)

        async def list_models(self) -> list[str]:
            return ["fake-model"]

        async def aclose(self) -> None:
            pass

    router = Router(
        lambda: settings,
        factory=lambda _s, _k: _FakeProvider(),  # type: ignore[arg-type,return-value]
        key_lookup=lambda _pid: "fake-key",
        daily_token_cap=100,
    )
    from dracula.providers.router import ProviderStatus

    router._status["gemini"] = ProviderStatus(
        id="gemini",
        label="Gemini",
        local=False,
        needs_key=True,
        has_key=True,
        key_help="",
        state="ok",
        model="fake-model",
    )

    # Call 1 succeeds and consumes 110 >= 100 tokens
    events = [ev async for ev in router.stream("sys", [{"role": "user", "content": "hi"}], [])]
    assert any(isinstance(e, Completion) for e in events)
    snap = router.budget_snapshot()
    assert snap["total_tokens"] == 110 and snap["exceeded"] is True

    # Call 2 is refused deterministically BEFORE calling provider
    with pytest.raises(Exception, match="Daily token cap reached") as exc_info:
        _ = [ev async for ev in router.stream("sys", [{"role": "user", "content": "again"}], [])]
    assert getattr(exc_info.value, "kind", "") == "budget"
    assert call_count == 1


def test_r55_local_model_doc_states_latency_accuracy_and_limits() -> None:
    doc = (ROOT / "docs" / "LOCAL_MODEL.md").read_text(encoding="utf-8")
    assert "5.0 s" in doc
    assert "80%" in doc
    assert "7B" in doc


# -- R6: Tool disposition audit, 5-step gated+verified run & Linux hotkey parity ---------------


def test_r61_every_dormant_tool_is_unresolvable_and_documented() -> None:
    """R6.1: Every tool in REGISTRY is documented in docs/TOOLS.md; dormant tools cannot resolve."""
    from dracula import tools
    from dracula.tools import registry

    doc = (ROOT / "docs" / "TOOLS.md").read_text(encoding="utf-8")
    for name in sorted(tools.REGISTRY):
        assert f"`{name}`" in doc, f"{name} missing from docs/TOOLS.md"
        if name not in registry.OFFERED and name not in registry.RESTRICTED:
            assert tools.resolve(name) is None, f"dormant tool {name} resolved unexpectedly"


@pytest.mark.asyncio
async def test_r63_five_step_orchestrator_progress_gate_and_verifier_stop(tmp_path: Any) -> None:
    """R6.3: 5-step batch emits (index, 5) progress, gates Tier 3 approval, verifies, and stops on fail."""
    import asyncio
    from pathlib import Path

    from dracula.orchestrator import Orchestrator
    from dracula.outcome_verify import OutcomeVerifier, VerificationResult
    from dracula.providers.base import ToolCall
    from dracula.providers.router import Route
    from dracula.store import Store

    store = Store(Path(tmp_path) / "r63.db")
    events: list[dict] = []
    turns = 0

    class _FiveStepRouter(Router):
        def __init__(self) -> None:
            super().__init__(store.get_settings)

        async def stream(self, _sys: str, _msgs: list, _schemas: list, role: str = "smart"):
            nonlocal turns
            turns += 1
            yield Route("fake", "fake-model")
            if turns == 1:
                yield Completion(
                    text="",
                    tool_calls=[
                        ToolCall("c1", "system_status", {}),
                        ToolCall("c2", "timer_set", {"duration": "60s", "label": "Tea"}),
                        ToolCall("c3", "timer_list", {}),
                        ToolCall("c4", "calendar_create", {"title": "Sync", "starts_at": "2026-12-15T10:00:00Z"}),
                        ToolCall("c5", "email_draft", {"to": ["a@example.com"], "subject": "Hi", "body": "Notes"}),
                    ],
                    stop="tool_use",
                )
            else:
                yield Completion(text="All 5 steps verified.", tool_calls=[], stop="end")

    async def _broadcast(m: dict) -> None:
        events.append(m)
        if m.get("type") == "approval.request":
            orch.resolve_approval(m["approval_id"], "allow", False)

    verifier = OutcomeVerifier()
    orch = Orchestrator(store, _FiveStepRouter(), _broadcast, verifier=verifier)
    try:
        await orch.submit("check system status, set timer, list timers, create calendar event, and draft email")
        for _ in range(100):
            if not orch.busy:
                break
            await asyncio.sleep(0.05)
        assert not orch.busy
        starts = [e for e in events if e.get("type") == "tool.start"]
        assert [(s["index"], s["total"]) for s in starts] == [(0, 5), (1, 5), (2, 5), (3, 5), (4, 5)]
        ends = [e for e in events if e.get("type") == "tool.end"]
        assert len(ends) == 5 and all(e["status"] == "ok" for e in ends)
        assert any(e.get("type") == "approval.request" for e in events)
        assert any(e.get("type") == "assistant.done" for e in events)

        # Now prove fail-closed mid-batch stop when step 3 verifier returns verified=False
        events2: list[dict] = []
        turns = 0
        fail_verifier = OutcomeVerifier()

        async def _fail_third(tool_name: str, _args: dict, _res: Any) -> VerificationResult:
            if tool_name == "timer_list":
                return VerificationResult(False, 1.0, "Simulated step-3 mismatch")
            return VerificationResult(True, 0.9, "ok")

        fail_verifier.register_verifier("timer_list", _fail_third)

        async def _broadcast2(m: dict) -> None:
            events2.append(m)

        orch2 = Orchestrator(store, _FiveStepRouter(), _broadcast2, verifier=fail_verifier)
        await orch2.submit("check system status, set timer, list timers, create calendar event, and draft email")
        for _ in range(100):
            if not orch2.busy:
                break
            await asyncio.sleep(0.05)
        assert not orch2.busy
        starts2 = [e for e in events2 if e.get("type") == "tool.start"]
        assert [s["tool"] for s in starts2] == ["system_status", "timer_set", "timer_list"]
    finally:
        store.close()


def test_r64_linux_x11_hotkey_bindings_and_wayland_refusal(monkeypatch: pytest.MonkeyPatch) -> None:
    """R6.4: Linux X11 binds Ctrl+Alt+J/BackSpace via libX11; Wayland cleanly declines grabbing."""
    import ctypes
    from types import SimpleNamespace

    from dracula import hotkeys
    from dracula.host import _linux

    # Wayland exits immediately without calling libX11
    monkeypatch.setattr(_linux, "is_wayland", lambda: True)
    hk_wl = hotkeys._LinuxX11Hotkeys(lambda: None, lambda: None)
    hk_wl.start()
    hk_wl.join(timeout=2.0)
    assert hk_wl.registered == {"summon": False, "kill": False}

    # X11 grabs keysyms 0x006A ('j') and 0xFF08 ('BackSpace') cleanly and ungrabs on stop()
    monkeypatch.setattr(_linux, "is_wayland", lambda: False)
    monkeypatch.setenv("DISPLAY", ":99")
    grabs: list[tuple[str, int]] = []

    class _Func:
        def __init__(self, fn):
            self._fn = fn
            self.argtypes = None
            self.restype = None

        def __call__(self, *args):
            return self._fn(*args)

    fake_x11 = SimpleNamespace(
        XOpenDisplay=_Func(lambda _d: 12345),
        XDefaultRootWindow=_Func(lambda _d: 99),
        XKeysymToKeycode=_Func(lambda _d, sym: 44 if sym == 0x006A else 22),
        XGrabKey=_Func(lambda _d, kc, m, *_a: grabs.append(("grab", kc))),
        XUngrabKey=_Func(lambda _d, kc, m, *_a: grabs.append(("ungrab", kc))),
        XPending=_Func(lambda _d: 0),
        XNextEvent=_Func(lambda _d, _ev: 0),
        XCloseDisplay=_Func(lambda _d: grabs.append(("close", 0))),
    )
    monkeypatch.setattr(ctypes, "CDLL", lambda _name: fake_x11)
    hk_x11 = hotkeys._LinuxX11Hotkeys(lambda: None, lambda: None)
    hk_x11.start()
    for _ in range(30):
        if all(hk_x11.registered.values()):
            break
        import time

        time.sleep(0.02)
    assert hk_x11.registered == {"summon": True, "kill": True}
    hk_x11.stop()
    hk_x11.join(timeout=2.0)
    assert any(op == "grab" and kc == 44 for op, kc in grabs)
    assert any(op == "ungrab" and kc == 22 for op, kc in grabs)
    assert ("close", 0) in grabs


# -- R7: Cross-platform installer artifact & clean-removal generation check ----------------------


def test_r7_linux_installer_creates_unit_desktop_metainfo_and_icons_cleanly(tmp_path: Any) -> None:
    """R7.3 prep: install_linux writes valid systemd unit, desktop, metainfo & hicolor icons in temp HOME."""
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location("install_linux", ROOT / "scripts" / "install_linux.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    tmp = Path(tmp_path)
    cfg_home = tmp / "config"
    data_home = tmp / "share"
    res = mod.install_linux(config_home=cfg_home, data_home=data_home, enable_autostart=True, install_icons=True)
    unit_path = Path(res["systemd_unit"])
    assert unit_path.is_file()
    svc_txt = unit_path.read_text(encoding="utf-8")
    assert "Restart=on-failure" in svc_txt and "WatchdogSec=30" in svc_txt
    assert (cfg_home / "autostart" / "dracula.desktop").is_file()
    assert (data_home / "applications" / "dracula.desktop").is_file()
    assert (data_home / "metainfo" / "io.dracula.assistant.metainfo.xml").is_file()
    assert (data_home / "icons" / "hicolor" / "256x256" / "apps" / "dracula.png").is_file()


