"""T1.8: the audit log is tamper-evident, and `jarvis audit verify` says so honestly.

The point of these tests is adversarial. It is easy to build a hash chain that verifies
everything it is given; the forged cases are what matter. Each test edits the database the way
someone covering their tracks would - change a decision, delete a row, re-seal with the wrong
predecessor - and asserts the chain notices.

The key is injected rather than read from the credential store so the tests are deterministic
on a machine with no keyring, and so the "no key available" path can be tested at all.
"""

from __future__ import annotations

import sqlite3

import pytest

from dracula import audit_chain
from dracula.store import Store

KEY = bytes.fromhex("ab" * 32)


@pytest.fixture
def store(tmp_path, monkeypatch):
    """A Store sealed with a known key, wired so no real credential store is touched."""
    monkeypatch.setattr(audit_chain, "load_or_create_key", lambda get, set_: KEY)
    heads: dict[str, str] = {}
    monkeypatch.setattr(
        Store,
        "_default_head_store",
        staticmethod(lambda path: (lambda: heads.get(str(path)), lambda val: heads.__setitem__(str(path), val))),
    )
    s = Store(tmp_path / "audit.db")
    yield s
    s.close()


def _add(store: Store, tool: str = "files_read", decision: str = "allow", status: str = "ok") -> int:
    return store.add_audit(run_id="r1", tool=tool, args={"path": "notes.txt"}, tier=1,
                           decision=decision, decided_by="policy", status=status)


def _raw(db_path) -> sqlite3.Connection:
    """A second, independent connection: the attacker's view of the file."""
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    return conn


# -- the honest path ---------------------------------------------------------------------------


def test_a_fresh_chain_verifies(store):
    for _ in range(5):
        _add(store)
    report = store.verify_audit()
    assert report.ok and report.intact
    assert report.sealed == 5 and report.unsealed == 0 and report.first_bad_id is None
    assert "OK" in report.summary()


def test_every_row_is_sealed_on_insert(store, tmp_path):
    _add(store)
    conn = _raw(tmp_path / "audit.db")
    try:
        mac = conn.execute("SELECT mac FROM audit").fetchone()["mac"]
    finally:
        conn.close()
    assert mac and len(mac) == 64


def test_an_empty_log_is_reported_as_empty_not_as_ok(store):
    report = store.verify_audit()
    assert report.total == 0
    assert not report.ok
    assert report.intact
    assert "empty" in report.summary().lower()


# -- tampering is detected ---------------------------------------------------------------------


def test_changing_a_decision_breaks_the_chain(store, tmp_path):
    """The covering-up case: a denied action rewritten to look allowed."""
    first = _add(store, decision="deny", status="denied")
    _add(store)
    conn = _raw(tmp_path / "audit.db")
    try:
        conn.execute("UPDATE audit SET decision='allow', status='ok' WHERE id=?", (first,))
        conn.commit()
    finally:
        conn.close()

    report = store.verify_audit()
    assert not report.intact
    assert report.first_bad_id == first
    assert "altered" in report.reason
    assert "TAMPERED" in report.summary()


def test_deleting_a_row_breaks_the_chain_at_the_next_row(store, tmp_path):
    _add(store)
    middle = _add(store)
    after = _add(store)
    conn = _raw(tmp_path / "audit.db")
    try:
        conn.execute("DELETE FROM audit WHERE id=?", (middle,))
        conn.commit()
    finally:
        conn.close()

    report = store.verify_audit()
    assert not report.intact
    assert report.first_bad_id == after


def test_reordering_rows_breaks_the_chain(store, tmp_path):
    first = _add(store, tool="a")
    second = _add(store, tool="b")
    conn = _raw(tmp_path / "audit.db")
    try:
        conn.execute("UPDATE audit SET tool='b' WHERE id=?", (first,))
        conn.execute("UPDATE audit SET tool='a' WHERE id=?", (second,))
        conn.commit()
    finally:
        conn.close()

    assert not store.verify_audit().intact


def test_stripping_a_mac_from_the_middle_is_detected(store, tmp_path):
    _add(store)
    stripped = _add(store)
    conn = _raw(tmp_path / "audit.db")
    try:
        conn.execute("UPDATE audit SET mac=NULL WHERE id=?", (stripped,))
        conn.commit()
    finally:
        conn.close()

    report = store.verify_audit()
    assert not report.intact
    assert report.first_bad_id == stripped


def test_forging_a_mac_without_the_key_does_not_verify(store, tmp_path):
    """The realistic attack: write access to the file, no access to the key."""
    row_id = _add(store, decision="deny")
    conn = _raw(tmp_path / "audit.db")
    try:
        forged = audit_chain.compute_mac(
            audit_chain.GENESIS,
            {"id": row_id, "ts": "x", "run_id": "r1", "tool": "files_read", "args_json": "{}",
             "tier": 1, "decision": "allow", "decided_by": "policy", "status": "ok",
             "duration_ms": 0, "error": ""},
            b"\x00" * 32,   # a key they guessed
        )
        conn.execute("UPDATE audit SET decision='allow', mac=? WHERE id=?", (forged, row_id))
        conn.commit()
    finally:
        conn.close()

    assert not store.verify_audit().intact


# -- honesty when there is no key ---------------------------------------------------------------


