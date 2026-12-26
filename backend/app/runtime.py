"""Shared dependency container. Built once per process and passed to every agent and graph node."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.resilience.executor import DependencyRegistry
from app.resilience.faults import FaultInjector


@dataclass
class Deps:
    settings: Any
    flags: dict[str, bool]
    registry: DependencyRegistry
    faults: FaultInjector
    store: Any  # PgSnapshotStore in production, an in-memory store in unit tests
    audit: Any  # AuditStore (or a stub in tests)
    embedder: Any
    answerer: Any
    source: Any  # FixtureSourceConnector
    eval_queries: list[dict] = field(default_factory=list)
    acl_version: str = "acl-2026-06-v1"
    expected_dimensions: int = 1536
    retrieval_top_k: int = 4
    retrieval_threshold: float = 0.9
    objectives_rto_seconds: float = 30.0
    objectives_rpo_seconds: float = 900.0
