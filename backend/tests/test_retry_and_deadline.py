"""ResilientCaller: bounded attempts, backoff, deadlines, retry budget, breaker and bulkhead integration."""

import threading
import time

import pytest

from app.resilience.circuit_breaker import BreakerState, CircuitBreaker
from app.resilience.executor import (
    REASON_BUDGET, REASON_CIRCUIT_OPEN, REASON_CONCURRENCY, REASON_ERROR, REASON_TIMEOUT,
    DependencyError, ResilientCaller,
)
from app.resilience.policy import DependencyPolicy, FallbackMode
from app.resilience.retry_budget import RetryBudget


def policy(**overrides) -> DependencyPolicy:
    base = dict(
        dependency="vector_store", timeout_seconds=0.5, retry_limit=2, backoff_base_seconds=0.01,
        backoff_max_seconds=0.05, circuit_threshold=100, circuit_recovery_seconds=5.0,
        concurrency_limit=4, fallback_mode=FallbackMode.cached_procedure,
    )
    base.update(overrides)
    return DependencyPolicy(**base)


def caller(p=None, budget=None, sleeps=None):
    p = p or policy()
    recorded = sleeps if sleeps is not None else []
    return ResilientCaller(
        policy=p,
        breaker=CircuitBreaker(p.circuit_threshold, p.circuit_recovery_seconds),
        budget=budget or RetryBudget(ratio=1.0, floor=100.0, cap=1000.0),
        sleep=recorded.append,
    )


def test_success_on_first_attempt_makes_one_attempt():
    c = caller()
    assert c.call(lambda: 42) == 42
    assert c.stats.attempts == 1 and c.stats.retries == 0 and c.stats.successes == 1


def test_transient_failure_is_retried_then_succeeds():
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] < 2:
            raise ConnectionError("blip")
        return "ok"

    c = caller()
    assert c.call(flaky) == "ok"
    assert calls["n"] == 2 and c.stats.retries == 1


def test_attempts_never_exceed_one_plus_retry_limit():
    c = caller(policy(retry_limit=2))
    with pytest.raises(DependencyError) as info:
        c.call(lambda: (_ for _ in ()).throw(RuntimeError("down")))
    assert info.value.reason == REASON_ERROR
    assert c.stats.attempts == 3  # boundary: 1 + retry_limit


def test_zero_retry_limit_means_single_attempt():
    c = caller(policy(retry_limit=0))
    with pytest.raises(DependencyError):
        c.call(lambda: 1 / 0)
    assert c.stats.attempts == 1 and c.stats.retries == 0


def test_backoff_grows_exponentially_and_is_capped():
    sleeps: list[float] = []
    c = caller(policy(retry_limit=5, backoff_base_seconds=0.1, backoff_max_seconds=0.3), sleeps=sleeps)
    with pytest.raises(DependencyError):
        c.call(lambda: 1 / 0)
    assert len(sleeps) == 5
    # jitter is uniform in [0.5, 1.0] of the capped delay: 0.1, 0.2, 0.3(cap), 0.3, 0.3
    assert 0.05 <= sleeps[0] <= 0.1
    assert 0.1 <= sleeps[1] <= 0.2
    assert all(s <= 0.3 for s in sleeps)


def test_deadline_turns_a_hanging_call_into_a_timeout():
    release = threading.Event()

    def hang():
        release.wait(2)
        return "late"

    c = caller(policy(timeout_seconds=0.05, retry_limit=0))
    started = time.monotonic()
    with pytest.raises(DependencyError) as info:
        c.call(hang)
    release.set()
    assert info.value.reason == REASON_TIMEOUT
    assert time.monotonic() - started < 1.0  # bounded: the caller did not wait for the hang
    assert c.stats.timeouts == 1


def test_retry_budget_stops_a_retry_storm():
    budget = RetryBudget(ratio=0.2, floor=3.0, cap=50.0)
    c = caller(policy(retry_limit=2), budget=budget)
    reasons = []
    for _ in range(100):
        try:
            c.call(lambda: 1 / 0)
        except DependencyError as exc:
            reasons.append(exc.reason)
    retries = c.stats.retries
    assert retries <= 3 + 0.2 * 100 + 1  # floor plus 20 percent of first attempts
    assert REASON_BUDGET in reasons
    assert c.stats.attempts <= 100 * 3


def test_open_breaker_rejects_without_calling_the_dependency():
    invoked = {"n": 0}

    def counted():
        invoked["n"] += 1
        raise RuntimeError("down")

    p = policy(circuit_threshold=2, retry_limit=0)
    c = caller(p)
    for _ in range(2):
        with pytest.raises(DependencyError):
            c.call(counted)
    assert c.breaker.state is BreakerState.open
    before = invoked["n"]
    with pytest.raises(DependencyError) as info:
        c.call(counted)
    assert info.value.reason == REASON_CIRCUIT_OPEN
    assert invoked["n"] == before  # negative: no call while open
    assert c.stats.rejected_open == 1


def test_breaker_opened_mid_retry_stops_further_retries():
    p = policy(circuit_threshold=2, retry_limit=5)
    c = caller(p)
    with pytest.raises(DependencyError) as info:
        c.call(lambda: 1 / 0)
    assert info.value.reason == REASON_CIRCUIT_OPEN
    assert c.stats.attempts == 2


def test_bulkhead_limits_in_flight_calls():
    p = policy(concurrency_limit=1, timeout_seconds=0.05, retry_limit=0)
    c = caller(p)
    assert c._bulkhead.acquire(blocking=False)  # one in-flight call holds the only slot
    try:
        with pytest.raises(DependencyError) as info:
            c.call(lambda: "second")
        assert info.value.reason == REASON_CONCURRENCY
        assert c.stats.rejected_concurrency == 1
    finally:
        c._bulkhead.release()
    assert c.call(lambda: "after release") == "after release"  # slot freed: calls flow again


def test_recovery_after_the_fault_clears():
    state = {"down": True}

    def dep():
        if state["down"]:
            raise RuntimeError("outage")
        return "healthy"

    p = policy(circuit_threshold=1, retry_limit=0, circuit_recovery_seconds=0.05)
    c = caller(p)
    with pytest.raises(DependencyError):
        c.call(dep)
    assert c.breaker.state is BreakerState.open
    state["down"] = False
    time.sleep(0.08)
    assert c.call(dep) == "healthy"
    assert c.breaker.state is BreakerState.closed
