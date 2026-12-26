"""Promotion gate: a candidate snapshot is promoted only if every check passes.

Checks (each failure is reported, not just the first):
1. source counts and total chunk count match the manifest,
2. each stored chunk's content still hashes to its recorded checksum,
3. document and index checksums match the manifest,
4. every chunk carries the expected ACL version and a non-empty ACL,
5. embedding model matches the manifest and the embedding dimension is as declared,
6. retrieval tests: the share of golden queries that retrieve the expected document meets the threshold.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.snapshots.manifest import ChunkRow, SnapshotManifest, compute_index_checksum, sha256_text

DEFAULT_RETRIEVAL_THRESHOLD = 0.9


@dataclass
class ValidationReport:
    snapshot_id: str
    passed: bool
    failures: list[str] = field(default_factory=list)
    checks: dict[str, bool] = field(default_factory=dict)
    retrieval_pass_rate: float | None = None

    def to_dict(self) -> dict:
        return {
            "snapshot_id": self.snapshot_id,
            "passed": self.passed,
            "failures": self.failures,
            "checks": self.checks,
            "retrieval_pass_rate": self.retrieval_pass_rate,
        }


def _recompute_document_checksums(rows: list[ChunkRow]) -> dict[str, str]:
    by_doc: dict[str, list[str]] = {}
    for row in rows:
        by_doc.setdefault(row.doc_id, []).append(row.checksum)
    return {doc: sha256_text("".join(sorted(sums))) for doc, sums in by_doc.items()}


def validate_candidate(
    manifest: SnapshotManifest,
    rows: list[ChunkRow],
    *,
    expected_acl_version: str,
    expected_dimensions: int,
    retrieval_pass_rate: float | None,
    retrieval_threshold: float = DEFAULT_RETRIEVAL_THRESHOLD,
) -> ValidationReport:
    report = ValidationReport(snapshot_id=manifest.snapshot_id, passed=False, retrieval_pass_rate=retrieval_pass_rate)
    failures = report.failures

    def check(name: str, ok: bool, message: str) -> None:
        report.checks[name] = ok
        if not ok:
            failures.append(message)

    if not rows:
        check("non_empty", False, "candidate has no chunks")

    counts: dict[str, int] = {}
    for row in rows:
        counts[row.source_system] = counts.get(row.source_system, 0) + 1
    check(
        "source_counts",
        counts == manifest.source_counts and len(rows) == manifest.chunk_count,
        f"source counts {counts} do not match manifest {manifest.source_counts} (total {len(rows)} vs {manifest.chunk_count})",
    )

    damaged = [row.chunk_id for row in rows if sha256_text(row.content) != row.checksum]
    check("chunk_checksums", not damaged, f"{len(damaged)} chunk(s) fail their checksum: {damaged[:5]}")

    doc_sums = _recompute_document_checksums(rows)
    check(
        "document_checksums",
        doc_sums == manifest.document_checksums,
        "document checksums do not match the manifest",
    )
    index_pairs = [(row.chunk_id, row.checksum) for row in rows]
    check(
        "index_checksum",
        compute_index_checksum(index_pairs) == manifest.index_checksum,
        "index checksum does not match the manifest",
    )

    bad_acl = [row.chunk_id for row in rows if not row.acl]
    check("acl_present", not bad_acl, f"{len(bad_acl)} chunk(s) have no ACL")
    check(
        "acl_version",
        manifest.acl_version == expected_acl_version,
        f"manifest ACL version {manifest.acl_version} != expected {expected_acl_version}",
    )

    wrong_model = [row.chunk_id for row in rows if row.embedding_model != manifest.embedding_model]
    bad_dims = [row.chunk_id for row in rows if row.embedding is None or len(row.embedding) != expected_dimensions]
    check(
        "embeddings",
        not wrong_model and not bad_dims and manifest.embedding_model != "",
        f"{len(wrong_model)} chunk(s) use another embedding model, {len(bad_dims)} have the wrong dimension",
    )

    if retrieval_pass_rate is None:
        check("retrieval_tests", False, "retrieval tests were not run")
    else:
        check(
            "retrieval_tests",
            retrieval_pass_rate >= retrieval_threshold,
            f"retrieval pass rate {retrieval_pass_rate:.2f} below threshold {retrieval_threshold:.2f}",
        )

    report.passed = not failures
    return report