def test_without_a_key_rows_are_written_but_reported_unverifiable(tmp_path, monkeypatch):
    """No credential store must not mean 'skip the audit'; it means 'be honest about it'."""
    monkeypatch.setattr(audit_chain, "load_or_create_key", lambda get, set_: None)
    store = Store(tmp_path / "nokey.db")
    try:
        _add(store)
        _add(store)
        report = store.verify_audit()
        assert report.total == 2 and report.unsealed == 2
        assert report.intact            # nothing says it was altered...
        assert not report.ok            # ...but nothing proves it was not, either
        assert "cannot be verified" in report.summary()
    finally:
        store.close()


def test_load_or_create_key_generates_once_and_reuses_it():
    stored: dict[str, str] = {}
    first = audit_chain.load_or_create_key(lambda: stored.get("k"), lambda v: stored.__setitem__("k", v))
    second = audit_chain.load_or_create_key(lambda: stored.get("k"), lambda v: stored.__setitem__("k", v))
    assert first is not None and first == second and len(first) == 32


def test_load_or_create_key_returns_none_when_the_store_fails():
    def boom():
        raise RuntimeError("credential store unavailable")

    assert audit_chain.load_or_create_key(boom, lambda v: None) is None


# -- migration of a database that predates the chain --------------------------------------------


def test_an_old_database_gains_the_column_and_its_rows_stay_unsealed(tmp_path, monkeypatch):
    """A pre-T1.8 database must open, not crash, and must not be described as verified."""
    old = tmp_path / "old.db"
    conn = sqlite3.connect(str(old))
    conn.executescript("""
        CREATE TABLE audit (
            id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, run_id TEXT NOT NULL,
            tool TEXT NOT NULL, args_json TEXT NOT NULL, tier INTEGER NOT NULL,
            decision TEXT NOT NULL, decided_by TEXT NOT NULL, status TEXT NOT NULL,
            duration_ms INTEGER NOT NULL DEFAULT 0, error TEXT
        );
        INSERT INTO audit(ts, run_id, tool, args_json, tier, decision, decided_by, status)
        VALUES('2026-01-01T00:00:00Z','old','files_read','{}',1,'allow','policy','ok');
    """)
    conn.commit()
    conn.close()

    monkeypatch.setattr(audit_chain, "load_or_create_key", lambda get, set_: KEY)
    store = Store(old)
    try:
        report = store.verify_audit()
        assert report.total == 1 and report.unsealed == 1 and not report.ok
        _add(store)
        assert store.verify_audit().unsealed == 1   # the new row seals; the old one cannot be
    finally:
        store.close()


# -- the CLI ------------------------------------------------------------------------------------


def test_cli_reports_tampering_with_a_nonzero_exit(tmp_path, monkeypatch):
    """`jarvis audit verify` is the operator's tool; its exit code is what a script trusts."""
    import dracula.__main__ as cli

    db = tmp_path / "cli.db"
    monkeypatch.setattr(audit_chain, "load_or_create_key", lambda get, set_: KEY)
    monkeypatch.setattr(cli, "DB_PATH", db)
    monkeypatch.setattr(cli, "ensure_dirs", lambda: None)
    store = Store(db)
    row = _add(store, decision="deny")
    _add(store)
    assert cli._audit_verify() == 0
    store.close()

    conn = _raw(db)
    try:
        conn.execute("UPDATE audit SET decision='allow' WHERE id=?", (row,))
        conn.commit()
    finally:
        conn.close()
    assert cli._audit_verify() == 1


def test_cli_exit_code_distinguishes_unsealed_from_tampered(tmp_path, monkeypatch):
    import dracula.__main__ as cli

    db = tmp_path / "unsealed.db"
    monkeypatch.setattr(audit_chain, "load_or_create_key", lambda get, set_: None)
    monkeypatch.setattr(cli, "DB_PATH", db)
    monkeypatch.setattr(cli, "ensure_dirs", lambda: None)
    store = Store(db)
    _add(store)
    store.close()
    # 2, not 0: the log is not known to be intact, nor known to be broken.
    assert cli._audit_verify() == 2


def test_tail_truncation_detected_by_anchored_head(tmp_path, monkeypatch):
    """T1.9: deleting the newest 1/3 of audit rows breaks the anchored head in the credential store."""
    import dracula.__main__ as cli

    db = tmp_path / "trunc.db"
    heads: dict[str, str] = {}
    monkeypatch.setattr(audit_chain, "load_or_create_key", lambda get, set_: KEY)
    monkeypatch.setattr(
        Store,
        "_default_head_store",
        staticmethod(lambda path: (lambda: heads.get(str(path)), lambda val: heads.__setitem__(str(path), val))),
    )
    monkeypatch.setattr(cli, "DB_PATH", db)
    monkeypatch.setattr(cli, "ensure_dirs", lambda: None)

    s = Store(db)
    for _ in range(6):
        _add(s)
    assert s.verify_audit().ok is True
    s.close()

    # Delete the newest 2 rows (tail 1/3) directly via SQLite without touching the keyring head anchor.
    conn = _raw(db)
    try:
        conn.execute("DELETE FROM audit WHERE id > 4")
        conn.commit()
    finally:
        conn.close()

    s2 = Store(db)
    try:
        report = s2.verify_audit()
        assert not report.intact and not report.ok
        assert "truncated" in report.reason.lower()
    finally:
        s2.close()
    assert cli._audit_verify() == 1
