# path: src/dracula/dracula/browser/handoff.py
"""T5.7: the login wall, handed to the person at exactly the right moment.

The plan's §10.2 state machine:

    OPENED -> ASK_METHOD -> CLICK_METHOD -> ACCOUNT_CHOOSER -> CONSENT -> HANDOFF -> READY

The first half is ordinary page automation: list the buttons that are really on the page, ask which
one to use, click it, read the account tiles that are really on the page, ask which one, and click
it. The second half is the part that has to be small on purpose. A password, OTP, CAPTCHA, passkey or
payment field is **never read and never typed by us**: the flow stops, names what it found, and
waits for the person to say continue.

**Account choice is matched only against tiles read from the page.** The user can say a name or an
index, but the candidate set is the `AccountTile` list the page actually rendered. Free text is not a
candidate: a typed email that is not on the page is a refusal, not a navigation.

**The prompts and the consent card are injected.** `ask_method`, `ask_account`, `confirm` and
`wait_for_user` are async callables supplied by the caller (the orb/card in the running app, scripted
answers in tests). That keeps the browser layer free of UI policy and makes every branch testable
without a screen.

**Every state has a timeout and a cancel path.** The supplied callbacks are awaited under the
state's budget; a timeout, an empty answer, or a `cancel` answer ends the flow with a reason.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace
from enum import Enum
from typing import Any

from .packs import SitePack, load_pack
from .scope import Extension, ScopeError


class State(Enum):
    """The states in §10.2, plus the two terminal states a flow can end in."""

    OPENED = "opened"
    ASK_METHOD = "ask_method"
    CLICK_METHOD = "click_method"
    ACCOUNT_CHOOSER = "account_chooser"
    CONSENT = "consent"
    HANDOFF = "handoff"
    READY = "ready"
    CANCELLED = "cancelled"
    FAILED = "failed"


class HandoffError(Exception):
    """A login handoff could not proceed. Carries the state it stopped in."""

    def __init__(self, message: str, state: State) -> None:
        super().__init__(message)
        self.state = state


@dataclass(frozen=True)
class Method:
    """A real sign-in button or link read from the page."""

    ref: int
    name: str


@dataclass(frozen=True)
class AccountTile:
    """One real account row read from the page. `email` may be masked by the caller."""

    ref: int
    name: str
    email: str = ""


@dataclass(frozen=True)
class Handoff:
    """A stop for the person: the page is waiting on a secret only they can supply."""

    state: State
    reason: str
    detail: str = ""


@dataclass(frozen=True)
class Result:
    """The terminal state of one login attempt."""

    state: State
    detail: str = ""
    account: AccountTile | None = None
    handoff: Handoff | None = None

    @property
    def ready(self) -> bool:
        return self.state is State.READY


# User-facing callbacks. Each returns an answer, or "" / None to cancel.
AskMethod = Callable[[Sequence[Method]], Awaitable[str | None]]
AskAccount = Callable[[Sequence[AccountTile]], Awaitable[str | None]]
Confirm = Callable[[str], Awaitable[bool]]
WaitForUser = Callable[[Handoff], Awaitable[bool]]


@dataclass(frozen=True)
class LoginPacks:
    """The packs a login flow needs: the target site, login wall, and account chooser."""

    site: SitePack
    chooser: SitePack
    login: SitePack

    @classmethod
    def load(cls, site_name: str) -> LoginPacks:
        return cls(
            site=load_pack(site_name),
            chooser=load_pack("google_account_chooser"),
            login=load_pack("generic_login"),
        )


def mask_email(email: str, privacy: bool = False) -> str:
    """Keep the account distinguishable without showing the whole address in privacy mode."""
    text = (email or "").strip()
    if not privacy or "@" not in text:
        return text
    local, _, domain = text.partition("@")
    shown = local[:1] + "…" if local else "…"
    return f"{shown}@{domain}"


class LoginHandoff:
    """One run of the §10.2 state machine against a scoped extension."""

    def __init__(self, packs: LoginPacks, *, extension: Extension,
                 ask_method: AskMethod, ask_account: AskAccount,
                 confirm: Confirm, wait_for_user: WaitForUser,
                 privacy: bool = False, state_timeout: float = 60.0) -> None:
        if (
            extension.step != "login"
            and "auth_grant" in extension.contract.allowed_effects
        ):
            extension = replace(
                extension,
                step="login",
                auth_domains=extension.auth_domains or tuple(packs.chooser.domains),
            )
        self.extension = extension
        self.packs = packs
        self.ask_method = ask_method
        self.ask_account = ask_account
        self.confirm = confirm
        self.wait_for_user = wait_for_user
        self.privacy = privacy
        self.state_timeout = state_timeout
        self.state = State.OPENED

    async def _within(self, coro: Awaitable[Any], state: State) -> Any:
        """A state has a budget. A callback that outlives it is cancelled, not awaited forever."""
        try:
            return await asyncio.wait_for(coro, timeout=self.state_timeout)
        except TimeoutError:
            raise HandoffError(
                f"{state.value}: no answer within {self.state_timeout:.0f}s",
                State.CANCELLED) from None

    async def _reply(self, reply: dict[str, Any], state: State) -> dict[str, Any]:
        """Every extension command is a value; a refusal stops the flow with its reason."""
        if not reply.get("ok"):
            detail = str(reply.get("reason") or reply.get("detail") or "the page refused")
            raise HandoffError(f"{state.value}: {detail}", State.FAILED)
        inner = reply.get("reply")
        if isinstance(inner, dict) and not inner.get("ok"):
            reason = inner.get("reason") or "the page refused"
            raise HandoffError(f"{state.value}: {reason}", State.FAILED)
        return inner if isinstance(inner, dict) else reply

    async def _snapshot(self, state: State) -> dict[str, Any]:
        return await self._reply(await self.extension.snapshot(), state)

    async def _find(self, pack: SitePack, element: str, state: State) -> dict[str, Any]:
        """Resolve each strategy in the pack's order; the first rendered match wins."""
        for strategy in pack.strategies(element):
            found = await self._reply(
                await self.extension.find(strategy.as_message()), state)
            if found.get("ref"):
                return found
        raise HandoffError(f"{state.value}: no {element} on the page", State.FAILED)

    async def _find_all(self, pack: SitePack, element: str, state: State) -> list[dict[str, Any]]:
        """Try every strategy for a multi-element selector in pack order."""
        for strategy in pack.strategies(element):
            try:
                found = await self._reply(
                    await self.extension.find_all(strategy.as_message()), state)
            except HandoffError:
                continue
            elements = found.get("elements") or []
            if elements:
                return list(elements)
        return []

    async def _methods(self) -> list[Method]:
        """Read the method controls selected by the reviewed login-wall pack."""
        elements = await self._find_all(self.packs.login, "login_methods", State.ASK_METHOD)
        seen: set[str] = set()
        methods: list[Method] = []
        for node in elements:
            name = " ".join(str(node.get("name") or "").split())
            if not name or name.casefold() in seen:
                continue
            seen.add(name.casefold())
            methods.append(Method(int(node.get("ref") or 0), name))
        return methods

    @staticmethod
    def _handoff_reason(snapshot: dict[str, Any]) -> str:
        """Identify a secret field, CAPTCHA, or passkey prompt without reading any secret value."""
        for node in snapshot.get("nodes", []):
            if node.get("forbidden"):
                return str(node.get("kind") or "secret")
        haystack = " ".join(
            [str(snapshot.get("title") or "")]
            + [str(node.get("name") or "") for node in snapshot.get("nodes", [])]
        ).casefold()
        for cue, reason in (
            ("captcha", "captcha"),
            ("verify you are human", "captcha"),
            ("i'm not a robot", "captcha"),
            ("passkey", "passkey"),
            ("security key", "passkey"),
            ("webauthn", "passkey"),
        ):
            if cue in haystack:
                return reason
        return ""

    async def _tiles(self) -> list[AccountTile]:
        """Read exactly the account rows selected by the account-chooser pack."""
        elements = await self._find_all(self.packs.chooser, "account_tiles", State.ACCOUNT_CHOOSER)
        tiles: list[AccountTile] = []
        for node in elements:
            name = " ".join(str(node.get("name") or "").split())
            if not name:
                continue
            tiles.append(AccountTile(int(node.get("ref") or 0),
                                     mask_email(name, self.privacy), name))
        return tiles

    @staticmethod
    def _match(answer: str, options: Sequence[Method | AccountTile]) -> int:
        """Match a user's answer against the *rendered* options, never free text."""
        text = " ".join(str(answer or "").split()).casefold()
        if not text:
            return -1
        if text.isdigit():
            index = int(text) - 1
            return index if 0 <= index < len(options) else -1
        candidates = lambda opt: (
            (opt.name, opt.email) if isinstance(opt, AccountTile) and opt.email else (opt.name,)
        )
        for index, option in enumerate(options):
            if any(text == label.casefold() for label in candidates(option)):
                return index
        for index, option in enumerate(options):
            if any(text in label.casefold() for label in candidates(option)):
                return index
        return -1

    async def run(self) -> Result:
        """Run the flow from OPENED to READY, or stop at the person's turn."""
        try:
            return await self._run()
        except HandoffError as exc:
            return Result(exc.state, str(exc))
        except ScopeError as exc:
            return Result(State.FAILED, str(exc))

    async def _run(self) -> Result:
        self.state = State.OPENED
        snapshot = await self._snapshot(self.state)
        try:
            await self._find(self.packs.login, "login_wall", self.state)
        except HandoffError:
            self.state = State.READY
            return Result(State.READY, "no login wall")

        self.state = State.ASK_METHOD
        methods = await self._methods()
        if not methods:
            raise HandoffError(
                "ASK_METHOD: the login wall has no buttons to choose", State.FAILED)
        answer = await self._within(self.ask_method(methods), self.state)
        if not answer:
            return Result(State.CANCELLED, "no login method chosen")
        chosen = self._match(answer, methods)
        if chosen < 0:
            raise HandoffError(
                f"ASK_METHOD: {answer!r} is not one of the page's buttons", State.FAILED)

        self.state = State.CLICK_METHOD
        await self._reply(await self.extension.click(methods[chosen].ref), self.state)

        self.state = State.ACCOUNT_CHOOSER
        tiles = await self._tiles()
        account: AccountTile | None = None
        if tiles:
            answer = await self._within(self.ask_account(tiles), self.state)
            if not answer:
                return Result(State.CANCELLED, "no account chosen")
            picked = self._match(answer, tiles)
            if picked < 0:
                raise HandoffError(
                    f"ACCOUNT_CHOOSER: {answer!r} is not one of the accounts on the page",
                    State.FAILED)
            account = tiles[picked]
            await self._reply(await self.extension.click(account.ref), self.state)

        self.state = State.CONSENT
        # Consent is an auth grant: the user approves the exact action once. It is never inferred
        # from the fact that they asked to sign in.
        label = account.name if account else methods[chosen].name
        approved = await self._within(self.confirm(f"Continue as {label}"), self.state)
        if not approved:
            return Result(State.CANCELLED, "sign-in was not approved")

        self.state = State.HANDOFF
        snapshot = await self._snapshot(self.state)
        kind = self._handoff_reason(snapshot)
        if kind:
            handoff = Handoff(
                self.state, kind,
                f"This page needs your {kind}. Dracula never reads or types it.")
            resumed = await self._within(self.wait_for_user(handoff), self.state)
            if not resumed:
                return Result(State.CANCELLED, "the handoff was not resumed")

        self.state = State.READY
        return Result(State.READY, "signed in", account)
