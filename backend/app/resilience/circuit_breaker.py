"""Circuit breaker: closed -> open after `threshold` consecutive failures, open -> half-open after
`recovery_seconds`, half-open -> closed on a successful probe (or back to open on a failed probe).

Only one probe is in flight while half-open, so a recovering dependency is not stampeded.
The clock is injectable so the state machine is tested without sleeping.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from enum import Enum


class BreakerState(str, Enum):
    closed = "closed"
    open = "open"
    half_open = "half_open"


@dataclass
class Transition:
    at: float
    from_state: str
    to_state: str


@dataclass
class CircuitBreaker:
    threshold: int
    recovery_seconds: float
    clock: object = time.monotonic
    _state: BreakerState = field(default=BreakerState.closed, init=False)
    _failures: int = field(default=0, init=False)
    _opened_at: float = field(default=0.0, init=False)
    _probe_in_flight: bool = field(default=False, init=False)
    transitions: list[Transition] = field(default_factory=list, init=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)

    def __post_init__(self) -> None:
        if self.threshold < 1:
            raise ValueError("threshold must be >= 1")
        if self.recovery_seconds <= 0:
            raise ValueError("recovery_seconds must be > 0")

    def _move(self, to_state: BreakerState) -> None:
        if to_state is not self._state:
            self.transitions.append(Transition(self.clock(), self._state.value, to_state.value))
            self._state = to_state

    @property
    def state(self) -> BreakerState:
        with self._lock:
            if self._state is BreakerState.open and self.clock() - self._opened_at >= self.recovery_seconds:
                self._move(BreakerState.half_open)
                self._probe_in_flight = False
            return self._state

    @property
    def consecutive_failures(self) -> int:
        return self._failures

    def allow(self) -> bool:
        """True if a call may be attempted now. In half-open state only one probe is admitted."""
        state = self.state
        with self._lock:
            if state is BreakerState.closed:
                return True
            if state is BreakerState.open:
                return False
            if not self._probe_in_flight:
                self._probe_in_flight = True
                return True
            return False

    def record_success(self) -> None:
        with self._lock:
            self._failures = 0
            self._probe_in_flight = False
            self._move(BreakerState.closed)

    def record_failure(self) -> None:
        with self._lock:
            self._probe_in_flight = False
            if self._state is BreakerState.half_open:
                self._opened_at = self.clock()
                self._move(BreakerState.open)
                return
            self._failures += 1
            if self._state is BreakerState.closed and self._failures >= self.threshold:
                self._opened_at = self.clock()
                self._move(BreakerState.open)
