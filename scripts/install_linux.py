"""Install Dracula systemd user unit, XDG autostart & Linux desktop icons (Phase C6.3)."""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from dracula.core.atomic import atomic_write_text


def render_systemd_unit(python_exe: str, *, workdir: Path | None = None, watchdog_s: int = 30) -> str:
    wd = str((workdir or ROOT).resolve())
    return (
        "[Unit]\n"
        "Description=Dracula Voice-First Desktop Assistant\n"
        "After=graphical-session.target\n"
        "PartOf=graphical-session.target\n"
        "\n"
        "[Service]\n"
        "Type=simple\n"
        f"WorkingDirectory={wd}\n"
        f'ExecStart="{python_exe}" -m dracula supervise --no-window\n'
        "Restart=on-failure\n"
        "RestartSec=3\n"
        f"WatchdogSec={max(10, int(watchdog_s))}\n"
        "Environment=PYTHONUTF8=1\n"
        "\n"
        "[Install]\n"
        "WantedBy=graphical-session.target\n"
    )


def render_desktop_entry(exec_cmd: str) -> str:
    template = (ROOT / "packaging" / "dracula.desktop").read_text(encoding="utf-8")
    lines = [
        (f"Exec={exec_cmd}" if line.startswith("Exec=") else line)
        for line in template.splitlines()
    ]
    return "\n".join(lines) + "\n"


def install_linux(
    *,
    config_home: Path | None = None,
    data_home: Path | None = None,
    python_exe: str | None = None,
    enable_autostart: bool = False,
    install_icons: bool = True,
    dry_run: bool = False,
) -> dict[str, str]:
    cfg_root = config_home or Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
    data_root = data_home or Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share"))
    py = python_exe or sys.executable

    unit_path = cfg_root / "systemd" / "user" / "dracula.service"
    unit_text = render_systemd_unit(py)
    results = {"systemd_unit": str(unit_path)}

    if not dry_run:
        unit_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(unit_path, unit_text)

    if install_icons:
        app_dir = data_root / "applications"
        meta_dir = data_root / "metainfo"
        desktop_dst = app_dir / "dracula.desktop"
        meta_dst = meta_dir / "io.dracula.assistant.metainfo.xml"
        results["desktop_entry"] = str(desktop_dst)
        results["metainfo"] = str(meta_dst)
        if not dry_run:
            app_dir.mkdir(parents=True, exist_ok=True)
            meta_dir.mkdir(parents=True, exist_ok=True)
            atomic_write_text(desktop_dst, render_desktop_entry(f'"{py}" -m dracula'))
            src_meta = ROOT / "packaging" / "io.dracula.assistant.metainfo.xml"
            if src_meta.is_file():
                shutil.copy2(src_meta, meta_dst)
            for size in (16, 32, 48, 64, 128, 256, 512):
                src_icon = ROOT / "packaging" / "icons" / f"dracula_icon_{size}.png"
                if src_icon.is_file():
                    icon_dst = data_root / "icons" / "hicolor" / f"{size}x{size}" / "apps" / "dracula.png"
                    icon_dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src_icon, icon_dst)

    if enable_autostart:
        auto_path = cfg_root / "autostart" / "dracula.desktop"
        results["autostart"] = str(auto_path)
        if not dry_run:
            auto_path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_text(
                auto_path,
                render_desktop_entry(f'"{py}" -m dracula --background') + "X-GNOME-Autostart-enabled=true\n",
            )
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Install Dracula Linux systemd user unit & desktop files (C6.3).")
    parser.add_argument("--autostart", action="store_true", help="also create XDG autostart entry")
    parser.add_argument("--no-icons", action="store_true", help="skip hicolor icons and desktop/metainfo install")
    parser.add_argument("--dry-run", action="store_true", help="print target paths without modifying files")
    args = parser.parse_args(argv)
    out = install_linux(
        enable_autostart=args.autostart,
        install_icons=not args.no_icons,
        dry_run=args.dry_run,
    )
    for k, v in out.items():
        print(f"{k}: {v}")
    if not args.dry_run:
        print("Enable service with: systemctl --user daemon-reload && systemctl --user enable --now dracula.service")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
