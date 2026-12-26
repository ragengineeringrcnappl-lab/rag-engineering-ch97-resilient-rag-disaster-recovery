"""Retrieval agent: ACL-filtered vector search on the active snapshot, behind the vector_store policy."""

from __future__ import annotations

from app.resilience.executor import DependencyError
from app.workflows.stages import begin, record


def run(state: dict, deps) -> dict:
    started = begin()
    alias = deps.store.get_alias()
    if alias.active is None:
        return {
            "passages": [], "snapshot_id": None, "retrieval_error": "no_active_snapshot",
            "stages": record(state, "retrieval", "failed", started, reason="no_active_snapshot"),
        }
    roles = state.get("roles", [])
    vector = deps.embedder.embed_query(state["question"])

    def search():
        deps.faults.apply("vector_store")
        return deps.store.search(alias.active, roles, vector, deps.retrieval_top_k)

    try:
        passages = deps.registry.caller("vector_store").call(search)
    except DependencyError as exc:
        return {
            "passages": [], "snapshot_id": alias.active, "retrieval_error": exc.reason,
            "stages": record(state, "retrieval", "failed", started, reason=exc.reason, attempts=exc.attempts),
        }
    return {
        "passages": passages,
        "snapshot_id": alias.active,
        "retrieval_error": None,
        "stages": record(state, "retrieval", "ok", started, evidence=len(passages)),
    }
