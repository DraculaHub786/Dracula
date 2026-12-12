"""T10.8: manifest and post-action verifiers for expanded §7.2 skills."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dracula.tools.registry import OFFERED

REQUIRED_MANIFEST_KEYS = {"name", "category", "tier", "tools", "verifier", "phrases"}


@dataclass(frozen=True)
class SkillVerification:
    ok: bool
    reason: str


def _verify_brightness(result: Any) -> SkillVerification:
    if isinstance(result, dict) and "brightness" in result:
        return SkillVerification(True, f"brightness={result['brightness']}")
    return SkillVerification(False, "missing brightness field in tool output")


def _verify_screenshot(result: Any) -> SkillVerification:
    if isinstance(result, dict) and result.get("path") and Path(str(result["path"])).is_file():
        return SkillVerification(True, f"saved screenshot {result['path']}")
    return SkillVerification(False, "screenshot file missing after clip_capture")


def _verify_timers(result: Any) -> SkillVerification:
    if isinstance(result, dict) and ("timer_id" in result or "timers" in result):
        return SkillVerification(True, "timer state verified")
    return SkillVerification(False, "unexpected timer output")


def _verify_notes(result: Any) -> SkillVerification:
    if isinstance(result, dict) and ("saved" in result or "notes" in result):
        return SkillVerification(True, "note store verified")
    return SkillVerification(False, "unexpected note output")


def _verify_weather(result: Any) -> SkillVerification:
    if isinstance(result, dict) and ("location" in result or "current" in result or "temp_c" in result or "condition" in result):
        return SkillVerification(True, "weather payload verified")
    return SkillVerification(False, "empty or invalid weather payload")


def _verify_git_status(result: Any) -> SkillVerification:
    if isinstance(result, dict) and "output" in result and "returncode" in result:
        return SkillVerification(True, f"git rc={result['returncode']}")
    return SkillVerification(False, "missing git status output/returncode")


_SKILL_VERIFIERS: dict[str, Callable[[Any], SkillVerification]] = {
    "brightness": _verify_brightness,
    "screenshot": _verify_screenshot,
    "timers": _verify_timers,
    "notes": _verify_notes,
    "weather": _verify_weather,
    "git_status": _verify_git_status,
}


def verify_skill_manifest(skill_dir: Path) -> dict[str, Any]:
    """Validate a bundled `skills/<name>/` manifest and SKILL.md against §7.2 requirements."""
    manifest_path = skill_dir / "manifest.json"
    skill_md = skill_dir / "SKILL.md"
    if not manifest_path.is_file() or not skill_md.is_file():
        raise FileNotFoundError(f"{skill_dir.name} must contain both manifest.json and SKILL.md")
    data: dict[str, Any] = json.loads(manifest_path.read_text(encoding="utf-8"))
    missing = REQUIRED_MANIFEST_KEYS - set(data)
    if missing:
        raise ValueError(f"{skill_dir.name} manifest missing keys: {sorted(missing)}")
    skill_tools = data["tools"]
    if not isinstance(skill_tools, list) or not skill_tools:
        raise ValueError(f"{skill_dir.name} must list at least one allowlisted tool")
    unoffered = [t for t in skill_tools if t not in OFFERED]
    if unoffered:
        raise ValueError(f"{skill_dir.name} references non-allowlisted tools: {unoffered}")
    phrases = data["phrases"]
    for lang in ("en", "hi"):
        if len(phrases.get(lang, [])) < 3:
            raise ValueError(f"{skill_dir.name} needs >=3 {lang} phrases")
    return data


def verify_skill_output(skill_name: str, result: Any) -> SkillVerification:
    """Run the skill's post-execution verifier on a tool output dict."""
    fn = _SKILL_VERIFIERS.get(skill_name)
    if fn is None:
        return SkillVerification(False, f"no verifier registered for skill {skill_name!r}")
    return fn(result)
