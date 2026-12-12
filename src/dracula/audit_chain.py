"""Tamper-evident audit log (T1.8, SEC-12).

The audit table is append-only by construction: `Store` has no update or delete method for it.
That is a property of the code, not of the file. Anyone with a SQLite prompt, a backup copy or a
sync client can edit `audit` directly, and an audit log an attacker can rewrite proves nothing.

So each row carries a MAC over its own contents **and the previous row's MAC**. Altering,
deleting, inserting or reordering any row breaks every row after it, and the break is localised
to the first row that does not verify. This is a hash chain, not a signature: it proves the
history is intact *relative to the key*, which is why the key lives in the OS credential store
rather than beside the database.

Honesty about the key matters. If no key is available (a fresh CI box, a machine where the
credential store refused), rows are still written and still audited, but they are marked
unsealed and `verify` says so plainly. An unsealed row is not evidence of tampering, and
pretending it verifies would be worse than admitting it does not.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import secrets as pysecrets
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger(__name__)

KEYRING_USER = "audit_hmac"

# The columns that are sealed. Deliberately listed rather than taken from the row, so adding a
# column to the table does not silently widen the MAC without this file being updated too.
SEALED_COLUMNS = (
    "id", "ts", "run_id", "tool", "args_json", "tier", "decision",
    "decided_by", "status", "duration_ms", "error",
)

GENESIS = "genesis"


def canonical(row: dict[str, Any]) -> str:
    """A stable byte-for-byte representation of a row.

    `sort_keys` and fixed separators, because a dict's iteration order is not part of the
    record and a re-serialisation elsewhere must produce the same MAC.
    """
    payload = {c: ("" if row.get(c) is None else row.get(c)) for c in SEALED_COLUMNS}
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def compute_mac(prev_mac: str, row: dict[str, Any], key: bytes) -> str:
    """HMAC-SHA256 over (previous MAC, this row). Chaining is what makes deletion detectable."""
    message = f"{prev_mac}\n{canonical(row)}".encode()
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def load_or_create_key(get_password: Any, set_password: Any) -> bytes | None:
    """Return the audit key, generating it on first use.

    `get_password`/`set_password` are injected so the credential store is not imported here and
    tests can substitute one. None means the store was unavailable; callers must not treat that
    as "no key needed".
    """
    try:
        stored = get_password()
        if stored:
            return bytes.fromhex(stored)
        fresh = pysecrets.token_bytes(32)
        set_password(fresh.hex())
        return fresh
    except Exception as exc:  # KeyringError, a locked store, a headless CI box
        log.warning("audit log is unsealed: no credential store for the MAC key (%s)", type(exc).__name__)
        return None


@dataclass
class ChainReport:
    """The outcome of verifying a database. `ok` is the only passing verdict."""

    total: int = 0
    sealed: int = 0
    unsealed: int = 0
    first_bad_id: int | None = None
    reason: str = ""
    checked_ids: list[int] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.first_bad_id is None and self.unsealed == 0 and self.total > 0

    @property
    def intact(self) -> bool:
        """The chain verifies, whether or not every row was sealed. Distinct from `ok`."""
        return self.first_bad_id is None

    def summary(self) -> str:
        if self.total == 0:
            return "The audit log is empty. Nothing to verify."
        if self.first_bad_id is not None:
            return (f"TAMPERED at row {self.first_bad_id}: {self.reason} "
                    f"({self.sealed} rows verified before it, {self.total} in total).")
        if self.unsealed:
            return (f"The chain is intact across {self.sealed} sealed rows, but {self.unsealed} of "
                    f"{self.total} rows were written without a key and cannot be verified. "
                    "This is not evidence of tampering, and not evidence of integrity either.")
        return f"OK: {self.sealed} rows, chain intact."


def verify_chain(rows: list[dict[str, Any]], key: bytes | None) -> ChainReport:
    """Walk the chain oldest-first. `rows` must be ordered by id ascending.

    Two distinct failures: a row whose MAC does not match (edited, or the row before it was),
    and a row with no MAC at all in the middle of a sealed chain (a row was removed and
    replaced, or the seal was stripped). Both set `first_bad_id`.
    """
    report = ChainReport(total=len(rows))
    if key is None:
        report.unsealed = len(rows)
        report.reason = "No audit key is available, so no MAC can be checked."
        return report

    prev_mac = GENESIS
    for row in rows:
        row_id = int(row.get("id") or 0)
        stored = str(row.get("mac") or "")
        if not stored:
            report.unsealed += 1
            if report.sealed:
                # A sealed chain with an unsealed row in the middle means something was rewritten.
                report.first_bad_id = row_id
                report.reason = "this row has no MAC although earlier rows do, so it was not written normally"
                return report
            prev_mac = GENESIS
            report.checked_ids.append(row_id)
            continue
        expected = compute_mac(prev_mac, row, key)
        if not hmac.compare_digest(expected, stored):
            report.first_bad_id = row_id
            report.reason = ("this row's MAC does not match its contents, so it or the row before it "
                             "was altered")
            return report
        report.sealed += 1
        report.checked_ids.append(row_id)
        prev_mac = stored

    return report
