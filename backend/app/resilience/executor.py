"""ResilientCaller: runs one dependency call under its DependencyPolicy.

Order of protection for every call:
1. circuit breaker (fail fast while open),
2. bulkhead (bounded in-flight calls, waits at most one timeout),
3. per-attempt deadline (the call runs on a worker thread and is abandoned on timeout),
4. bounded retries with exponential backoff and jitter, paid for by the retry budget.

Failures are raised as DependencyError with a reason code. The orchestrator turns reason codes into
fallback_reason values, so operators see *why* an answer was degraded.
"""

from __future__ import annotations

import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field

from app.resilience.circuit_breaker import CircuitBreaker
from app.resilience.policy import DependencyPolicy
from app.resilience.retry_budget import RetryBudget

REASON_CIRCUIT_OPEN = "circuit_open"
REASON_CONCURRENCY = "concurrency_limit"
REASON_TIMEOUT = "timeout"
REASON_BUDGET = "retry_budget_exhausted"
REASON_ERROR = "dependency_error"

_WORKERS = ThreadPoolExecutor(max_workers=32, thread_name_prefix="dep-call")


class DependencyError(RuntimeError):
    """A dependency could not serve the call. `reason` is one of the REASON_* codes."""

    def __init__(self, dependency: str, reason: str, attempts: int, detail: str = "") -> None:
        super().__init__(f"{dependency} unavailable: {reason} after {attempts} attempt(s) {detail}".strip())
        self.dependency = dependency
        self.reason = reason
        self.attempts = attempts


@dataclass
class CallStats:
    requests: int = 0
    attempts: int = 0
    successes: int = 0
    failures: int = 0
    retries: int = 0
    timeouts: int = 0
    rejected_open: int = 0
    rejected_concurrency: int = 0
    budget_exhausted: int = 0
    last_reason: str | None = None
    last_latency_ms: float = 0.0


@dataclass
class ResilientCaller:
    policy: DependencyPolicy
    breaker: CircuitBreaker
    budget: RetryBudget
    sleep: object = time.sleep
    rng: random.Random = field(default_factory=lambda: random.Random(97))
    stats: CallStats = field(default_factory=CallStats)

    def __post_init__(self) -> None:
        self._bulkhead = threading.BoundedSemaphore(self.policy.concurrency_limit)
        self._lock = threading.Lock()

    @property
    def dependency(self) -> str:
        return self.policy.dependency

    def _backoff(self, retry_number: int) -> float:
        raw = self.policy.backoff_base_seconds * (2 ** (retry_number - 1))
        capped = min(self.policy.backoff_max_seconds, raw)
        return capped * self.rng.uniform(0.5, 1.0)  # jitter spreads retries out

    def _run_with_deadline(self, fn, args, kwargs):
        future = _WORKERS.submit(fn, *args, **kwargs)
        try:
            return future.result(timeout=self.policy.timeout_seconds)
        except FutureTimeout as exc:
            future.cancel()  # a running attempt cannot be killed; it is abandoned and its result ignored
            raise TimeoutError(f"attempt exceeded {self.policy.timeout_seconds}s") from exc

    def call(self, fn, *args, **kwargs):
        with self._lock:
            self.stats.requests += 1
        self.budget.deposit()

        if not self.breaker.allow():
            with self._lock:
                self.stats.rejected_open += 1
                self.stats.last_reason = REASON_CIRCUIT_OPEN
            raise DependencyError(self.dependency, REASON_CIRCUIT_OPEN, 0)

        if not self._bulkhead.acquire(timeout=self.policy.timeout_seconds):
            with self._lock:
                self.stats.rejected_concurrency += 1
                self.stats.last_reason = REASON_CONCURRENCY
            raise DependencyError(self.dependency, REASON_CONCURRENCY, 0)

        try:
            attempt = 0
            while True:
                attempt += 1
                started = time.monotonic()
                with self._lock:
                    self.stats.attempts += 1
                try:
                    result = self._run_with_deadline(fn, args, kwargs)
                except Exception as exc:  # noqa: BLE001 - every failure mode is classified below
                    is_timeout = isinstance(exc, TimeoutError)
                    self.breaker.record_failure()
                    with self._lock:
                        self.stats.failures += 1
                        self.stats.last_latency_ms = round((time.monotonic() - started) * 1000, 2)
                        if is_timeout:
                            self.stats.timeouts += 1
                    reason = REASON_TIMEOUT if is_timeout else REASON_ERROR
                    if attempt > self.policy.retry_limit:
                        with self._lock:
                            self.stats.last_reason = reason
                        raise DependencyError(self.dependency, reason, attempt, str(exc)) from exc
                    if not self.breaker.allow():
                        with self._lock:
                            self.stats.last_reason = REASON_CIRCUIT_OPEN
                        raise DependencyError(self.dependency, REASON_CIRCUIT_OPEN, attempt, str(exc)) from exc
                    if not self.budget.try_withdraw():
                        with self._lock:
                            self.stats.budget_exhausted += 1
                            self.stats.last_reason = REASON_BUDGET
                        raise DependencyError(self.dependency, REASON_BUDGET, attempt, str(exc)) from exc
                    with self._lock:
                        self.stats.retries += 1
                    self.sleep(self._backoff(attempt))
                    continue
                self.breaker.record_success()
                with self._lock:
                    self.stats.successes += 1
                    self.stats.last_latency_ms = round((time.monotonic() - started) * 1000, 2)
                    self.stats.last_reason = None
                return result
        finally:
            self._bulkhead.release()


