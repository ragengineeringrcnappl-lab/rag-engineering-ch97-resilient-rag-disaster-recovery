"""Alias promotion, rollback and restore over a snapshot store.

The store is any object with the methods used below (PgSnapshotStore in production,
an in-memory store in unit tests). The `active` alias points at the snapshot that serves
queries; `previous` keeps the last known-good snapshot for rollback.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from app.snapshots.manifest import ChunkRow, SnapshotManifest
from app.snapshots.validator import ValidationReport, validate_candidate


class PromotionRejected(RuntimeError):
    def __init__(self, report: ValidationReport) -> None:
        super().__init__("promotion rejected: " + "; ".join(report.failures))
        self.report = report


class RollbackUnavailable(RuntimeError):
    """No previous known-good snapshot is recorded."""


@dataclass
class AliasState:
    active: str | None
    previous: str | None

    def to_dict(self) -> dict:
        return {"active": self.active, "previous": self.previous}


def promote(store, candidate_id: str, report: ValidationReport) -> AliasState:
    """Move `active` to the candidate only when the validation report passed."""
    if not report.passed:
        store.set_status(candidate_id, "rejected")
        raise PromotionRejected(report)
    current = store.get_alias()
    if current.active == candidate_id:
        return current  # promoting the active snapshot again is a no-op (idempotent)
    if current.active is not None:
        store.set_status(current.active, "retired")
    store.set_status(candidate_id, "active")
    new_state = AliasState(active=candidate_id, previous=current.active)
    store.set_alias(new_state)
    return new_state


def rollback(store) -> AliasState:
    """Swap `active` and `previous`. The previous snapshot was already validated when it was promoted."""
    current = store.get_alias()
    if current.previous is None:
        raise RollbackUnavailable("no previous known-good snapshot is recorded")
    store.set_status(current.active, "retired") if current.active else None
    store.set_status(current.previous, "active")
    new_state = AliasState(active=current.previous, previous=current.active)
    store.set_alias(new_state)
    return new_state


def validate_snapshot(store, manifest: SnapshotManifest, *, expected_acl_version: str, expected_dimensions: int, retrieval_pass_rate: float | None) -> ValidationReport:
    rows: list[ChunkRow] = store.get_rows(manifest.snapshot_id)
    return validate_candidate(
        manifest,
        rows,
        expected_acl_version=expected_acl_version,
        expected_dimensions=expected_dimensions,
        retrieval_pass_rate=retrieval_pass_rate,
    )


def rpo_seconds(last_backup_at: datetime, failure_at: datetime | None = None) -> float:
    """Recovery point: the data-loss window is the age of the newest usable backup at failure time."""
    failure = failure_at or datetime.now(timezone.utc)
    return max(0.0, (failure - last_backup_at).total_seconds())
