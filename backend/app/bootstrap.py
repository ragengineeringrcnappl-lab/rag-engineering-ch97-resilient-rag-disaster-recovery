"""Builds the shared dependency container for a service process (connection pool, policies, adapters)."""

from __future__ import annotations

import json
from pathlib import Path

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from app.audit.store import AuditStore
from app.config import Settings
from app.control_plane.policy_store import list_policies, seed_policies
from app.data_plane.store import PgSnapshotStore
from app.feature_flags import load_flags
from app.ingestion.source_connector import FixtureSourceConnector
from app.llm.answerer import build_answerer
from app.llm.embeddings import build_embedder
from app.resilience.executor import DependencyRegistry
from app.resilience.faults import FaultInjector
from app.resilience.policy import load_objectives, load_policies
from app.runtime import Deps


def open_pool(database_url: str) -> ConnectionPool:
    pool = ConnectionPool(database_url, kwargs={"row_factory": dict_row}, min_size=1, max_size=12, open=False)
    pool.open(wait=True, timeout=60)
    return pool


def build_deps(settings: Settings, pool: ConnectionPool) -> tuple[Deps, dict]:
    flags = load_flags()
    file_policies = load_policies(settings.policy_bootstrap_path)
    seed_policies(pool, file_policies)
    policies = list_policies(pool) or file_policies
    objectives = load_objectives(settings.policy_bootstrap_path)
    source = FixtureSourceConnector(settings.corpus_path)
    eval_queries = json.loads(Path(settings.eval_queries_path).read_text(encoding="utf-8"))["queries"]
    rto = float(objectives.get("rto_seconds", {}).get("target", 30))
    rpo = float(objectives.get("rpo_seconds", {}).get("target", 900))
    deps = Deps(
        settings=settings,
        flags=flags,
        registry=DependencyRegistry(policies, settings.retry_budget_ratio),
        faults=FaultInjector(enabled=settings.fault_injection_enabled),
        store=PgSnapshotStore(pool),
        audit=AuditStore(pool),
        embedder=build_embedder(settings, flags),
        answerer=build_answerer(flags),
        source=source,
        eval_queries=eval_queries,
        acl_version=source.acl_version(),
        expected_dimensions=settings.embedding_dimensions,
        objectives_rto_seconds=rto,
        objectives_rpo_seconds=rpo,
    )
    return deps, objectives


def refresh_policies(deps: Deps, pool: ConnectionPool) -> None:
    """Reload dependency policies from the control schema (called on a short interval by the data plane)."""
    current = list_policies(pool)
    if current:
        deps.registry.apply_policies(current)
