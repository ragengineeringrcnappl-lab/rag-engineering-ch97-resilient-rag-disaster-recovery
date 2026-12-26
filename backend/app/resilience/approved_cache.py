"""Approved-procedure cache used as a degraded mode when retrieval is unavailable.

An entry is served only if ALL of these hold, otherwise the request falls through to abstention:
* same ACL version as the active snapshot (access rules have not changed since it was approved),
* younger than CACHE_MAX_STALENESS_SECONDS,
* every cited chunk still exists in the active snapshot with the same checksum (evidence not superseded),
* the calling principal is authorised for every cited chunk (no cross-scope evidence leaks).
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta, timezone

_SPACE = re.compile(r"\s+")


def question_key(question: str) -> str:
    normalized = _SPACE.sub(" ", question.strip().lower())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def put(store, *, question: str, acl_version: str, snapshot_id: str, answer: dict, passages: list[dict]) -> None:
    cited = set(answer.get("citations", []))
    evidence = {
        p["chunk_id"]: {
            "checksum": p["checksum"],
            "acl": list(p["acl"]),
            "doc_id": p["doc_id"],
            "title": p["title"],
            "source_system": p["source_system"],
        }
        for p in passages
        if p["chunk_id"] in cited
    }
    if not evidence:
        return
    store.cache_put(
        {
            "question_sha": question_key(question),
            "acl_version": acl_version,
            "snapshot_id": snapshot_id,
            "answer": answer,
            "evidence": evidence,
        }
    )


def lookup(
    store,
    *,
    question: str,
    roles: list[str],
    acl_version: str,
    active_snapshot_id: str | None,
    max_staleness_seconds: float,
    now: datetime | None = None,
) -> dict | None:
    if active_snapshot_id is None:
        return None
    current_time = now or datetime.now(timezone.utc)
    min_cached_at = current_time - timedelta(seconds=max_staleness_seconds)
    principal = set(roles)
    for entry in store.cache_candidates(question_key(question), acl_version, min_cached_at):
        evidence = entry["evidence"]
        current = store.current_checksums(active_snapshot_id, list(evidence))
        if any(current.get(chunk_id) != meta["checksum"] for chunk_id, meta in evidence.items()):
            continue  # evidence was superseded or removed
        if not all(principal.intersection(meta["acl"]) for meta in evidence.values()):
            continue  # principal is not authorised for every cited chunk
        return entry
    return None
