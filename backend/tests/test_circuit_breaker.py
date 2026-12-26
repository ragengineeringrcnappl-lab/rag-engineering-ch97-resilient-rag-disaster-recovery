"""Circuit breaker: thresholds, open/half-open/closed transitions, single probe."""

import pytest

from app.resilience.circuit_breaker import BreakerState, CircuitBreaker


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def make(threshold=3, recovery=5.0):
    clock = Clock()
    return CircuitBreaker(threshold, recovery, clock=clock), clock


def test_normal_calls_pass_while_closed():
    breaker, _ = make()
    assert breaker.allow() and breaker.state is BreakerState.closed


def test_opens_exactly_at_threshold_not_before():
    breaker, _ = make(threshold=3)
    breaker.record_failure()
    breaker.record_failure()
    assert breaker.state is BreakerState.closed  # boundary: 2 of 3 failures
    breaker.record_failure()
    assert breaker.state is BreakerState.open  # boundary: 3 of 3 failures


def test_open_rejects_calls_until_recovery_time():
    breaker, clock = make(threshold=1, recovery=5.0)
    breaker.record_failure()
    clock.now = 4.99
    assert breaker.allow() is False
    clock.now = 5.0
    assert breaker.state is BreakerState.half_open


def test_half_open_admits_a_single_probe():
    breaker, clock = make(threshold=1, recovery=1.0)
    breaker.record_failure()
    clock.now = 1.0
    assert breaker.allow() is True  # the probe
    assert breaker.allow() is False  # no second probe while the first is in flight


def test_successful_probe_closes_the_breaker():
    breaker, clock = make(threshold=1, recovery=1.0)
    breaker.record_failure()
    clock.now = 2.0
    assert breaker.allow()
    breaker.record_success()
    assert breaker.state is BreakerState.closed
    assert breaker.consecutive_failures == 0


def test_failed_probe_reopens_and_restarts_the_timer():
    breaker, clock = make(threshold=1, recovery=1.0)
    breaker.record_failure()
    clock.now = 1.0
    assert breaker.allow()
    breaker.record_failure()
    assert breaker.state is BreakerState.open
    clock.now = 1.5  # recovery timer restarted at t=1.0
    assert breaker.allow() is False


def test_success_resets_the_failure_count():
    breaker, _ = make(threshold=3)
    breaker.record_failure()
    breaker.record_failure()
    breaker.record_success()
    breaker.record_failure()
    breaker.record_failure()
    assert breaker.state is BreakerState.closed  # counter restarted by the success


def test_transitions_are_recorded_for_evidence():
    breaker, clock = make(threshold=1, recovery=1.0)
    breaker.record_failure()
    clock.now = 1.0
    _ = breaker.state
    breaker.record_success()
    pairs = [(t.from_state, t.to_state) for t in breaker.transitions]
    assert pairs == [("closed", "open"), ("open", "half_open"), ("half_open", "closed")]


@pytest.mark.parametrize("threshold, recovery", [(0, 1.0), (1, 0.0)])
def test_invalid_configuration_is_refused(threshold, recovery):
    with pytest.raises(ValueError):
        CircuitBreaker(threshold, recovery)
