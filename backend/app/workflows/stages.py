"""Helpers that record one entry per agent step, used by the AnswerTrace and the UI pipeline."""

from __future__ import annotations

import time


def begin() -> float:
    return time.monotonic()


def record(state: dict, name: str, status: str, started: float, **detail) -> list[dict]:
    """Return the state's stage list with one more entry (LangGraph state is replaced, not appended)."""
    entry = {
        "stage": name,
        "status": status,
        "latency_ms": round((time.monotonic() - started) * 1000, 2),
    }
    entry.update(detail)
    return list(state.get("stages", [])) + [entry]
