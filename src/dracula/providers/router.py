"""Provider selection, health probing, privacy enforcement, model auto-selection and fallback (FR-P4 … FR-P8)."""

from __future__ import annotations

import asyncio
import logging
import random
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import asdict, dataclass, field
from datetime import date
from typing import Any, Literal

from .. import secrets
from ..config import ProviderSpec, all_specs
from ..core.task_supervisor import spawn_tracked
from . import catalog, selector
from .anthropic_native import AnthropicProvider
from .base import Completion, Message, Provider, ProviderError, StreamEvent, TextDelta, ToolSchema
from .gemini_native import GeminiNativeProvider
from .local import LocalModelCapabilities, LocalModelProvider
from .openai_compat import OpenAICompatProvider

log = logging.getLogger(__name__)

Role = Literal["smart", "fast"]

FIRST_EVENT_TIMEOUT_S = 25.0
FIRST_EVENT_TIMEOUT_LOCAL_S = 180.0
MAX_ALTERNATES = 3


@dataclass
class ProviderStatus:
    id: str
    label: str
    local: bool
    needs_key: bool
    has_key: bool
    key_help: str
    state: str = "unknown"  # ok | no_key | unreachable | error | no_model | blocked | testing | unknown
    detail: str = ""
    latency_ms: int | None = None
    models: list[str] = field(default_factory=list)
    model: str | None = None  # model used for demanding requests
    fast_model: str | None = None  # model used for short, simple requests
    auto: bool = False  # True when Dracula chose the models from live tests
    alternates: list[str] = field(default_factory=list)  # other tested models, best first (fallbacks)
    bench: list[dict[str, Any]] = field(default_factory=list)
    bench_at: float | None = None  # unix seconds of the last model test

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Route:
    provider: str
    model: str


ProviderFactory = Callable[[ProviderSpec, str | None], Provider]
BenchStore = Callable[[dict[str, Any] | None], dict[str, Any]]  # call with a patch to save, None to load


def _default_factory(spec: ProviderSpec, key: str | None) -> Provider:
    if spec.kind == "anthropic":
        return AnthropicProvider(spec, key)
    if spec.kind == "gemini_native":
        return GeminiNativeProvider(spec, key)
    if spec.id == "dracula-local":
        return LocalModelProvider(spec, key)
    return OpenAICompatProvider(spec, key)


@dataclass
class _CircuitRecord:
    state: Literal["closed", "open", "half_open"] = "closed"
    failures: int = 0
    opened_at: float = 0.0
    last_error: str = ""
    half_open_probe_active: bool = False


