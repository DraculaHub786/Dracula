"""Phase C9 final verification tests: onboarding completeness, packaging/uninstaller,
DEC-021 update policy, and README/STATUS factual parity.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

from dracula import tools
from dracula.tools import registry

ROOT = Path(__file__).resolve().parents[2]


def _load_uninstall():
    spec = importlib.util.spec_from_file_location("c9_uninstall", ROOT / "scripts" / "uninstall.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_c9_onboarding_wizard_steps_and_no_legacy_name() -> None:
    """C9.2: first-run wizard covers name, privacy, provider, voice/orb, browser, theme, ready."""
    ob = (ROOT / "ui" / "src" / "Onboarding.tsx").read_text(encoding="utf-8")
    assert "J.A.R.V.I.S" not in ob
    assert "9 LLM providers" in ob
    for step_id in ("'welcome'", "'name'", "'privacy'", "'provider'", "'voice'", "'browser'", "'theme'", "'ready'"):
        assert step_id in ob, f"missing onboarding step {step_id}"
    assert "onboarding_complete: true" in ob
    assert "voice: { language: selected }" in ob
    assert "Test Microphone" in ob


def test_c9_packaging_specs_and_clean_uninstall(tmp_path: Path) -> None:
    """C9.1 & C9.3: installers/specs exist, DEC-021 recorded, and uninstall removes temp state."""
    for rel in (
        "packaging/windows.spec",
        "packaging/linux.spec",
        "packaging/build_windows.ps1",
        "packaging/build_linux.sh",
        "packaging/dracula.desktop",
        "packaging/io.dracula.assistant.metainfo.xml",
        "scripts/install_linux.py",
        "scripts/uninstall.py",
    ):
        assert (ROOT / rel).is_file(), f"missing packaging artefact {rel}"

    dec = (ROOT / "docs" / "DECISIONS.md").read_text(encoding="utf-8")
    assert "DEC-021" in dec

    uninstall_mod = _load_uninstall()
    data_dir = tmp_path / "dracula_data"
    data_dir.mkdir()
    (data_dir / "settings.json").write_text("{}", encoding="utf-8")
    autostart = tmp_path / "dracula.desktop"
    autostart.write_text("[Desktop Entry]\n", encoding="utf-8")
    host_file = tmp_path / "com.dracula.host.json"
    host_file.write_text("{}", encoding="utf-8")

    dry_actions = uninstall_mod.uninstall_dracula(
        data_dir=data_dir,
        autostart_desktop=autostart,
        native_host_files=(host_file,),
        dry_run=True,
        platform="linux",
    )
    assert len(dry_actions) == 3
    assert data_dir.exists() and autostart.exists() and host_file.exists()

    actions = uninstall_mod.uninstall_dracula(
        data_dir=data_dir,
        autostart_desktop=autostart,
        native_host_files=(host_file,),
        dry_run=False,
        platform="linux",
    )
    assert len(actions) == 3
    assert not data_dir.exists() and not autostart.exists() and not host_file.exists()


def test_c9_readme_tool_counts_and_honest_limits() -> None:
    """C9.4 / R4.1: README & TOOLS.md match live registry across Windows/Linux and document limits."""
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    offered = len(registry.OFFERED)
    registered = len(tools.REGISTRY)
    assert f"{offered} allowlisted tools" in readme
    assert str(registered) in readme

    spec = importlib.util.spec_from_file_location("gen_readme_counts", ROOT / "scripts" / "gen_readme_counts.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.main(["--check"]) == 0

    for limit_marker in ("Wayland", "UAC", "beta", "LICENSE"):
        assert limit_marker in readme, f"README missing honest limitation marker: {limit_marker}"
