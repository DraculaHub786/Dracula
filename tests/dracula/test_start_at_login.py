"""Starting at sign-in (T4.4's literal subject).

The feature was inherited already wired: Settings -> gateway -> `tray.set_start_at_login` -> the
current user's Run key. What had no test was the command written there, which decides whether the
user sees a console window on every boot.

Nothing here writes to a real registry. `set_start_at_login` runs against a fake `winreg`, so the
shape of the entry is asserted without touching the machine.
"""

from __future__ import annotations

import sys
import types
from pathlib import Path

from dracula import tray

# -- the command -----------------------------------------------------------------------------------


def test_the_login_command_uses_pythonw_so_no_console_appears():
    """`python.exe -m dracula` at sign-in flashes a console on every boot.

    Windows ships `pythonw.exe` beside `python.exe` for exactly this. When it is missing the code
    falls back to the plain interpreter rather than refusing to start - a console window is ugly, a
    dead assistant is worse - so the fallback is asserted rather than assumed away.
    """
    command = tray.login_command()
    executable = command.split('"')[1]
    expected = Path(sys.executable).with_name("pythonw.exe")
    if expected.exists():
        assert Path(executable).name.lower() == "pythonw.exe"
    else:
        assert Path(executable) == Path(sys.executable)


def test_the_login_command_starts_in_background_mode():
    """Without `--background` the HUD appears on top of the desktop at every sign-in."""
    assert tray.login_command().endswith("-m dracula --background")


def test_the_path_is_quoted_so_a_space_in_it_cannot_split_the_command():
    """Unquoted, `C:\\Program Files\\...` makes Windows run an executable called `C:\\Program`."""
    command = tray.login_command()
    assert command.startswith('"')
    assert command.count('"') >= 2


# -- the registry entry, against a fake ------------------------------------------------------------


class FakeKey:
    def __init__(self, store: dict) -> None:
        self.store = store

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


def _fake_winreg(store: dict) -> types.ModuleType:
    module = types.ModuleType("winreg")
    module.HKEY_CURRENT_USER = object()
    module.KEY_SET_VALUE = 1
    module.REG_SZ = 1

    def create_key(_root, _path, _reserved, _access):
        return FakeKey(store)

    def set_value(_key, name, _reserved, _kind, value):
        store[name] = value

    def delete_value(_key, name):
        if name not in store:
            raise FileNotFoundError(name)
        del store[name]

    module.CreateKeyEx = create_key
    module.SetValueEx = set_value
    module.DeleteValue = delete_value
    return module


def _with_fake_registry(store: dict, monkeypatch) -> None:
    monkeypatch.setitem(sys.modules, "winreg", _fake_winreg(store))
    monkeypatch.setattr(tray, "AVAILABLE", True)
    monkeypatch.setattr(tray, "_IS_LINUX", False)
    monkeypatch.setattr(tray.sys, "platform", "win32")


def test_enabling_writes_the_background_command_under_a_named_value(monkeypatch):
    store: dict = {}
    _with_fake_registry(store, monkeypatch)
    tray.set_start_at_login(True)
    assert list(store) == ["Dracula"], "one named value, so disabling can find it again"
    assert store["Dracula"] == tray.login_command()


def test_disabling_removes_it(monkeypatch):
    store: dict = {}
    _with_fake_registry(store, monkeypatch)
    tray.set_start_at_login(True)
    tray.set_start_at_login(False)
    assert store == {}


def test_disabling_an_entry_that_is_not_there_does_not_raise(monkeypatch):
    """The box can be unticked on a machine that never had the entry."""
    store: dict = {}
    _with_fake_registry(store, monkeypatch)
    tray.set_start_at_login(False)
    assert store == {}


def test_nothing_system_wide_is_touched():
    """The docstring's claim, checked against the source rather than trusted.

    A machine-wide entry needs administrator rights and affects every account; this must only ever
    write to the current user's own key.
    """
    source = Path(tray.__file__).read_text(encoding="utf-8")
    assert "HKEY_CURRENT_USER" in source
    assert "HKEY_LOCAL_MACHINE" not in source
