"""Index agent: chunks, embeds and writes an immutable candidate snapshot.

Chunking uses LangChain's recursive splitter (ingestion/chunking.py). Embeddings use the configured
embedder (Azure text-embedding-3-large with dimensions=1536, or the offline hashing embedder).
Checksums are computed from the source chunks before writing, so a damaged write is detectable.
The index policy wraps the write; the `corrupt` fault makes the writer store damaged content.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from app.ingestion.chunking import chunk_text
from app.resilience.executor import DependencyError
from app.snapshots.manifest import ChunkRow, ManifestDraft, SnapshotManifest, sha256_text


def new_snapshot_id(prefix: str = "snap") -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    return f"{prefix}-{stamp}-{uuid.uuid4().hex[:6]}"


def build_rows(documents: list[dict], embedder, embedding_model: str) -> list[ChunkRow]:
    pieces: list[tuple[dict, str, str]] = []
    for doc in documents:
        for index, chunk in enumerate(chunk_text(doc["text"])):
            pieces.append((doc, f"{doc['doc_id']}#{index:03d}", chunk))
    vectors = embedder.embed_documents([piece[2] for piece in pieces])
    rows = []
    for (doc, chunk_id, content), vector in zip(pieces, vectors):
        rows.append(
            ChunkRow(
                chunk_id=chunk_id,
                doc_id=doc["doc_id"],
                source_system=doc["source_system"],
                title=doc["title"],
                content=content,
                acl=list(doc["acl"]),
                checksum=sha256_text(content),
                embedding=vector,
                embedding_model=embedding_model,
            )
        )
    return rows


def build_candidate(deps, documents: list[dict], *, idempotency_key: str | None, corpus_version: str, index_version: str) -> SnapshotManifest:
    model_id = deps.settings.embedding_model_id
    rows = build_rows(documents, deps.embedder, model_id)
    counts, doc_sums, index_sum = ManifestDraft(rows=rows).checksums()
    manifest = SnapshotManifest(
        snapshot_id=new_snapshot_id(),
        corpus_version=corpus_version,
        index_version=index_version,
        source_counts=counts,
        chunk_count=len(rows),
        document_checksums=doc_sums,
        index_checksum=index_sum,
        acl_version=deps.acl_version,
        embedding_model=model_id,
        build_parameters={"chunk_size": 500, "chunk_overlap": 60, "dimensions": deps.expected_dimensions, "splitter": "langchain-recursive"},
        idempotency_key=idempotency_key,
    )

    def write():
        if deps.faults.apply("index") == "corrupt" and rows:
            # Damage the first chunk after its checksum was recorded: the classic bad-index failure.
            rows[0].content = rows[0].content[: max(1, len(rows[0].content) // 2)]
        deps.store.create_candidate(manifest, rows)
        return manifest.snapshot_id

    try:
        deps.registry.caller("index").call(write)
    except DependencyError:
        raise
    return manifest
