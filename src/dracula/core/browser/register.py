# path: src/dracula/dracula/browser/register.py
"""Register the native host with Chrome, per OS (T5.2).

**What "registering" means to Chrome.** Chrome will not launch an arbitrary program. It reads a JSON
manifest whose `path` is the executable to start and whose `allowed_origins` names the one extension
allowed to ask for it. The manifest is found by *name* in a known location, and the location differs
by operating system and, on Linux, by browser:

  - **Windows:** a registry value `HKCU\\Software\\Google\\Chrome\\NativeMessagingHosts\\<name>`
    whose default value is the manifest's full path. Under `HKCU`, never `HKLM` - this is a
    per-user integration, and a machine-wide key would install Dracula for every account on a
    shared machine, which nobody asked for.
  - **Linux:** `~/.config/google-chrome/NativeMessagingHosts/<name>.json` (and the `chromium`
    variant). Under the user's config directory for the same reason.

**`allowed_origins` names the extension ID, and the ID is derived from a key.** That is why
`extension/manifest.json` carries a fixed `key`: without it Chrome assigns the ID from the install
path, the ID changes when the folder moves, and this registration silently stops matching. The two
files are read by `test_extension.py`, which re-derives the ID and asserts they agree.

**The manifest must be written fresh on every install.** Chrome caches it per launch, and a stale
`path` after Python moves (a new venv, a new Python patch version) is the most common way native
messaging "stops working with no error". So the path recorded is the *absolute* interpreter and the
*absolute* entry point at the moment of registration.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any

HOST_NAME = "com.dracula.host"

# The extension ID, which is derived from the committed public key. Duplicated here deliberately:
# this module writes a file Chrome enforces, so it must not depend on parsing the extension folder
# at install time. `test_extension.py` proves the two agree, which is the property that matters.
EXTENSION_ID = "eofgcfgmejamhjocbnmcohokngkdmkol"

# The packaged entry point. `-m` rather than a path so it works from a wheel and from a checkout.
ENTRY_MODULE = "dracula.dracula.browser.native_host"


def interpreter() -> str:
    """The *console* interpreter, which is the one that has a stdout for Chrome to read.

    On Windows `pythonw.exe` is what a GUI app normally wants and exactly what native messaging
    cannot use: it has no stdout handle, so Chrome sees a host that exits immediately. T4.4's
    start-at-login needs the opposite - `pythonw.exe`, so no console flashes at sign-in. Both facts
    are here so neither is rediscovered by trial and error.
    """
    current = Path(sys.executable)
    if os.name != "nt":
        return str(current)
    console = current.with_name("python.exe")
    return str(console if console.is_file() else current)


def manifest_path() -> Path:
    """Where this OS's Chrome expects to find the manifest for our host name."""
    if os.name == "nt":
        # The registry indirection means the manifest itself can live anywhere; the app's data
        # folder keeps it beside the rest of Dracula's per-user state rather than in Program Files.
        from ...config import DATA_DIR

        return Path(DATA_DIR) / "chrome" / f"{HOST_NAME}.json"
    base = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
    return base / "google-chrome" / "NativeMessagingHosts" / f"{HOST_NAME}.json"


def manifest(extension_ids: list[str] | None = None) -> dict[str, Any]:
    """The manifest Chrome reads. `allowed_origins` is the only thing that authorises a caller."""
    ids = extension_ids or [EXTENSION_ID]
    return {
        "name": HOST_NAME,
        "description": "Dracula's bridge between the browser extension and the core",
        "path": interpreter(),
        "type": "stdio",
        "allowed_origins": [f"chrome-extension://{ext}/" for ext in ids],
        # Chrome launches `path` with these arguments. Written as an argv list rather than a shell
        # string: Chrome does not invoke a shell, so a space in a path must not be quoted by hand.
        "args": _chrome_args(),
    }


def _chrome_args() -> list[str]:
    """The arguments Chrome passes to the interpreter. Split out because `path` cannot hold them."""
    return ["-m", ENTRY_MODULE]


def write_manifest(extension_ids: list[str] | None = None) -> Path:
    """Write the manifest and return its path. On Windows the name carries `.json` only on disk.

    Chrome's Windows lookup wants the registry value to point at a file whose *name* is
    `<host>.json`; the Linux lookup wants exactly `<host>.json` in the directory. Both are satisfied
    by the same filename, so this function has no per-OS naming branch - one less thing to get
    wrong.
    """
    path = manifest_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    # `path` and `args` are the same on both platforms; that they are *read* differently (a registry
    # value on Windows, the file's own directory on Linux) is `_register_windows`/`_register_linux`'s
    # business, not the manifest's. An earlier draft branched here on both, which made two copies of
    # one fact and would have hidden a difference rather than expressing it.
    path.write_text(json.dumps(manifest(extension_ids), indent=2) + "\n", encoding="utf-8")
    return path


def register(extension_ids: list[str] | None = None) -> Path:
    """Write the manifest and make Chrome able to find it. Idempotent."""
    path = write_manifest(extension_ids)
    if os.name == "nt":
        _register_windows(path)
    else:
        _register_linux(path)
    return path


def _register_windows(manifest_file: Path) -> None:
    """Point `HKCU\\...\\NativeMessagingHosts\\<name>` at the manifest. Per user; never HKLM."""
    import winreg

    key_path = rf"Software\Google\Chrome\NativeMessagingHosts\{HOST_NAME}"
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_WRITE) as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, str(manifest_file))


def _register_linux(manifest_file: Path) -> None:
    """Chrome and Chromium read different directories; write both so either browser works."""
    homes = [
        Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config")) / "google-chrome",
        Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config")) / "chromium",
    ]
    for root in homes:
        target = root / "NativeMessagingHosts" / f"{HOST_NAME}.json"
        if target == manifest_file:
            continue  # already the file write_manifest made
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(manifest_file, target)


def unregister() -> None:
    """Remove the registration. Used by onboarding's off switch and by tests."""
    if os.name == "nt":
        import winreg

        key_path = rf"Software\Google\Chrome\NativeMessagingHosts\{HOST_NAME}"
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key_path)
        except FileNotFoundError:
            pass
        except OSError:
            # A missing key is the desired end state; anything else is worth knowing about.
            raise
    for path in _manifest_candidates():
        try:
            path.unlink()
        except FileNotFoundError:
            pass


def _manifest_candidates() -> list[Path]:
    paths = [manifest_path()]
    if os.name != "nt":
        base = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
        paths.append(base / "chromium" / "NativeMessagingHosts" / f"{HOST_NAME}.json")
    return paths


def status() -> dict[str, Any]:
    """What `doctor` reports: whether the manifest exists, and whether the registration points at it."""
    path = manifest_path()
    present = path.is_file()
    registered = False
    detail = ""
    if os.name == "nt":
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                rf"Software\Google\Chrome\NativeMessagingHosts\{HOST_NAME}") as key:
                registered = bool(winreg.QueryValueEx(key, "")[0])
        except FileNotFoundError:
            detail = "no registry entry"
        except OSError as exc:
            detail = str(exc)[:120]
    else:
        registered = present
        if not present:
            detail = f"no manifest at {path}"
    return {"host": HOST_NAME, "manifest": str(path), "present": present,
            "registered": registered, "extension_id": EXTENSION_ID, "detail": detail}


def main(argv: list[str] | None = None) -> int:
    """`python -m dracula.dracula.browser.register [status|register|unregister]`."""
    action = (argv or sys.argv[1:] or ["status"])[0]
    if action == "register":
        print(register())
        return 0
    if action == "unregister":
        unregister()
        print("unregistered")
        return 0
    print(json.dumps(status(), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
