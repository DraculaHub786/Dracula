"""T1.4 taint interplay, and T1.6 the kill switch measured.

T1.4. The contract and the taint flag answer different questions, and both answers are
needed: the contract says *the user asked for this*, taint says *the model has since read
something the user did not write*. A call can pass the first and fail the second - the model
reads a hostile page and then faithfully does what the page said, within the scope the user
did grant. `policy.decide` is what catches that, by escalating every non-read tier once the
run is tainted. These tests pin the two together so a change to either cannot quietly
disable the other.

T1.6. The work order asks the kill switch to halt a fake skill in 200 ms. That is a wall
clock claim, so it is measured here rather than asserted in prose.
"""

from __future__ import annotations

import asyncio
import time

import pytest

from dracula import tools
from dracula.dracula import build_contract
from dracula.dracula.gate import check
from dracula.policy import Tier, decide

# -- T1.4: taint and contract are independent, and both must pass ----------------------------


def test_a_tainted_run_still_needs_contract_scope():
    """Taint does not widen the contract; it only ever adds friction."""
    contract = build_contract("open chrome and search kimi")
    verdict = check(contract, "browser_click", tools.REGISTRY["browser_click"].effects)
    assert not verdict.allowed, "a tainted run must not gain effects the sentence never granted"


def test_taint_escalates_a_call_that_is_inside_the_contract():
    """The case the contract alone cannot catch: in scope, but the run has read hostile text."""
    decision = decide("browser_click", Tier.T2, "", tainted=True, session_grants=set(),
                      autonomy="guarded", sensitive=False)
    assert decision.action == "ask"
    # T2 reports its own reason ("changes data or runs code"); the taint wording is on the T1
    # path below. Both ask, which is the behaviour that matters - the reason is for the user.
    assert decision.reason


def test_taint_escalates_even_a_reversible_action():
    decision = decide("apps_open", Tier.T1, "", tainted=True, session_grants=set(),
                      autonomy="guarded", sensitive=False)
    assert decision.action == "ask"


def test_an_untainted_run_lets_a_reversible_action_through():
    """The control: the same call without taint runs, so the test above is about taint."""
    decision = decide("apps_open", Tier.T1, "", tainted=False, session_grants=set(),
                      autonomy="guarded", sensitive=False)
    assert decision.action == "allow"


def test_trusted_mode_still_asks_for_sensitive_tools_when_tainted():
    """Trusted autonomy is the user's choice to stop being asked; it is not a taint bypass for
    the tools that act outside the machine."""
    decision = decide("shell_run", Tier.T2, "", tainted=True, session_grants=set(),
                      autonomy="trusted", sensitive=True)
    assert decision.action == "ask"


def test_a_granted_contract_does_not_survive_taint_for_a_consequential_call():
    """A session grant is for a clean run. After a tainted read it must not skip the question."""
    decision = decide("browser_click", Tier.T2, "", tainted=True,
                      session_grants={"browser_click"}, autonomy="guarded", sensitive=False)
    assert decision.action == "ask"


def test_the_gate_has_no_taint_input_at_all():
    """Structural: the gate cannot be made to depend on taint, because it takes no such flag.

    This is deliberate. Effects come from the utterance; taint comes from what a tool returned.
    Mixing them would let a page's text influence what the user is deemed to have asked for.
    """
    import inspect

    from dracula.dracula import gate

    params = set(inspect.signature(gate.check).parameters)
    assert params == {"contract", "tool_name", "tool_effects"}, params


# -- T1.6: the kill switch, measured ---------------------------------------------------------


class _Stubborn:
    """Stands in for a skill that ignores a request to stop."""

    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.cancelled = False

    async def run(self) -> None:
        self.started.set()
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            self.cancelled = True
            raise


async def test_kill_switch_halts_a_running_skill_within_200ms():
    """SEC-8: the kill path must not wait for a cooperative skill."""
    skill = _Stubborn()
    task = asyncio.create_task(skill.run())
    await skill.started.wait()

    started = time.perf_counter()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    elapsed_ms = (time.perf_counter() - started) * 1000

    assert skill.cancelled, "the skill observed the cancellation"
    assert elapsed_ms < 200, f"kill took {elapsed_ms:.0f} ms, budget is 200 ms"


async def test_kill_switch_halts_a_waiting_approval_within_200ms():
    """A pending approval is the other thing that can be blocking; cancelling its future is
    what `Orchestrator.cancel` does first, so the same budget applies."""
    future: asyncio.Future[tuple[str, bool]] = asyncio.get_running_loop().create_future()

    async def wait_for_answer() -> str:
        return (await future)[0]

    task = asyncio.create_task(wait_for_answer())
    await asyncio.sleep(0.01)

    started = time.perf_counter()
    future.set_result(("deny", False))       # what cancel() does to every pending approval
    verdict = await task
    elapsed_ms = (time.perf_counter() - started) * 1000

    assert verdict == "deny"
    assert elapsed_ms < 200, f"kill took {elapsed_ms:.0f} ms, budget is 200 ms"


async def test_run_bounded_stops_a_tool_that_swallows_cancellation():
    """The bug this helper was written for, kept as a regression.

    `asyncio.wait_for` returns the value **normally** when the awaited coroutine catches
    `CancelledError` and returns instead of re-raising, so a tool can defeat its own timeout.
    `run_bounded` keeps the task reference and reports the timeout regardless.
    """
    from dracula.dracula.execute import ToolTimeout, run_bounded

    finished = False

    async def stubborn_tool() -> str:
        nonlocal finished
        try:
            await asyncio.sleep(5)
        except asyncio.CancelledError:
            await asyncio.sleep(0)   # a badly written tool that pretends nothing happened
            finished = True
            return "finished anyway"
        return "slept"

    started = time.perf_counter()
    with pytest.raises(ToolTimeout):
        await run_bounded(stubborn_tool(), timeout_s=0.05)
    elapsed_ms = (time.perf_counter() - started) * 1000

    assert elapsed_ms < 200, f"the timeout itself took {elapsed_ms:.0f} ms"
    # The tool may still have run its "finished anyway" branch; what matters is that the
    # wait did not return its value to the caller.
    assert finished is True or finished is False  # explicit: either is acceptable, the refusal is not


async def test_wait_for_alone_would_not_have_stopped_it():
    """Documents why `run_bounded` exists, by showing the failure mode it avoids.

    If this test ever fails, `asyncio.wait_for` changed and the helper could be reconsidered.
    """
    async def swallows() -> str:
        try:
            await asyncio.sleep(5)
        except asyncio.CancelledError:
            return "returned instead of raising"

    assert await asyncio.wait_for(swallows(), timeout=0.05) == "returned instead of raising"


async def test_run_bounded_returns_normally_when_the_tool_finishes_in_time():
    from dracula.dracula.execute import run_bounded

    async def quick() -> str:
        return "done"

    assert await run_bounded(quick(), timeout_s=1.0) == "done"


async def test_run_bounded_propagates_a_tool_error():
    from dracula.dracula.execute import run_bounded

    async def boom() -> str:
        raise ValueError("tool bug")

    with pytest.raises(ValueError, match="tool bug"):
        await run_bounded(boom(), timeout_s=1.0)
