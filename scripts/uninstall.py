"""T10.5: clean uninstaller for Dracula autostart, Chrome native host, and local app data."""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

from dracula.config import KEYRING_SERVICE


def default_data_dir() -> Path:
    if sys.platform == "win32":
        base = Path.home() / "AppData" / "Local"
        return Path(base) / "Dracula"
    return Path.home() / ".local" / "share" / "dracula"


def default_linux_autostart_files() -> tuple[Path, ...]:
    home = Path.home()
    return (
        home / ".config" / "autostart" / "dracula.desktop",
        home / ".config" / "autostart" / "jarvis.desktop",  # legacy-migration-shim
    )


def default_linux_native_host_files() -> tuple[Path, ...]:
    home = Path.home()
    return (
        home / ".config" / "google-chrome" / "NativeMessagingHosts" / "com.dracula.host.json",
        home / ".config" / "chromium" / "NativeMessagingHosts" / "com.dracula.host.json",
        home / ".config" / "google-chrome" / "NativeMessagingHosts" / "com.dracula.assistant.json",
        home / ".config" / "chromium" / "NativeMessagingHosts" / "com.dracula.assistant.json",
    )


def uninstall_dracula(
    *,
    data_dir: Path | None = None,
    autostart_desktop: Path | None = None,
    native_host_files: tuple[Path, ...] | None = None,
    purge_keys: bool = False,
    dry_run: bool = False,
    platform: str | None = None,
) -> list[str]:
    """Remove Dracula user configuration, autostart, and browser native-messaging registrations."""
    plat = platform or sys.platform
    actions: list[str] = []

    target_data = data_dir or default_data_dir()
    if target_data.exists():
        actions.append(f"remove_dir:{target_data}")
        if not dry_run:
            shutil.rmtree(target_data, ignore_errors=False)

    if plat == "win32":
        try:
            import winreg  # type: ignore[import-not-found]
        except ImportError:
            winreg = None
        if winreg is not None:
            reg_targets = (
                (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", "Dracula"),
                (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", "Jarvis"),  # legacy-migration-shim
                (
                    winreg.HKEY_CURRENT_USER,
                    r"Software\Google\Chrome\NativeMessagingHosts\com.dracula.host",
                    None,
                ),
                (
                    winreg.HKEY_CURRENT_USER,
                    r"Software\Google\Chrome\NativeMessagingHosts\com.dracula.assistant",
                    None,
                ),
            )
            for root, subkey, value_name in reg_targets:
                actions.append(f"remove_registry:{subkey}:{value_name or '(key)'}")
                if not dry_run:
                    try:
                        if value_name is not None:
                            with winreg.OpenKey(root, subkey, 0, winreg.KEY_SET_VALUE) as key:
                                winreg.DeleteValue(key, value_name)
                        else:
                            winreg.DeleteKey(root, subkey)
                    except OSError:
                        pass
    else:
        desktop_files = (autostart_desktop,) if autostart_desktop is not None else default_linux_autostart_files()
        for desktop in desktop_files:
            if desktop.exists():
                actions.append(f"remove_file:{desktop}")
                if not dry_run:
                    desktop.unlink()
        for host_file in (native_host_files or default_linux_native_host_files()):
            if host_file.exists():
                actions.append(f"remove_file:{host_file}")
                if not dry_run:
                    host_file.unlink()

    if purge_keys:
        actions.append(f"purge_keyring:{KEYRING_SERVICE}")
        if not dry_run:
            import keyring
            for svc in (KEYRING_SERVICE, "jarvis"):  # legacy-migration-shim
                for key_name in ("corpus_key", "learning_key", "openai", "anthropic", "gemini", "groq", "openrouter"):
                    try:
                        keyring.delete_password(svc, key_name)
                    except Exception:
                        pass

    return actions


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Cleanly uninstall Dracula user data and registrations.")
    parser.add_argument("--dry-run", action="store_true", help="Print actions without removing files.")
    parser.add_argument("--purge-keys", action="store_true", help="Also delete OS keyring entries.")
    args = parser.parse_args(argv)
    for item in uninstall_dracula(purge_keys=args.purge_keys, dry_run=args.dry_run):
        print(item)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
