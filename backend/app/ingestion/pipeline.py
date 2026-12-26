"""Ingestion pipeline: fetch -> chunk -> embed -> write candidate -> validate -> promote.

Each stage is an agent. A failed stage leaves the active snapshot untouched; the candidate (if any)
is recorded as rejected, so operators can see what was attempted and why.
"""

from __future__ import annotations

from app.agents import index_agent, ingestion_agent, promotion_agent
from app.resilience.executor import DependencyError


def build_and_promote(deps, *, idempotency_key: str | None = None) -> dict:
    corpus_version = deps.source.corpus_version()
    try:
        documents = ingestion_agent.fetch_documents(deps)
    except DependencyError as exc:
        return {"status": "failed", "stage": "fetch", "reason": exc.reason, "attempts": exc.attempts, "snapshot_id": None, "promoted": False}
    manifest = index_agent.build_candidate(
        deps,
        documents,
        idempotency_key=idempotency_key,
        corpus_version=corpus_version,
        index_version=f"idx-{corpus_version}",
    )
    report, alias = promotion_agent.evaluate_and_promote(deps, manifest.snapshot_id)
    return {
        "status": "promoted" if alias else "rejected",
        "stage": "promotion",
        "reason": None if alias else "; ".join(report.failures),
        "attempts": 1,
        "snapshot_id": manifest.snapshot_id,
        "promoted": alias is not None,
        "validation": report.to_dict(),
        "alias": alias.to_dict() if alias else None,
    }
