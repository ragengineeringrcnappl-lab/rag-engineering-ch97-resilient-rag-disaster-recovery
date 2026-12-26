"""Retrieval tests run against a candidate before promotion.

The golden queries come from the evaluation set. For each query the principal's roles decide which
chunks are visible (the same ACL rule the runtime applies), and the expected document must appear in
the top-k by cosine similarity. The pass rate is what the promotion gate compares with its threshold.
"""

from __future__ import annotations

import math

from app.snapshots.manifest import ChunkRow


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a)) or 1.0
    nb = math.sqrt(sum(y * y for y in b)) or 1.0
    return dot / (na * nb)


def visible_rows(rows: list[ChunkRow], roles: list[str]) -> list[ChunkRow]:
    allowed = set(roles)
    return [row for row in rows if allowed.intersection(row.acl)]


def search_rows(rows: list[ChunkRow], query_vector: list[float], roles: list[str], top_k: int) -> list[ChunkRow]:
    candidates = [row for row in visible_rows(rows, roles) if row.embedding]
    ranked = sorted(candidates, key=lambda row: _cosine(row.embedding, query_vector), reverse=True)
    return ranked[:top_k]


def retrieval_pass_rate(rows: list[ChunkRow], queries: list[dict], embedder, top_k: int = 3) -> float:
    """Share of golden queries whose expected document is in the top-k visible chunks."""
    scored = [q for q in queries if q.get("expected_doc_id")]
    if not scored:
        return 0.0
    hits = 0
    for item in scored:
        vector = embedder.embed_query(item["question"])
        top = search_rows(rows, vector, item["roles"], top_k)
        if any(row.doc_id == item["expected_doc_id"] for row in top):
            hits += 1
    return hits / len(scored)
