"""Fallback agent: decides what the caller receives when the normal path cannot answer.

Order of preference: generated (normal) -> cached approved procedure -> retrieval-only -> abstain.
Every degraded answer states its reason, its freshness and its limitation. Unauthorised or stale
cached evidence is never returned (see resilience/approved_cache.py).
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.resilience import approved_cache
from app.workflows.stages import begin, record

LIMITATION = {
    "cached_procedure": "Served from an approved cached answer because live retrieval is unavailable. Evidence was re-checked against the active snapshot before serving.",
    "retrieval_only": "Generation is unavailable or the answer failed verification. The top approved passage is shown verbatim; read it rather than relying on a summary.",
    "abstain": "No answer can be given safely from approved sources right now. Escalate to the duty manager or consult the printed procedure set.",
}


def _freshness_seconds(manifest_created_at) -> float | None:
    if manifest_created_at is None:
        return None
    if isinstance(manifest_created_at, str):
        manifest_created_at = datetime.fromisoformat(manifest_created_at)
    return round((datetime.now(timezone.utc) - manifest_created_at).total_seconds(), 1)


def run(state: dict, deps) -> dict:
    started = begin()
    reason = state.get("retrieval_error") or state.get("generation_error")
    passages = state.get("passages", [])
    draft = state.get("draft")
    verification = state.get("verification") or {}

    if state.get("retrieval_error") or not passages:
        reason = state.get("retrieval_error") or "no_evidence"
        if deps.flags.get("cached_procedure_fallback_enabled"):
            alias = deps.store.get_alias()
            hit = approved_cache.lookup(
                deps.store,
                question=state["question"],
                roles=state.get("roles", []),
                acl_version=deps.acl_version,
                active_snapshot_id=alias.active,
                max_staleness_seconds=deps.settings.cache_max_staleness_seconds,
            )
            if hit:
                return {
                    "mode": "cached_procedure",
                    "answer_text": hit["answer"]["text"],
                    "citations": hit["answer"]["citations"],
                    "fallback_reason": reason,
                    "limitation": LIMITATION["cached_procedure"],
                    "cited_evidence": [
                        {"chunk_id": cid, **{k: meta[k] for k in ("doc_id", "title", "source_system", "checksum", "acl")}}
                        for cid, meta in sorted(hit["evidence"].items())
                    ],
                    "stages": record(state, "fallback", "degraded", started, mode="cached_procedure", reason=reason),
                }
        return _abstain(state, started, reason)

    if state.get("generation_error") or (draft and not verification.get("passed")):
        reason = state.get("generation_error") or verification.get("reason") or "verification_failed"
        if deps.flags.get("retrieval_only_fallback_enabled") and passages:
            top = passages[0]
            return {
                "mode": "retrieval_only",
                "answer_text": top["content"],
                "citations": [top["chunk_id"]],
                "fallback_reason": reason,
                "limitation": LIMITATION["retrieval_only"],
                "stages": record(state, "fallback", "degraded", started, mode="retrieval_only", reason=reason),
            }
        return _abstain(state, started, reason)

    return {
        "mode": "generated",
        "answer_text": draft["text"],
        "citations": draft["citations"],
        "fallback_reason": None,
        "limitation": None,
        "stages": record(state, "fallback", "not_needed", started),
    }


def _abstain(state: dict, started: float, reason: str) -> dict:
    return {
        "mode": "abstained",
        "answer_text": "I cannot answer this from approved sources right now.",
        "citations": [],
        "fallback_reason": reason,
        "limitation": LIMITATION["abstain"],
        "stages": record(state, "fallback", "degraded", started, mode="abstained", reason=reason),
    }
