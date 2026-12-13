# path: src/dracula/dracula/browser/scope.py
"""T5.3: from the user's contract to the scope every extension command carries.

`extension/scope.js` decides what the browser will accept. It cannot decide anything until the core
sends it a scope, and that scope is the part this module owns.

**The contract is the ceiling.** A command's scope is never wider than the effects the user's own
sentence granted: `scope_for` checks each requested effect against the contract and raises rather
than sending a narrower-or-wider guess. A page can ask the model to click, and the model can ask
this module, but a contract built from "open Chrome and search kimi" grants `read` and `navigate`,
so `click` is refused here - before the bridge sees a command - rather than relying on the extension
to refuse it.

**Effects are translated, not copied.** The contract speaks in `read`, `navigate`, `type`, `click`,
`submit`; the extension speaks in `snapshot`, `read_field`, `click`, `type`, `press`, `navigate`,
`submit`. The mapping is a table here because a name shared between two vocabularies would be a
guess: `press` is a click (it activates a control), `snapshot` is a read.

**A site the contract does not name is refused when the contract names sites.** The alias table
gives a name to a host. If the user's sentence named a domain, the resolved host must be inside it;
a bare "search kimi" names no domain in the utterance, and then the site *is* the user's target and
there is nothing to contradict.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

from ..contract import TaskContract
from ..effects import ALWAYS_CONFIRM
from .aliases import Site

# Extension command -> the contract effect it needs.
COMMAND_EFFECT: dict[str, str] = {
    "snapshot": "read",
    "read_field": "read",
    "find": "read",
    "find_all": "read",
    "click": "click",
    "type": "type",
    "press": "click",
    "navigate": "navigate",
    "submit": "submit",
}

# Extension command -> the effect name checked by extension/scope.js. This is deliberately separate
# from COMMAND_EFFECT: `find_all` needs the contract's `read`, but the extension's effect vocabulary
# calls it `find`. Reusing the command name as the extension effect made the extension refuse a
# perfectly in-scope read before the command could run.
EXTENSION_EFFECT: dict[str, str] = {
    "snapshot": "snapshot",
    "read_field": "read_field",
    "find": "find",
    "find_all": "find",
    "click": "click",
    "type": "type",
    "press": "press",
    "navigate": "navigate",
    "submit": "submit",
    "wait": "snapshot",
}


class ScopeError(Exception):
    """A command is outside the contract, or the site is outside the contract's domains."""


def _host_of(url: str) -> str:
    return (urlparse(url).hostname or "").lower()


def _host_allowed(host: str, domains: set[str]) -> bool:
    """Same label-boundary rule as scope.js, so the two cannot disagree about a suffix."""
    host = host.lower()
    for pattern in domains:
        clean = str(pattern).lower().removeprefix("*.").strip()
        if clean and (host == clean or host.endswith("." + clean)):
            return True
    return False


def scope_for(contract: TaskContract, site: Site, commands: list[str], *,
              auth_domains: list[str] | None = None,
              step: str = "browse") -> dict[str, Any]:
    """The scope an extension command carries: domains, effects, and any auth domains.

    Raises ScopeError when a command needs an effect the contract did not grant, or when the site
    is outside the contract's named domains. A scope that cannot be built must not be sent: the
    extension's default-deny would refuse it, but refusing here keeps the refused command off the
    wire and gives the caller a sentence a user can read.
    """
    if contract.expired():
        raise ScopeError("the task contract has expired; ask the user again")

    host = _host_of(site.url)
    if not host:
        raise ScopeError(f"site {site.name!r} has no usable host")
    if contract.allowed_domains and not _host_allowed(host, set(contract.allowed_domains)):
        raise ScopeError(
            f"domain {host} is not one of the sites the request named "
            f"({', '.join(sorted(contract.allowed_domains))})"
        )

    effects: list[str] = []
    for command in commands:
        needed = COMMAND_EFFECT.get(command)
        extension_effect = EXTENSION_EFFECT.get(command)
        if needed is None or extension_effect is None:
            raise ScopeError(f"unknown extension command {command!r}")
        if needed in ALWAYS_CONFIRM:
            raise ScopeError(f"{command} needs {needed}, which always requires the user's approval")
        if needed not in contract.allowed_effects:
            raise ScopeError(
                f"{command} needs {needed}, but the request did not ask for that "
                f"(allowed: {', '.join(sorted(contract.allowed_effects))})"
            )
        if extension_effect not in effects:
            effects.append(extension_effect)

    auth = list(auth_domains or [])
    if auth and "auth_grant" not in contract.allowed_effects:
        raise ScopeError("a login redirect needs the auth_grant effect, which the request did not grant")

    return {"domains": [host], "effects": effects, "authDomains": auth, "step": step}


@dataclass(frozen=True)
class Extension:
    """A scoped command channel to one site through the bridge.

    Every method sends the command through `scope_for` first, so a command the contract does not
    cover cannot reach `bridge.request`. The result is whatever the bridge returns - a value with
    an `ok` flag and a `reason`, never an exception for a refusal.
    """

    bridge: Any
    contract: TaskContract
    site: Site
    auth_domains: tuple[str, ...] = ()
    tab_id: int | None = None
    step: str = "browse"

    async def _run(self, command: str, effects: list[str] | None = None,
                   **args: Any) -> dict[str, Any]:
        scope = scope_for(self.contract, self.site, effects or [command],
                          auth_domains=list(self.auth_domains), step=self.step)
        payload: dict[str, Any] = {"command": command, "scope": scope}
        payload.update({key: value for key, value in args.items() if value is not None})
        return await self.bridge.request(payload, tab_id=self.tab_id)

    async def snapshot(self, limit: int | None = None) -> dict[str, Any]:
        return await self._run("snapshot", ["snapshot"], limit=limit)

    async def click(self, ref: int) -> dict[str, Any]:
        return await self._run("click", ["click"], ref=ref)

    async def type(self, ref: int, text: str, append: bool = False) -> dict[str, Any]:
        return await self._run("type", ["type"], ref=ref, text=text, append=append)

    async def read_field(self, ref: int) -> dict[str, Any]:
        return await self._run("read_field", ["read_field"], ref=ref)

    async def find(self, selector: dict[str, Any]) -> dict[str, Any]:
        """Resolve a pack selector to a ref. Read-only: it never returns the field's value."""
        return await self._run("find", ["find"], selector=selector)

    async def find_all(self, selector: dict[str, Any]) -> dict[str, Any]:
        """Resolve every rendered match for a pack selector, without reading field values."""
        return await self._run("find_all", ["find_all"], selector=selector)

    async def press(self, key: str, ref: int | None = None) -> dict[str, Any]:
        return await self._run("press", ["press"], key=key, ref=ref)

    async def wait(self, selector: str, timeout: int | None = None) -> dict[str, Any]:
        return await self._run("wait", ["wait"], selector=selector, timeout=timeout)

    async def submit(self, ref: int) -> dict[str, Any]:
        """Submit a control selected by the site pack, under the contract's submit grant."""
        return await self._run("submit", ["submit"], ref=ref)

    async def navigate(self, url: str) -> dict[str, Any]:
        """Navigate this tab, with the scope's own host as the only allowed target."""
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ScopeError(f"{url!r} is not a plain http(s) URL")
        if not _host_allowed(parsed.hostname, {self.scope_host}):
            raise ScopeError(f"{parsed.hostname} is not {self.scope_host}")
        return await self._run("navigate", ["navigate"], url=url)

    @property
    def scope_host(self) -> str:
        return _host_of(self.site.url)
