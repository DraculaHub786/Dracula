"""Extract and set up local specialist environments from the repository's bundled ZIP archives."""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import zipfile
from dataclasses import dataclass
from pathlib import Path

from dracula.config import ROOT


@dataclass(frozen=True)
class LocalArchiveSpec:
    name: str
    zip_name: str
    inner_prefix: str
    dest_dir: Path
    role: str
    licence: str
    installable: bool = True


ARCHIVES: tuple[LocalArchiveSpec, ...] = (
    LocalArchiveSpec(
        name="browser-use",
        zip_name="browser-use-main.zip",
        inner_prefix="browser-use-main/",
        dest_dir=ROOT / "external" / "browser-use",
        role="Isolated Browser Use 1.0.12 worker source",
        licence="MIT",
        installable=True,
    ),
    LocalArchiveSpec(
        name="ufo2",
        zip_name="UFO-main.zip",
        inner_prefix="UFO-main/",
        dest_dir=ROOT / "external" / "UFO",
        role="Isolated Microsoft UFO² Windows worker source",
        licence="MIT",
        installable=True,
    ),
    LocalArchiveSpec(
        name="ultron",
        zip_name="ULTRON-main.zip",
        inner_prefix="ULTRON-main-main/",
        dest_dir=ROOT / "external" / "ULTRON",
        role="Design reference (schema hygiene & URL cleanup already implemented cleanly)",
        licence="Reference archive",
        installable=False,
    ),
    LocalArchiveSpec(
        name="01",
        zip_name="01-main.zip",
        inner_prefix="01-main/",
        dest_dir=ROOT / "external" / "01",
        role="Inspected & rejected per DEC-012 (AGPL-3.0; Python <3.12); unpacked for offline inspection only",
        licence="AGPL-3.0",
        installable=False,
    ),
)


def extract_archive(spec: LocalArchiveSpec, *, force: bool = False) -> Path:
    """Extract one bundled repository ZIP into `external/` cleanly without flattening subtrees."""
    zip_path = ROOT / spec.zip_name
    if not zip_path.is_file():
        raise FileNotFoundError(f"Bundled archive not found: {zip_path}")
    if spec.dest_dir.exists() and any(spec.dest_dir.iterdir()):
        if not force:
            return spec.dest_dir
        shutil.rmtree(spec.dest_dir)
    spec.dest_dir.mkdir(parents=True, exist_ok=True)
    dest_resolved = spec.dest_dir.resolve()
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            rel = info.filename.removeprefix(spec.inner_prefix)
            if not rel or rel.endswith("/"):
                continue
            target = (spec.dest_dir / rel).resolve()
            if dest_resolved not in target.parents and target != dest_resolved:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, target.open("wb") as dst:
                shutil.copyfileobj(src, dst)
    return spec.dest_dir


def extract_all(*, force: bool = False) -> dict[str, Path]:
    """Unpack every bundled local ZIP archive present in the repository root."""
    out: dict[str, Path] = {}
    for spec in ARCHIVES:
        if (ROOT / spec.zip_name).is_file():
            out[spec.name] = extract_archive(spec, force=force)
    return out


def _uv_bin() -> str:
    return shutil.which("uv") or "uv"


def install_browser_use(venv_dir: Path | None = None) -> None:
    """Create `.venv-browser-use` and install dependencies + local `external/browser-use`."""
    extract_archive(ARCHIVES[0])
    target_venv = venv_dir or (ROOT / ".venv-browser-use")
    uv = _uv_bin()
    subprocess.run([uv, "venv", str(target_venv), "--python", "3.12"], cwd=ROOT, check=True)
    subprocess.run(
        [uv, "pip", "install", "--python", str(target_venv), "-r", str(ROOT / "requirements-browser-use.txt")],
        cwd=ROOT,
        check=True,
    )


def install_ufo2(venv_dir: Path | None = None) -> None:
    """Create `.venv-ufo2` (Windows Python 3.11) and install `requirements-ufo2.txt` for local `external/UFO`."""
    if sys.platform != "win32":
        raise RuntimeError("UFO² only supports Windows.")
    extract_archive(ARCHIVES[1])
    target_venv = venv_dir or (ROOT / ".venv-ufo2")
    uv = _uv_bin()
    subprocess.run([uv, "venv", str(target_venv), "--python", "3.11"], cwd=ROOT, check=True)
    subprocess.run(
        [uv, "pip", "install", "--python", str(target_venv), "-r", str(ROOT / "requirements-ufo2.txt")],
        cwd=ROOT,
        check=True,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Extract local archives & build optional specialist venvs.")
    parser.add_argument("--extract-only", action="store_true", help="Extract local ZIP archives into external/ only.")
    parser.add_argument("--force", action="store_true", help="Re-extract archives even if external/ already populated.")
    parser.add_argument("--browser-use", action="store_true", help="Install isolated .venv-browser-use from local source.")
    parser.add_argument("--ufo2", action="store_true", help="Install isolated .venv-ufo2 (Windows) from local source.")
    parser.add_argument("--all", action="store_true", help="Extract all local ZIPs and install both optional venvs.")
    args = parser.parse_args(argv)

    extracted = extract_all(force=args.force)
    for name, path in extracted.items():
        spec = next(s for s in ARCHIVES if s.name == name)
        print(f"[local] {name:12} -> {path} ({spec.licence}; {spec.role})")

    if args.extract_only or not (args.browser_use or args.ufo2 or args.all):
        return 0
    if args.all or args.browser_use:
        install_browser_use()
    if (args.all or args.ufo2) and sys.platform == "win32":
        install_ufo2()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
