"""Retry budget: retries are paid for by first attempts, so a failing dependency cannot be
amplified into a retry storm.

Each logical request deposits `ratio` tokens; each retry withdraws one token. A small floor lets
a quiet service still retry. With ratio 0.2 and 100 failing requests, at most floor + 20 retries run.
"""

from __future__ import annotations

import threading


class RetryBudget:
    def __init__(self, ratio: float = 0.2, floor: float = 3.0, cap: float = 50.0) -> None:
        if not 0 <= ratio <= 1:
            raise ValueError("ratio must be between 0 and 1")
        self.ratio = ratio
        self.cap = cap
        self._tokens = min(floor, cap)
        self._lock = threading.Lock()

    @property
    def tokens(self) -> float:
        return self._tokens

    def deposit(self) -> None:
        with self._lock:
            self._tokens = min(self.cap, self._tokens + self.ratio)

    def try_withdraw(self) -> bool:
        with self._lock:
            if self._tokens >= 1:
                self._tokens -= 1
                return True
            return False
