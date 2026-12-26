"""Audit agent: last step of every query. Writes the AnswerTrace and the append-only audit event.

The trace holds identifiers, versions, reason codes, stage timings and a question hash. It holds no
question text and no evidence text, so an exported trace cannot leak restricted content.
A generated answer that passed verification is also stored in the approved-answer cache.
"""

from __future__ import annotations

import hashlib

from app.resilience import approved_cache
from app.workflows.stages import begin, record


def build_trace(state: dict, deps) -> dict:
    principal = state.get("principal") or {}
    draft = state.get("draft") or {}
    verification = state.get("verification") or {}
    return {
        "request_id": state["request_id"],
        "principal_scope": principal.get("scope", "unauthenticated"),
        "subject": principal.get("subject", "anonymous"),
        "question_sha256": hashlib.sha256(state.get("question", "").encode("utf-8")).hexdigest(),
        "source_versions": {
            "snapshot_id": state.get("snapshot_id"),
            "acl_version": deps.acl_version,
        },
        "retrieved_evidence_ids": [p["chunk_id"] for p in state.get("passages", [])],
        "cited_evidence_ids": state.get("citations", []),
        "model_revision": draft.get("model_revision"),
        "prompt_revision": draft.get("prompt_revision"),
        "verification_result": verification or None,
        "mode": state.get("mode"),
        "fallback_reason": state.get("fallback_reason"),
        "stages": state.get("stages", []),
        "freshness": "active snapshot built at " + str(state.get("snapshot_created_at", "unknown")),
    }


def run(state: dict, deps) -> dict:
    started = begin()
    if state.get("mode") == "generated" and state.get("passages"):
        approved_cache.put(
            deps.store,
            question=state["question"],
            acl_version=deps.acl_version,
            snapshot_id=state.get("snapshot_id") or "",
            answer={"text": state["answer_text"], "citations": state.get("citations", [])},
            passages=state.get("passages", []),
        )
    trace = build_trace(state, deps)
    deps.store.trace_put(state["request_id"], trace)
    outcome = "allowed" if state.get("mode") in ("generated", "retrieval_only", "cached_procedure") else "abstained"
    if state.get("auth_error"):
        outcome = "denied"
    deps.audit.record(
        request_id=state["request_id"],
        principal=(state.get("principal") or {}).get("subject", "anonymous"),
        action="query",
        outcome=outcome,
        snapshot_id=state.get("snapshot_id"),
        reason_code=state.get("fallback_reason") or state.get("auth_error"),
        question=state.get("question"),
        detail={"mode": state.get("mode"), "evidence": len(state.get("passages", []))},
    )
    return {"stages": record(state, "audit", "ok", started)}
