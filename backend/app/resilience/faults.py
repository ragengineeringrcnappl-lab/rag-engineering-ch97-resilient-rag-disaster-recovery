"""Dev-only fault injection. Disabled unless FAULT_INJECTION_ENABLED=true (off by default).

Dependency wrappers call `apply(dependency)` before the real call. Depending on the active fault:
* fail     raises InjectedFault (simulates an outage or a 5xx from the dependency)
* latency  sleeps for latency_ms (simulates a slow dependency or a queue backlog)
* corrupt  returns "corrupt" so the writer stores damaged content (simulates a bad candidate index)

Faults are process-local and bounded by `remaining` so experiments always end.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from enum import Enum

KNOWN_TARGETS = ("vector_store", "model", "source_connector", "queue", "index")


class FaultMode(str, Enum):
    fail = "fail"
    latency = "latency"
    corrupt = "corrupt"


class FaultInjectionDisabled(RuntimeError):
    """Raised when a fault is requested while the dev-only flag is off."""


class InjectedFault(RuntimeError):
    """The error raised by a `fail` fault."""


@dataclass
class FaultSpec:
    dependency: str
    mode: FaultMode
    remaining: int | None = None  # None means active until cleared
    latency_ms: int = 0


class FaultInjector:
    def __init__(self, enabled: bool, sleep=time.sleep) -> None:
        self.enabled = enabled
        self._sleep = sleep
        self._specs: dict[str, FaultSpec] = {}
        self.applied: dict[str, int] = {}
        self._lock = threading.Lock()

    def _require_enabled(self) -> None:
        if not self.enabled:
            raise FaultInjectionDisabled("fault injection is disabled (set FAULT_INJECTION_ENABLED=true in dev)")

    def inject(self, spec: FaultSpec) -> FaultSpec:
        self._require_enabled()
        if spec.dependency not in KNOWN_TARGETS:
            raise ValueError(f"unknown dependency {spec.dependency!r}")
        if spec.mode is FaultMode.latency and spec.latency_ms <= 0:
            raise ValueError("latency faults need latency_ms > 0")
        with self._lock:
            self._specs[spec.dependency] = spec
        return spec

    def clear(self, dependency: str | None = None) -> None:
        self._require_enabled()
        with self._lock:
            if dependency is None:
                self._specs.clear()
            else:
                self._specs.pop(dependency, None)

    def active(self) -> list[FaultSpec]:
        with self._lock:
            return list(self._specs.values())

    def apply(self, dependency: str) -> str | None:
        """Called by dependency wrappers. Returns "corrupt" when the writer must damage its output."""
        if not self.enabled:
            return None
        with self._lock:
            spec = self._specs.get(dependency)
            if spec is None:
                return None
            if spec.remaining is not None:
                spec.remaining -= 1
                if spec.remaining <= 0:
                    self._specs.pop(dependency, None)
            self.applied[dependency] = self.applied.get(dependency, 0) + 1
        if spec.mode is FaultMode.fail:
            raise InjectedFault(f"injected {dependency} outage")
        if spec.mode is FaultMode.latency:
            self._sleep(spec.latency_ms / 1000)
            return None
        return "corrupt"