class CircuitBreaker:
    """Per-provider closed -> open -> half_open circuit breaker (Phase C3.4)."""

    def __init__(
        self,
        failure_threshold: int = 3,
        recovery_timeout_s: float = 30.0,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.failure_threshold = max(1, failure_threshold)
        self.recovery_timeout_s = max(0.0, recovery_timeout_s)
        self._clock = clock
        self._records: dict[str, _CircuitRecord] = {}

    def state(self, provider_id: str) -> Literal["closed", "open", "half_open"]:
        rec = self._records.get(provider_id)
        if rec is None:
            return "closed"
        if rec.state == "open" and (self._clock() - rec.opened_at) >= self.recovery_timeout_s:
            return "half_open"
        return rec.state

    def allow(self, provider_id: str) -> bool:
        rec = self._records.setdefault(provider_id, _CircuitRecord())
        if rec.state == "open":
            if (self._clock() - rec.opened_at) < self.recovery_timeout_s:
                return False
            rec.state = "half_open"
            rec.half_open_probe_active = True
            return True
        if rec.state == "half_open":
            if rec.half_open_probe_active:
                return False
            rec.half_open_probe_active = True
            return True
        return True

    def record_success(self, provider_id: str) -> None:
        rec = self._records.setdefault(provider_id, _CircuitRecord())
        rec.state = "closed"
        rec.failures = 0
        rec.opened_at = 0.0
        rec.last_error = ""
        rec.half_open_probe_active = False

    def record_failure(self, provider_id: str, reason: str = "") -> None:
        rec = self._records.setdefault(provider_id, _CircuitRecord())
        rec.half_open_probe_active = False
        if rec.state == "half_open":
            rec.state = "open"
            rec.opened_at = self._clock()
            rec.failures = max(self.failure_threshold, rec.failures + 1)
            rec.last_error = reason[:200]
            return
        rec.failures += 1
        rec.last_error = reason[:200]
        if rec.failures >= self.failure_threshold:
            rec.state = "open"
            rec.opened_at = self._clock()

    def snapshot(self) -> dict[str, dict[str, Any]]:
        return {
            pid: {
                "state": self.state(pid),
                "failures": rec.failures,
                "last_error": rec.last_error,
            }
            for pid, rec in self._records.items()
        }


class Router:
    def __init__(self, get_settings: Callable[[], dict[str, Any]], factory: ProviderFactory = _default_factory,
                 key_lookup: Callable[[str], str | None] = secrets.get_key,
                 bench_store: BenchStore | None = None,
                 *,
                 circuit_breaker: CircuitBreaker | None = None,
                 daily_token_cap: int = 0,
                 retry_attempts: int = 0,
                 max_retry_wait_s: float = 5.0,
                 hedge_delay_s: float | None = None,
                 sleep_fn: Callable[[float], Awaitable[Any]] = asyncio.sleep) -> None:
        self._get_settings = get_settings
        self._factory = factory
        self._key_lookup = key_lookup
        self._clients: dict[str, tuple[str | None, Provider]] = {}
        self._status: dict[str, ProviderStatus] = {}
        self._bench_store = bench_store
        self._bench: dict[str, dict[str, Any]] = dict(bench_store(None)) if bench_store else {}
        self._bench_tasks: dict[str, asyncio.Task[None]] = {}
        self.on_change: Callable[[], Awaitable[None]] | None = None
        self.circuit = circuit_breaker or CircuitBreaker()
        self._daily_cap_override = max(0, int(daily_token_cap))
        self._retry_attempts = max(0, int(retry_attempts))
        self._max_retry_wait_s = max(0.0, float(max_retry_wait_s))
        self._hedge_delay_s = hedge_delay_s
        self._sleep = sleep_fn
        self._daily_date = date.today().isoformat()
        self._daily_input_tokens = 0
        self._daily_output_tokens = 0
        self._local_capabilities: dict[str, LocalModelCapabilities] = {}

    # -- clients --------------------------------------------------------------------------------

    def _client(self, spec: ProviderSpec) -> Provider:
        key = self._key_lookup(spec.id) if spec.needs_key else None
        cached = self._clients.get(spec.id)
        if cached and cached[0] == key:
            return cached[1]
        client = self._factory(spec, key)
        self._clients[spec.id] = (key, client)
        return client

    async def aclose(self) -> None:
        for task in self._bench_tasks.values():
            task.cancel()
        for _, client in self._clients.values():
            try:
                await client.aclose()
            except Exception:
                log.debug("provider close failed", exc_info=True)

    # -- health ---------------------------------------------------------------------------------

    def specs(self) -> list[ProviderSpec]:
        """Built-in providers plus the user's custom endpoints."""
        return all_specs(self._get_settings())

    def spec(self, provider_id: str) -> ProviderSpec | None:
        return next((s for s in self.specs() if s.id == provider_id), None)

    def label(self, provider_id: str) -> str:
        spec = self.spec(provider_id)
        return spec.label if spec else provider_id

    def statuses(self) -> list[ProviderStatus]:
        return [self._status[p.id] for p in self.specs() if p.id in self._status]

    async def probe(self, retest: bool = False) -> list[ProviderStatus]:
        """Check every provider. `retest` discards saved model tests so they run again."""
        if retest:
            self._bench.clear()
        settings = self._get_settings()
        results = await asyncio.gather(*(self._probe_one(p, settings) for p in all_specs(settings)))
        self._status = {s.id: s for s in results}
        return results

    async def wait_for_tests(self) -> None:
        """Block until running model tests finish (used by tests and first-run flows)."""
        while self._bench_tasks:
            await asyncio.gather(*list(self._bench_tasks.values()), return_exceptions=True)

    async def _probe_one(self, spec: ProviderSpec, settings: dict[str, Any]) -> ProviderStatus:
        has_key = bool(self._key_lookup(spec.id)) if spec.needs_key else True
        st = ProviderStatus(spec.id, spec.label, spec.local, spec.needs_key, has_key, spec.key_help)
        if settings["privacy_mode"] == "local" and not spec.local:
            st.state, st.detail = "blocked", "Blocked by Local-only privacy mode."
            return st
        if spec.needs_key and not has_key:
            st.state, st.detail = "no_key", "No API key."
            return st
        client = self._client(spec)
        started = time.perf_counter()
        try:
            st.models = await client.list_models()
            if not st.models and not spec.local:
                st.models = catalog.fallback_models(spec.id)
        except ProviderError as exc:
            st.state = "unreachable" if exc.kind in ("unreachable", "timeout") else "error"
            st.detail = "Not running." if spec.local and st.state == "unreachable" else str(exc)
            return st
        except Exception as exc:
            log.warning("probe of %s failed: %s", spec.id, type(exc).__name__)
            st.state, st.detail = "error", f"Probe failed ({type(exc).__name__})."
            return st
        st.latency_ms = int((time.perf_counter() - started) * 1000)
        if isinstance(client, LocalModelProvider):
            self._local_capabilities[spec.id] = client.capabilities

        pinned = settings["models"].get(spec.id)
        if pinned:
            st.model = st.fast_model = pinned  # an explicit choice in Settings always wins
        elif spec.local:
            if spec.id == "lmstudio" and isinstance(client, OpenAICompatProvider):
                loaded = await client.loaded_models()
                st.model = loaded[0] if loaded else (st.models[0] if len(st.models) == 1 else None)
            elif len(st.models) == 1:
                st.model = st.models[0]
            st.fast_model = st.model
        else:
            self._auto_select(spec, client, st)

        if st.model:
            st.state = "ok"
        elif st.state != "testing":
            st.state = "no_model"
            st.detail = st.detail or ("No model loaded — load one in LM Studio or choose one in Settings."
                                      if spec.id == "lmstudio" else "Choose a model in Settings.")
        return st

    # -- automatic model selection ----------------------------------------------------------------

    def _auto_select(self, spec: ProviderSpec, client: Provider, st: ProviderStatus) -> None:
        st.auto = True
        sig = selector.signature(st.models)
        saved = self._bench.get(spec.id)
        fresh = bool(saved and saved.get("sig") == sig and time.time() - saved.get("at", 0) < selector.BENCH_TTL_S)
        if saved and saved.get("sig") == sig:
            results = [selector.Bench(**r) for r in saved.get("results", [])]
            st.bench = sorted(saved.get("results", []), key=lambda r: (not r["tool_ok"], r["latency_ms"]))
            st.bench_at = saved.get("at")
            st.model, st.fast_model = selector.choose(results)
            st.alternates = [m for m in selector.ranked(results) if m not in (st.model, st.fast_model)][:MAX_ALTERNATES]
            if not st.model and fresh:
                st.detail = "None of this provider's models handled a tool call. Choose one manually in Settings."
        if fresh:
            return
        if spec.id not in self._bench_tasks:
            self._bench_tasks[spec.id] = spawn_tracked(
                self._run_bench(spec, client, st.models, sig),
                name=f"bench:{spec.id}",
            )
        if not st.model:  # nothing usable yet: say so; otherwise keep serving with the previous choice
            st.state = "testing"
            st.detail = f"Testing {len(selector.shortlist(st.models))} models for tool use and speed…"

    async def _run_bench(self, spec: ProviderSpec, client: Provider, models: list[str], sig: str) -> None:
        try:
            results = await selector.benchmark(client, models)
            entry = {"sig": sig, "at": time.time(), "results": [r.to_json() for r in results]}
            self._bench[spec.id] = entry
            if self._bench_store:
                await asyncio.to_thread(self._bench_store, {spec.id: entry})
            log.info("model test for %s: %d of %d handle tools", spec.id, sum(r.tool_ok for r in results), len(results))
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("model test for %s failed", spec.id)
        finally:
            self._bench_tasks.pop(spec.id, None)
        if self.on_change:
            await self.on_change()

    # -- budget & resilience --------------------------------------------------------------------

    def _roll_day(self) -> None:
        today = date.today().isoformat()
        if today != self._daily_date:
            self._daily_date = today
            self._daily_input_tokens = 0
            self._daily_output_tokens = 0

    def daily_token_cap(self) -> int:
        settings = self._get_settings()
        cfg_cap = (settings.get("routing") or {}).get("daily_token_cap")
        if cfg_cap is None:
            cfg_cap = (settings.get("advanced") or {}).get("daily_token_cap")
        if cfg_cap is not None:
            return max(0, int(cfg_cap))
        return self._daily_cap_override

    def daily_tokens_used(self) -> int:
        self._roll_day()
        return self._daily_input_tokens + self._daily_output_tokens

    def budget_exceeded(self) -> bool:
        cap = self.daily_token_cap()
        return cap > 0 and self.daily_tokens_used() >= cap

    def record_usage(self, input_tokens: int, output_tokens: int) -> None:
        self._roll_day()
        self._daily_input_tokens += max(0, int(input_tokens))
        self._daily_output_tokens += max(0, int(output_tokens))

    def budget_snapshot(self) -> dict[str, Any]:
        used = self.daily_tokens_used()
        cap = self.daily_token_cap()
        return {
            "date": self._daily_date,
            "input_tokens": self._daily_input_tokens,
            "output_tokens": self._daily_output_tokens,
            "total_tokens": used,
            "daily_token_cap": cap,
            "exceeded": cap > 0 and used >= cap,
        }

    def circuit_states(self) -> dict[str, dict[str, Any]]:
        return self.circuit.snapshot()

    def local_owns(self, provider_id: str, task: str) -> bool:
        """True only if a probed local provider explicitly declares ownership of `task` (C3.8)."""
        caps = self._local_capabilities.get(provider_id)
        return bool(caps and task in caps.tasks)

    # -- routing --------------------------------------------------------------------------------

    def candidates(self, role: Role = "smart", *, task: str | None = None) -> list[Route]:
        """Ordered routes permitted by privacy mode and routing mode. Enforced here, not in the UI."""
        settings = self._get_settings()
        routing = settings["routing"]
        mode = settings["privacy_mode"]  # local: local runtimes only · cloud: cloud only · hybrid: both
        if routing["mode"] == "manual" and routing.get("manual_provider"):
            order = [routing["manual_provider"]]
        else:
            known = {s.id: s for s in all_specs(settings)}
            order = [p for p in routing["order"] if p in known]
            order += [pid for pid in known if pid not in order]
        by_id = {s.id: s for s in all_specs(settings)}
        routes: list[Route] = []
        for pid in order:
            spec = by_id.get(pid)
            st = self._status.get(pid)
            if not spec or not st or st.state != "ok" or not st.model:
                continue
            if (mode == "local" and not spec.local) or (mode == "cloud" and spec.local):
                continue
            if pid == "dracula-local" and routing["mode"] != "manual" and not self.local_owns(pid, task or "chat"):
                continue
            first = (st.fast_model or st.model) if role == "fast" else st.model
            routes.append(Route(pid, first))
            # The provider's other tested models are the next fallbacks before moving to another provider.
            for other in (st.model, st.fast_model, *st.alternates):
                if other and all(r.model != other or r.provider != pid for r in routes):
                    routes.append(Route(pid, other))
        return routes

    def _retry_delay(self, exc: ProviderError, attempt: int) -> float | None:
        if exc.retry_after_s is not None:
            if exc.retry_after_s > self._max_retry_wait_s > 0:
                return None  # server asked to wait longer than ceiling: fail over to backup route immediately
            return max(0.0, min(exc.retry_after_s, self._max_retry_wait_s or exc.retry_after_s))
        if self._retry_attempts <= 0 or attempt >= self._retry_attempts:
            return None
        if exc.kind == "rate_limit":
            base = min(6.0, 1.5 * (2 ** attempt))
            return base + random.uniform(0.0, 0.25)
        base = min(4.0, 0.25 * (2 ** attempt))
        jitter = random.uniform(0.0, 0.15)
        return base + jitter

    async def _close_stream(self, stream: Any) -> None:
        aclose = getattr(stream, "aclose", None)
        if aclose:
            try:
                await aclose()
            except Exception:
                log.debug("closing a stalled stream failed", exc_info=True)

    async def _pull_first_with_hedge(
        self,
        route: Route,
        spec: ProviderSpec,
        client: Provider,
        next_candidate: tuple[Route, ProviderSpec, Provider] | None,
        system: str,
        messages: list[Message],
        tools: list[ToolSchema],
        hedge_delay_s: float | None,
    ) -> tuple[Route, ProviderSpec, Any, StreamEvent]:
        """Pull first event from primary; optionally launch secondary candidate after `hedge_delay_s`."""
        wait = FIRST_EVENT_TIMEOUT_LOCAL_S if spec.local else FIRST_EVENT_TIMEOUT_S
        primary_stream = client.stream(route.model, system, messages, tools)
        if not hedge_delay_s or hedge_delay_s <= 0 or next_candidate is None:
            try:
                first = await asyncio.wait_for(anext(primary_stream), timeout=wait)
                return route, spec, primary_stream, first
            except TimeoutError as exc:
                await self._close_stream(primary_stream)
                raise ProviderError(
                    f"{spec.label} did not respond within {wait:.0f} s.", retryable=True, kind="timeout"
                ) from exc
            except Exception:
                await self._close_stream(primary_stream)
                raise

        sec_route, sec_spec, sec_client = next_candidate
        sec_stream: Any = None
        primary_task: asyncio.Task[StreamEvent] = spawn_tracked(anext(primary_stream), name=f"hedge:primary:{route.provider}")
        sec_task: asyncio.Task[StreamEvent] | None = None
        try:
            done, _ = await asyncio.wait({primary_task}, timeout=min(wait, hedge_delay_s))
            if primary_task in done:
                first = primary_task.result()
                return route, spec, primary_stream, first

            # Hedged fallback (C3.4): start the secondary candidate while keeping primary in flight.
            sec_stream = sec_client.stream(sec_route.model, system, messages, tools)
            sec_task = spawn_tracked(anext(sec_stream), name=f"hedge:secondary:{sec_route.provider}")
            pending: set[asyncio.Task[StreamEvent]] = {primary_task, sec_task}
            remaining_wait = FIRST_EVENT_TIMEOUT_LOCAL_S if sec_spec.local else FIRST_EVENT_TIMEOUT_S
            while pending:
                finished, pending = await asyncio.wait(
                    pending, timeout=max(wait, remaining_wait), return_when=asyncio.FIRST_COMPLETED
                )
                if not finished:
                    raise ProviderError(
                        f"{spec.label} and hedged fallback {sec_spec.label} timed out.",
                        retryable=True,
                        kind="timeout",
                    )
                for task in finished:
                    try:
                        first = task.result()
                    except Exception as exc:
                        if pending:
                            log.debug("hedged leg raised %s; waiting on sibling", type(exc).__name__)
                            continue
                        raise
                    if task is primary_task:
                        if sec_task is not None and not sec_task.done():
                            sec_task.cancel()
                        if sec_stream is not None:
                            await self._close_stream(sec_stream)
                        return route, spec, primary_stream, first
                    if not primary_task.done():
                        primary_task.cancel()
                    await self._close_stream(primary_stream)
                    return sec_route, sec_spec, sec_stream, first
            raise ProviderError("No hedged provider responded.", retryable=True, kind="timeout")
        except BaseException:
            for t in (primary_task, sec_task):
                if t is not None and not t.done():
                    t.cancel()
            await self._close_stream(primary_stream)
            if sec_stream is not None:
                await self._close_stream(sec_stream)
            raise

    async def stream(
        self,
        system: str,
        messages: list[Message],
        tools: list[ToolSchema],
        role: Role = "smart",
        *,
        allow_fallback: bool = True,
        task: str | None = None,
        retry_attempts: int | None = None,
        hedge_delay_s: float | None = None,
    ) -> AsyncIterator[Route | StreamEvent]:
        """Yield the chosen Route, then stream events. Honours circuit breaker, Retry-After, hedging & idempotency."""
        if self.budget_exceeded():
            cap = self.daily_token_cap()
            raise ProviderError(
                f"Daily token cap reached ({self.daily_tokens_used():,}/{cap:,} tokens). "
                "Raise routing.daily_token_cap in Settings or wait until tomorrow.",
                retryable=False,
                kind="budget",
            )

        routes = self.candidates(role, task=task)
        if not routes:
            await self.probe()
            routes = self.candidates(role, task=task)
        if not routes:
            if any(s.state == "testing" for s in self._status.values()):
                raise ProviderError("Still testing which models work — try again in a few seconds.",
                                    retryable=False, kind="unreachable")
            mode = self._get_settings()["privacy_mode"]
            hint = (" Local-only mode is on and no local runtime has a model ready." if mode == "local"
                    else " Add an API key or start a local runtime in Settings.")
            raise ProviderError("No model provider is available." + hint, retryable=False, kind="unreachable")

        eligible: list[Route] = []
        skipped_circuits = 0
        for r in routes:
            if self.circuit.allow(r.provider):
                eligible.append(r)
            else:
                skipped_circuits += 1
        if not eligible:
            raise ProviderError(
                f"All configured providers are paused by circuit breakers ({skipped_circuits} open). Try again shortly.",
                retryable=True,
                kind="unreachable",
            )

        effective_retries = self._retry_attempts if retry_attempts is None else max(0, retry_attempts)
        effective_hedge = self._hedge_delay_s if hedge_delay_s is None else hedge_delay_s
        errors: list[str] = []
        idx = 0
        while idx < len(eligible):
            route = eligible[idx]
            spec = self.spec(route.provider)
            if spec is None:
                idx += 1
                continue
            client = self._client(spec)

            next_candidate: tuple[Route, ProviderSpec, Provider] | None = None
            if allow_fallback and idx + 1 < len(eligible):
                nxt = eligible[idx + 1]
                nxt_spec = self.spec(nxt.provider)
                if nxt_spec is not None:
                    next_candidate = (nxt, nxt_spec, self._client(nxt_spec))

            produced = False
            chosen_route = route
            chosen_stream: Any = None
            attempt = 0
            while True:
                try:
                    chosen_route, _, chosen_stream, first = await self._pull_first_with_hedge(
                        route,
                        spec,
                        client,
                        next_candidate if attempt == 0 else None,
                        system,
                        messages,
                        tools,
                        effective_hedge if allow_fallback else None,
                    )
                    produced = True
                    yield chosen_route
                    yield first
                    if isinstance(first, Completion):
                        self.record_usage(first.input_tokens, first.output_tokens)
                        self.circuit.record_success(chosen_route.provider)
                        return
                    async for event in chosen_stream:
                        yield event
                        if isinstance(event, Completion):
                            self.record_usage(event.input_tokens, event.output_tokens)
                            self.circuit.record_success(chosen_route.provider)
                            return
                    self.circuit.record_success(chosen_route.provider)
                    return
                except StopAsyncIteration:
                    errors.append(f"{chosen_route.provider}: empty response")
                    self.circuit.record_failure(chosen_route.provider, "empty response")
                    if not allow_fallback:
                        raise ProviderError(
                            f"{chosen_route.provider} returned an empty response after side effects began; not replaying.",
                            retryable=False,
                            kind="server",
                        )
                    break
                except ProviderError as exc:
                    if produced or not exc.retryable:
                        self.circuit.record_failure(chosen_route.provider, str(exc))
                        raise

                    # Retry the exact same route on rate_limit (429) even after side effects began: zero bytes
                    # were produced on this turn and no backup provider is touched, so no side effect replays.
                    if exc.kind == "rate_limit":
                        rl_limit = max(2, effective_retries)
                        if exc.retry_after_s is not None and (
                            self._max_retry_wait_s <= 0 or exc.retry_after_s <= self._max_retry_wait_s
                        ):
                            rl_delay: float | None = max(0.0, exc.retry_after_s) if attempt < rl_limit else None
                        elif attempt < rl_limit:
                            rl_delay = min(6.0, 1.5 * (2 ** attempt)) + random.uniform(0.0, 0.25)
                        else:
                            rl_delay = None
                        if rl_delay is not None:
                            attempt += 1
                            log.info("%s/%s rate limited; backing off %.2fs before retry", route.provider, route.model, rl_delay)
                            if rl_delay > 0:
                                await self._sleep(rl_delay)
                            continue

                    if not allow_fallback:
                        self.circuit.record_failure(chosen_route.provider, str(exc))
                        raise ProviderError(
                            f"{exc} (Fallback/retry blocked by idempotency guard because side effects have started.)",
                            retryable=False,
                            kind=exc.kind,
                            retry_after_s=exc.retry_after_s,
                        ) from exc

                    # Retry same route when Retry-After fits inside ceiling OR when explicit retries/single-route recovery applies.
                    delay: float | None = None
                    if exc.retry_after_s is not None and (self._max_retry_wait_s <= 0 or exc.retry_after_s <= self._max_retry_wait_s):
                        if attempt < max(1, effective_retries):
                            delay = max(0.0, exc.retry_after_s)
                    elif exc.kind != "timeout" and attempt < effective_retries:
                        delay = self._retry_delay(exc, attempt)

                    if delay is not None:
                        attempt += 1
                        log.info("%s/%s transient error (%s); retrying in %.2fs", route.provider, route.model, exc.kind, delay)
                        if delay > 0:
                            await self._sleep(delay)
                        continue

                    log.warning("%s/%s failed (%s); trying next", route.provider, route.model, exc.kind)
                    errors.append(str(exc))
                    self.circuit.record_failure(route.provider, str(exc))
                    st = self._status.get(route.provider)
                    if st and exc.kind in ("unreachable", "auth"):
                        st.state, st.detail = ("error" if exc.kind == "auth" else "unreachable"), str(exc)
                    break
                finally:
                    if not produced and chosen_stream is not None:
                        await self._close_stream(chosen_stream)
            idx += 1

        raise ProviderError("All providers failed. " + " ".join(dict.fromkeys(errors)), retryable=False,
                            kind="unreachable")


__all__ = [
    "CircuitBreaker",
    "LocalModelCapabilities",
    "LocalModelProvider",
    "ProviderStatus",
    "Role",
    "Route",
    "Router",
    "TextDelta",
]
