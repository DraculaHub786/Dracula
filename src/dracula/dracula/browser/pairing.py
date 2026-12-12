# path: src/dracula/dracula/browser/pairing.py
"""T5.4: which browser profile an extension instance belongs to, proved with a one-time nonce.

**The problem.** The extension lives inside a Chrome profile. The core needs to know which profile,
because "open my default account" is a statement about a profile, and because commands must be sent
to the browser the user chose. But a profile name cannot be taken from the page or from the
extension: a page can claim to be any profile, and the extension cannot read Chrome's profile
directory name through any supported API.

**How the nonce answers it.** The core mints a random one-time nonce and opens a small pairing page
*in the profile it is asking about*. The extension reads the nonce from that page and returns it
over the authenticated bridge. The core knows which profile it launched, so the returned nonce
proves the extension is the one in that profile. The page cannot fake it: it never sees the core's
store, and a nonce not minted for that profile is refused.

**Single use, short life, persisted.** A nonce is redeemed once, expires after a few minutes, and
the resulting mapping is stored so a restart does not re-pair.

**The page is served over loopback, not a `data:` URL.** `launch.build_plan` refuses anything that
is not http(s) - correctly - so the pairing page is served by the gateway on the loopback port. The
nonce is in the path, which is a capability for exactly one profile and exactly one use; the page
contains no credentials and no script.
"""

from __future__ import annotations

import json
import secrets
import time
from dataclasses import dataclass
from pathlib import Path

NONCE_BYTES = 24
DEFAULT_TTL_S = 300.0


def new_nonce() -> str:
    return secrets.token_urlsafe(NONCE_BYTES)


def pairing_html(nonce: str) -> str:
    """The page the user sees while pairing. It displays the nonce and instructions only.

    The extension's `pairing.js` reads the nonce from the element below and sends it to the core.
    No script is embedded: the page is data, and the extension is the only code that runs.
    """
    return (
        "<!doctype html><meta charset=utf-8><title>Dracula pairing</title>"
        "<body style='font:16px system-ui;background:#050505;color:#eee;padding:2em'>"
        "<h2>Dracula is pairing this Chrome profile</h2>"
        "<p>Keep this tab open. The assistant is connecting to this profile.</p>"
        f"<p id='dracula-pairing-nonce' data-nonce=\"{nonce}\" style='font-family:monospace'>{nonce}</p>"
        "</body>"
    )


@dataclass(frozen=True)
class Pending:
    nonce: str
    profile: str
    created_at: float
    ttl_s: float = DEFAULT_TTL_S


class PairingStore:
    """Pending nonces and the profile mappings they produced, persisted as JSON."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._pending: dict[str, Pending] = {}
        self._mapping: dict[str, dict[str, str]] = {}
        self._load()

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(data, dict):
            return
        for profile, row in (data.get("mapping") or {}).items():
            if isinstance(profile, str) and isinstance(row, dict):
                nonce = row.get("nonce")
                if isinstance(nonce, str):
                    self._mapping[profile] = {
                        "nonce": nonce,
                        "paired_at": str(row.get("paired_at", "")),
                    }

    @staticmethod
    def _now(now: float | None) -> float:
        return time.time() if now is None else now

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "mapping": {
                profile: {"nonce": row["nonce"], "paired_at": row["paired_at"]}
                for profile, row in self._mapping.items()
            },
        }
        self.path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")

    def mint(self, *, profile: str, now: float | None = None,
             ttl_s: float = DEFAULT_TTL_S) -> Pending:
        pending = Pending(nonce=new_nonce(), profile=str(profile),
                          created_at=self._now(now), ttl_s=float(ttl_s))
        self._pending[pending.nonce] = pending
        return pending

    def pending(self, nonce: str) -> Pending | None:
        """The unredeemed nonce, or None. The server uses this to decide whether to serve a page."""
        return self._pending.get(str(nonce))

    def redeem(self, nonce: str, *, profile: str, now: float | None = None) -> str | None:
        """Return the profile this nonce pairs, or None.

        `profile` is the profile **this core opened the page in** - the caller's record, never the
        page's claim. A nonce minted for one profile cannot be redeemed by another.
        """
        pending = self._pending.get(str(nonce))
        if pending is None or pending.profile != str(profile):
            return None
        moment = self._now(now)
        if moment - pending.created_at > pending.ttl_s:
            self._pending.pop(pending.nonce, None)
            return None
        self._pending.pop(pending.nonce, None)
        self._mapping[pending.profile] = {"nonce": pending.nonce, "paired_at": str(int(moment))}
        self._save()
        return pending.profile

    def profile_for(self, nonce: str) -> str | None:
        pending = self._pending.get(str(nonce))
        return pending.profile if pending is not None else None

    def mapping(self) -> dict[str, dict[str, str]]:
        return {profile: dict(row) for profile, row in self._mapping.items()}


class Coordinator:
    """Ties a nonce to a loopback page and to the profile the core opened it in.

    The gateway's `/pair/<nonce>` route serves `page()`. `redeem()` is called when the extension
    returns the nonce over the bridge; its `profile` argument comes from the caller's launch record,
    never from the message.
    """

    def __init__(self, store: PairingStore, *, port: int) -> None:
        self._store = store
        self._port = port

    def url_for(self, pending: Pending) -> str:
        return f"http://127.0.0.1:{self._port}/pair/{pending.nonce}"

    def page(self, nonce: str) -> str | None:
        """The pairing page for a nonce that was minted and is still pending."""
        if self._store.pending(nonce) is None:
            return None
        return pairing_html(nonce)

    def redeem(self, nonce: str, *, profile: str) -> dict[str, object]:
        paired = self._store.redeem(nonce, profile=profile)
        if paired is None:
            return {"ok": False, "reason": "nonce_invalid", "profile": ""}
        return {"ok": True, "profile": paired}