class DependencyRegistry:
    """Holds one ResilientCaller per dependency and reports their health."""

    def __init__(self, policies: dict[str, DependencyPolicy], retry_budget_ratio: float = 0.2, clock=time.monotonic, sleep=time.sleep) -> None:
        self.retry_budget_ratio = retry_budget_ratio
        self._clock = clock
        self._sleep = sleep
        self._callers: dict[str, ResilientCaller] = {}
        self.apply_policies(policies)

    def apply_policies(self, policies: dict[str, DependencyPolicy]) -> None:
        """Replace policies. Breakers and stats are kept for dependencies whose settings did not change."""
        for name, policy in policies.items():
            current = self._callers.get(name)
            if current is not None and current.policy == policy:
                continue
            breaker = CircuitBreaker(policy.circuit_threshold, policy.circuit_recovery_seconds, clock=self._clock)
            self._callers[name] = ResilientCaller(
                policy=policy,
                breaker=breaker,
                budget=RetryBudget(self.retry_budget_ratio),
                sleep=self._sleep,
            )

    def caller(self, name: str) -> ResilientCaller:
        if name not in self._callers:
            raise KeyError(f"no policy for dependency {name!r}")
        return self._callers[name]

    def health(self) -> list[dict]:
        rows = []
        for name in sorted(self._callers):
            caller = self._callers[name]
            rows.append(
                {
                    "dependency": name,
                    "breaker_state": caller.breaker.state.value,
                    "consecutive_failures": caller.breaker.consecutive_failures,
                    "fallback_mode": caller.policy.fallback_mode.value,
                    "timeout_seconds": caller.policy.timeout_seconds,
                    "retry_limit": caller.policy.retry_limit,
                    "concurrency_limit": caller.policy.concurrency_limit,
                    "requests": caller.stats.requests,
                    "attempts": caller.stats.attempts,
                    "retries": caller.stats.retries,
                    "failures": caller.stats.failures,
                    "rejected_open": caller.stats.rejected_open,
                    "last_reason": caller.stats.last_reason,
                    "last_latency_ms": caller.stats.last_latency_ms,
                    "retry_budget_tokens": round(caller.budget.tokens, 2),
                }
            )
        return rows
