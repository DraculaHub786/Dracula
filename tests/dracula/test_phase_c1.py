# path: tests/dracula/test_phase_c1.py
"""Phase C1 tests: package flatten (C1.1), DRACULA_* env vars (C1.2), and legacy migration (C1.3)."""

from __future__ import annotations

import importlib
import sqlite3
import warnings
from pathlib import Path

import pytest

from dracula import config, secrets
from dracula.store import Store


def test_c11_package_flattened_to_dracula_core() -> None:
    assert importlib.import_module("dracula.core.contract") is not None
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("dracula.dracula.contract")


def test_c12_dracula_env_preferred_and_legacy_jarvis_warns_once(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "_WARNED_LEGACY_ENV", set())
    monkeypatch.delenv("DRACULA_TEST_VAR", raising=False)
    monkeypatch.setenv("JARVIS_TEST_VAR", "from-old")

    with warnings.catch_warnings(record=True) as seen:
        warnings.simplefilter("always", DeprecationWarning)
        assert config.env_var("TEST_VAR") == "from-old"
        assert config.env_var("TEST_VAR") == "from-old"
    dep = [w for w in seen if issubclass(w.category, DeprecationWarning)]
    assert len(dep) == 1
    assert "DRACULA_TEST_VAR" in str(dep[0].message)

    monkeypatch.setenv("DRACULA_TEST_VAR", "from-new")
    assert config.env_var("TEST_VAR") == "from-new"


def test_c12_secrets_prefers_dracula_key_over_jarvis_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JARVIS_KEY_CUSTOMX", "old-secret-1234")
    monkeypatch.setenv("DRACULA_KEY_CUSTOMX", "new-secret-5678")
    assert secrets.get_key("customx") == "new-secret-5678"


def test_c13_migrate_legacy_db_and_log_copies_safely(tmp_path: Path) -> None:
    old_db = tmp_path / "jarvis.db"
    s = Store(old_db, head_store=(lambda: None, lambda _v: None))
    s.update_settings({"assistant_name": "DraculaTest"})
    s.close()

    old_log = tmp_path / "jarvis.log"
    old_log.write_text('{"msg":"legacy"}\n', encoding="utf-8")

    res = config.migrate_legacy_data(tmp_path)
    assert res == {"db": True, "log": True}
    assert old_db.is_file() and old_log.is_file(), "originals must never be deleted"

    new_db = tmp_path / "dracula.db"
    assert new_db.is_file() and (tmp_path / "dracula.log").read_text(encoding="utf-8") == '{"msg":"legacy"}\n'
    migrated_store = Store(new_db, head_store=(lambda: None, lambda _v: None))
    try:
        assert migrated_store.get_settings()["assistant_name"] == "DraculaTest"
    finally:
        migrated_store.close()

    # Subsequent runs do not overwrite an existing dracula.db.
    assert config.migrate_legacy_data(tmp_path) == {"db": False, "log": False}


def test_c13_migrate_refuses_corrupt_legacy_db(tmp_path: Path) -> None:
    bad_db = tmp_path / "jarvis.db"
    bad_db.write_bytes(b"not-a-valid-sqlite-database")
    with warnings.catch_warnings(record=True):
        warnings.simplefilter("always")
        res = config.migrate_legacy_data(tmp_path)
    assert res["db"] is False
    assert not (tmp_path / "dracula.db").exists()


def test_c13_keyring_migration_reads_jarvis_and_copies_to_dracula(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    vault: dict[tuple[str, str], str] = {
        ("jarvis", "openai"): "sk-legacy-migrated-1234567890",
        ("jarvis", "audit_hmac"): "00" * 32,
    }
    monkeypatch.delenv("DRACULA_KEY_OPENAI", raising=False)
    monkeypatch.delenv("JARVIS_KEY_OPENAI", raising=False)
    monkeypatch.setattr(secrets.keyring, "get_password", lambda svc, name: vault.get((svc, name)))
    monkeypatch.setattr(secrets.keyring, "set_password", lambda svc, name, val: vault.__setitem__((svc, name), val))

    assert secrets.get_key("openai") == "sk-legacy-migrated-1234567890"
    assert vault[("dracula", "openai")] == "sk-legacy-migrated-1234567890"
    assert vault[("jarvis", "openai")] == "sk-legacy-migrated-1234567890"

    db_path = tmp_path / "dracula.db"
    sqlite3.connect(db_path).close()
    key = Store._load_audit_key()
    assert key == bytes.fromhex("00" * 32)
    assert vault[("dracula", "audit_hmac")] == "00" * 32


def test_c14_no_non_shim_jarvis_identifiers_and_brand_assets_exist() -> None:
    import importlib.util
    import sys

    root = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location("check_no_jarvis", root / "scripts" / "check_no_jarvis.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["check_no_jarvis"] = mod
    spec.loader.exec_module(mod)
    assert mod.find_hits(root, include_shims=False) == []
    assert (root / "assets" / "logo.svg").is_file()
    assert (root / "assets" / "logo.ico").is_file()
    assert (root / "assets" / "dracula_icon_256.png").is_file()
    from dracula import tray

    assert tray._RUN_NAME == "Dracula"
    assert tray._CLASS == "DraculaBackground"
