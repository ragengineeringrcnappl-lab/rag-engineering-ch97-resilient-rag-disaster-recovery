"""DependencyPolicy: the per-dependency contract (timeout, retries, breaker, bulkhead, fallback).

Every call to an external dependency (vector store, model, source connector, queue, index writer)
is governed by one of these records. Policies are stored in the control schema and can be
edited by an SRE; the data plane reloads them on a short interval.
"""

from __future__ import annotations

import json
from enum import Enum
from pathlib import Path

from pydantic import BaseModel, Field, model_validator

KNOWN_DEPENDENCIES = ("vector_store", "model", "source_connector", "queue", "index")


class FallbackMode(str, Enum):
    """What the orchestrator does when this dependency cannot serve a request."""

    cached_procedure = "cached_procedure"  # serve an approved cached answer if ACL and staleness allow
    retrieval_only = "retrieval_only"  # return the top evidence passage with a limitation notice
    abstain = "abstain"  # say that no approved answer is available
    reject_candidate = "reject_candidate"  # build-time: refuse to promote the candidate snapshot
    defer = "defer"  # ingestion: leave the job queued for a later drain
    none = "none"  # no safe fallback; the operation fails with a reason code


class DependencyPolicy(BaseModel):
    """Declared resilience contract for one dependency."""

    dependency: str = Field(min_length=1, max_length=64, description="Dependency name, e.g. vector_store.")
    timeout_seconds: float = Field(gt=0, le=60, description="Deadline for a single attempt.")
    retry_limit: int = Field(ge=0, le=5, description="Retries after the first attempt. Total attempts = 1 + retry_limit.")
    backoff_base_seconds: float = Field(default=0.05, ge=0, le=5, description="Base of the exponential backoff.")
    backoff_max_seconds: float = Field(default=0.5, ge=0, le=30, description="Cap for a single backoff delay.")
    circuit_threshold: int = Field(ge=1, le=100, description="Consecutive failures that open the breaker.")
    circuit_recovery_seconds: float = Field(default=5.0, gt=0, le=600, description="Time the breaker stays open before a probe.")
    concurrency_limit: int = Field(ge=1, le=256, description="Bulkhead: maximum in-flight calls to this dependency.")
    fallback_mode: FallbackMode = Field(description="Degraded behaviour when the dependency is unavailable.")

    @model_validator(mode="after")
    def _backoff_consistent(self) -> "DependencyPolicy":
        if self.backoff_max_seconds < self.backoff_base_seconds:
            raise ValueError("backoff_max_seconds must be >= backoff_base_seconds")
        return self


def load_policies(path: str | Path) -> dict[str, DependencyPolicy]:
    """Load the bootstrap policy file. Every known dependency must be present exactly once."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    policies = {item["dependency"]: DependencyPolicy(**item) for item in raw["policies"]}
    missing = set(KNOWN_DEPENDENCIES) - set(policies)
    if missing:
        raise ValueError(f"policy file is missing dependencies: {sorted(missing)}")
    return policies


def load_objectives(path: str | Path) -> dict:
    """Service objectives (SLO/SLI targets, RTO, RPO) declared alongside the dependency policies."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    return raw.get("objectives", {})
