# -*- mode: python ; coding: utf-8 -*-
"""Dracula Windows PyInstaller specification (T10.5).

Layout adapted from PyGPT's ``windows.spec`` ``add_data_tree`` structure;
no PyGPT runtime code is bundled.
"""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(SPECPATH).resolve().parent  # type: ignore[name-defined]


def add_data_tree(src_root: Path, dest_root: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    if not src_root.is_dir():
        return out
    for root, _, files in os.walk(src_root):
        rel = os.path.relpath(root, src_root)
        dest = dest_root if rel == "." else os.path.join(dest_root, rel)
        for filename in files:
            out.append((os.path.join(root, filename), dest))
    return out


datas = (
    add_data_tree(ROOT / "packs", "packs")
    + add_data_tree(ROOT / "ui" / "dist", "ui/dist")
    + add_data_tree(ROOT / "extension", "extension")
    + add_data_tree(ROOT / "design" / "orb", "design/orb")
    + add_data_tree(ROOT / "design" / "tray", "design/tray")
    + add_data_tree(ROOT / "packaging" / "icons", "packaging/icons")
    + add_data_tree(ROOT / "src" / "dracula" / "core" / "_native", "dracula/core/_native")
)

a = Analysis(  # type: ignore[name-defined]
    [str(ROOT / "src" / "dracula" / "__main__.py")],
    pathex=[str(ROOT / "src")],
    binaries=[],
    datas=datas,
    hiddenimports=["dracula.core.browser.native_host"],
    hookspath=[],
    runtime_hooks=[],
    excludes=["torch", "cv2", "scipy", "easyocr", "tkinter"],
    noarchive=False,
)
pyz = PYZ(a.pure)  # type: ignore[name-defined]
exe = EXE(  # type: ignore[name-defined]
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="dracula",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon=str(ROOT / "packaging" / "icons" / "dracula.ico"),
)
coll = COLLECT(  # type: ignore[name-defined]
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="dracula",
)
