# path: tests/dracula/test_stage10_skill_expansion.py
"""Stage 10 (T10.8): §7.2 skill expansion manifests, verifiers, en/hi phrases, and per-OS checks."""

from __future__ import annotations

import subprocess
from types import SimpleNamespace

import pytest

from dracula.config import ROOT
from dracula.dracula.contract import build_contract
from dracula.dracula.gate import check as check_gate
from dracula.dracula.nlu import Engine, load_all
from dracula.dracula.skill_verify import verify_skill_manifest, verify_skill_output
from dracula.tools import (
    dev_tools,
    note_tools,
    quick_settings_tools,
    screenshot_tools,
    timer_tools,
    weather_tools,
)
from dracula.tools.registry import OFFERED, effects_for

EXPECTED_SKILLS = ("brightness", "screenshot", "timers", "notes", "weather", "git_status")


def test_t108_all_expanded_skills_have_valid_manifests_and_en_hi_nlu_routes() -> None:
    engine = Engine(load_all(OFFERED))
    skills_root = ROOT / "skills"
    assert skills_root.is_dir()

    for skill_name in EXPECTED_SKILLS:
        manifest = verify_skill_manifest(skills_root / skill_name)
        allowed_tools = set(manifest["tools"])
        for lang in ("en", "hi"):
            phrases = manifest["phrases"][lang]
            assert len(phrases) >= 3
            for phrase in phrases:
                match = engine.match(phrase)
                assert match is not None, f"{skill_name} ({lang}) failed NLU match: {phrase!r}"
                assert match.tool in allowed_tools, f"{phrase!r} routed to {match.tool}, expected {allowed_tools}"
                contract = build_contract(phrase)
                verdict = check_gate(contract, match.tool, effects_for(match.tool))
                assert verdict.allowed, f"{skill_name} ({lang}) phrase {phrase!r} blocked by gate: {verdict.reason}"


@pytest.mark.asyncio
async def test_t108_per_os_brightness_and_skill_verifiers(monkeypatch, tmp_path) -> None:
    # Windows branch of brightness_get
    monkeypatch.setattr(quick_settings_tools.host, "IS_MAC", False)
    monkeypatch.setattr(quick_settings_tools.host, "IS_LINUX", False)
    monkeypatch.setattr(quick_settings_tools, "_ps", lambda cmd: "75")
    win_res = await quick_settings_tools.brightness_get(quick_settings_tools.BrightnessGetArgs())
    assert verify_skill_output("brightness", win_res).ok

    # Linux branch of brightness_get
    monkeypatch.setattr(quick_settings_tools.host, "IS_LINUX", True)
    monkeypatch.setattr(
        quick_settings_tools.host,
        "linux",
        SimpleNamespace(get_brightness=lambda: 60),
        raising=False,
    )
    linux_res = await quick_settings_tools.brightness_get(quick_settings_tools.BrightnessGetArgs())
    assert verify_skill_output("brightness", linux_res).ok

    # Screenshot verifier (mocked capture writing real temp PNG)
    fake_png = tmp_path / "shot.png"
    fake_png.write_bytes(b"\x89PNG\r\n\x1a\n")
    monkeypatch.setattr(screenshot_tools, "_capture", lambda region: fake_png)
    monkeypatch.setattr(screenshot_tools, "_load_index", list)
    monkeypatch.setattr(screenshot_tools, "_save_index", lambda entries: None)
    shot_res = await screenshot_tools.clip_capture(screenshot_tools.CaptureArgs(region="full"))
    assert verify_skill_output("screenshot", shot_res).ok

    # Timers
    t_res = await timer_tools.timer_set(timer_tools.TimerSetArgs(duration="5s", label="tea"))
    assert verify_skill_output("timers", t_res).ok
    await timer_tools.timer_cancel(timer_tools.TimerCancelArgs(timer_id=t_res["timer_id"]))

    # Notes (isolated temp notes file)
    notes_file = tmp_path / "notes.json"
    monkeypatch.setattr(note_tools, "_NOTES_FILE", notes_file, raising=False)
    monkeypatch.setattr(note_tools, "_load", list)
    monkeypatch.setattr(note_tools, "_save", lambda entries: notes_file.write_text("[]", encoding="utf-8"))
    n_res = await note_tools.note_add(note_tools.NoteAddArgs(text="ship stage 10"))
    assert verify_skill_output("notes", n_res).ok

    # Weather (mocked network fetch)
    monkeypatch.setattr(weather_tools, "_fetch_weather", lambda loc, units: {"location": loc, "temp_c": 25})
    w_res = await weather_tools.weather_get(weather_tools.WeatherArgs(location="Delhi"))
    assert verify_skill_output("weather", w_res).ok

    # Git status (mocked subprocess across OS)
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **kw: SimpleNamespace(stdout="## dracula\n", returncode=0),
    )
    g_res = await dev_tools.git_status(dev_tools.GitStatusArgs(path=str(tmp_path)))
    assert verify_skill_output("git_status", g_res).ok
