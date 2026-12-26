"""Promotion agent: the gate between a candidate snapshot and live traffic.

A candidate is validated (counts, checksums, ACLs, embeddings, retrieval tests) by reading it back
from the store, so damage done during the write is caught. Failure marks it rejected and leaves the
active alias unchanged. Rollback swaps the alias back to the recorded known-good snapshot.
"""

from __future__ import annotations

from app.snapshots.lifecycle import AliasState, promote, rollback
from app.snapshots.retrieval_tests import retrieval_pass_rate
from app.snapshots.validator import ValidationReport, validate_candidate


def evaluate(deps, snapshot_id: str) -> ValidationReport:
    manifest = deps.store.get_manifest(snapshot_id)
    if manifest is None:
        return ValidationReport(snapshot_id=snapshot_id, passed=False, failures=["snapshot not found"])
    rows = deps.store.get_rows(snapshot_id)
    rate = retrieval_pass_rate(rows, deps.eval_queries, deps.embedder) if rows else 0.0
    return validate_candidate(
        manifest,
        rows,
        expected_acl_version=deps.acl_version,
        expected_dimensions=deps.expected_dimensions,
        retrieval_pass_rate=rate,
        retrieval_threshold=deps.retrieval_threshold,
    )


def evaluate_and_promote(deps, snapshot_id: str) -> tuple[ValidationReport, AliasState | None]:
    """Returns (report, alias). Alias is None when the gate rejected the candidate (nothing changed)."""
    report = evaluate(deps, snapshot_id)
    if not report.passed:
        deps.store.set_status(snapshot_id, "rejected")
        return report, None
    alias = promote(deps.store, snapshot_id, report)
    return report, alias


def roll_back(deps) -> AliasState:
    return rollback(deps.store)
