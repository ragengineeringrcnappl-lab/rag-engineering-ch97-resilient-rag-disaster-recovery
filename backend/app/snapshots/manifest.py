"""SnapshotManifest and the chunk record used for checksums.

A snapshot is immutable once its status leaves `candidate`. The manifest carries counts and
checksums computed from the *source* chunks, so any damage done while writing the index is
detectable by the validator, which recomputes them from the stored rows.
"""

from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone

from pydantic import BaseModel, Field


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass
class ChunkRow:
    chunk_id: str
    doc_id: str
    source_system: str
    content: str
    acl: list[str]
    checksum: str
    embedding: list[float] | None = None
    embedding_model: str = ""
    title: str = ""

    def to_dict(self, include_embedding: bool = True) -> dict:
        data = asdict(self)
        if not include_embedding:
            data.pop("embedding")
        return data


def compute_index_checksum(pairs: list[tuple[str, str]]) -> str:
    """Checksum over (chunk_id, chunk checksum) pairs, sorted so the order of writes does not matter."""
    body = "\n".join(f"{chunk_id}:{checksum}" for chunk_id, checksum in sorted(pairs))
    return sha256_text(body)


class SnapshotManifest(BaseModel):
    """Contract for one snapshot. Matches the PRD's SnapshotManifest field list."""

    snapshot_id: str = Field(min_length=1, max_length=80)
    corpus_version: str
    index_version: str
    source_counts: dict[str, int] = Field(description="Chunk count per source system.")
    chunk_count: int = Field(ge=0)
    document_checksums: dict[str, str] = Field(description="doc_id -> sha256 over its chunk checksums.")
    index_checksum: str = Field(description="sha256 over sorted (chunk_id, checksum) pairs.")
    acl_version: str
    embedding_model: str
    build_parameters: dict[str, float | int | str]
    idempotency_key: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass
class ManifestDraft:
    """Mutable helper used by the builder before the manifest is frozen."""

    rows: list[ChunkRow] = field(default_factory=list)

    def checksums(self) -> tuple[dict[str, int], dict[str, str], str]:
        counts: dict[str, int] = {}
        by_doc: dict[str, list[str]] = {}
        pairs: list[tuple[str, str]] = []
        for row in self.rows:
            counts[row.source_system] = counts.get(row.source_system, 0) + 1
            by_doc.setdefault(row.doc_id, []).append(row.checksum)
            pairs.append((row.chunk_id, row.checksum))
        doc_sums = {doc: sha256_text("".join(sorted(sums))) for doc, sums in by_doc.items()}
        return counts, doc_sums, compute_index_checksum(pairs)
