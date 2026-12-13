"""T8.5: drafted user skills in `skills_user/` that require explicit approval before loading."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .sandbox import SkillSandboxResult, run_sandboxed_skill


@dataclass(frozen=True)
class DraftedSkill:
    name: str
    directory: Path
    description: str
    approved: bool
    signed: str  # "unsigned" for user-drafted skills


def _safe_slug(name: str) -> str:
    slug = re.sub(r"[^a-z0-9_-]", "_", name.strip().lower()).strip("_")
    if not slug:
        raise ValueError("skill name must contain alphanumeric characters")
    return slug[:40]


def draft_skill(
    skills_user_dir: Path,
    *,
    name: str,
    description: str,
    triggers: list[str],
    code: str,
    test_code: str,
) -> DraftedSkill:
    """Write a drafted skill and its tests into `skills_user/`, always marked unapproved and unsigned."""
    slug = _safe_slug(name)
    skill_dir = skills_user_dir / slug
    skill_dir.mkdir(parents=True, exist_ok=True)

    meta = {
        "name": name,
        "slug": slug,
        "description": description,
        "triggers": triggers,
        "approved": False,
        "signed": "unsigned",
    }
    (skill_dir / "manifest.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    (skill_dir / "SKILL.md").write_text(
        f"# {name}\nDescription: {description}\nTrigger: {', '.join(triggers)}\nSigned: unsigned\nApproved: false\n",
        encoding="utf-8",
    )
    (skill_dir / "skill.py").write_text(code, encoding="utf-8")
    (skill_dir / "test_skill.py").write_text(test_code, encoding="utf-8")
    return DraftedSkill(name=name, directory=skill_dir, description=description, approved=False, signed="unsigned")


def approve_skill(skills_user_dir: Path, name: str) -> DraftedSkill:
    """Mark a reviewed drafted skill as approved by the user."""
    slug = _safe_slug(name)
    manifest = skills_user_dir / slug / "manifest.json"
    if not manifest.is_file():
        raise FileNotFoundError(f"Drafted skill {name!r} not found.")
    data: dict[str, Any] = json.loads(manifest.read_text(encoding="utf-8"))
    data["approved"] = True
    manifest.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return DraftedSkill(
        name=str(data["name"]),
        directory=manifest.parent,
        description=str(data.get("description") or ""),
        approved=True,
        signed=str(data.get("signed") or "unsigned"),
    )


def load_approved_skills(skills_user_dir: Path) -> list[DraftedSkill]:
    """Return ONLY explicitly approved skills. Unapproved drafts are never loaded."""
    if not skills_user_dir.is_dir():
        return []
    loaded: list[DraftedSkill] = []
    for folder in sorted(skills_user_dir.iterdir()):
        manifest = folder / "manifest.json"
        if not folder.is_dir() or not manifest.is_file():
            continue
        data = json.loads(manifest.read_text(encoding="utf-8"))
        if data.get("approved") is not True:
            continue
        loaded.append(DraftedSkill(
            name=str(data["name"]),
            directory=folder,
            description=str(data.get("description") or ""),
            approved=True,
            signed=str(data.get("signed") or "unsigned"),
        ))
    return loaded


def execute_approved_skill(
    skills_user_dir: Path,
    name: str,
    payload: dict[str, Any] | None = None,
    *,
    timeout_s: float = 5.0,
    max_memory_mb: int = 256,
) -> SkillSandboxResult:
    """Execute an explicitly approved drafted skill inside the Stage 10 subprocess sandbox."""
    slug = _safe_slug(name)
    return run_sandboxed_skill(
        skills_user_dir / slug,
        payload,
        timeout_s=timeout_s,
        max_memory_mb=max_memory_mb,
    )
