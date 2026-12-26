"""Backup and restore of snapshots.

A backup is one JSON file holding the active and previous snapshots (manifest, chunks, embeddings,
alias state) plus a SHA-256 sidecar. Restore verifies the sidecar, re-runs the promotion validator
on the payload *before writing anything*, writes the snapshots, and reconciles counts and checksums
after the write. A corrupted or tampered backup is refused and the live index is untouched.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from app.snapshots.lifecycle import AliasState
from app.snapshots.manifest import ChunkRow, SnapshotManifest
from app.snapshots.validator import ValidationReport, validate_candidate

BACKUP_FORMAT = "airline-ops-backup-v1"


class BackupIntegrityError(ValueError):
    """The backup file does not match its recorded SHA-256, or its content is malformed."""


class RestoreRejected(RuntimeError):
    def __init__(self, reports: list[ValidationReport]) -> None:
        failures = [f"{r.snapshot_id}: {'; '.join(r.failures)}" for r in reports if not r.passed]
        super().__init__("restore rejected by validation: " + " | ".join(failures))
        self.reports = reports


@dataclass
class BackupRecord:
    backup_id: str
    path: str
    sha256: str
    snapshot_ids: list[str]
    chunk_count: int
    created_at: datetime
    alias: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "backup_id": self.backup_id,
            "path": self.path,
            "sha256": self.sha256,
            "snapshot_ids": self.snapshot_ids,
            "chunk_count": self.chunk_count,
            "created_at": self.created_at.isoformat(),
            "alias": self.alias,
        }


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_backup(
    directory: str | Path,
    backup_id: str,
    snapshots: list[tuple[SnapshotManifest, list[ChunkRow]]],
    alias: AliasState,
    created_at: datetime | None = None,
) -> BackupRecord:
    created = created_at or datetime.now(timezone.utc)
    payload = {
        "format": BACKUP_FORMAT,
        "backup_id": backup_id,
        "created_at": created.isoformat(),
        "alias": alias.to_dict(),
        "snapshots": [
            {"manifest": manifest.model_dump(mode="json"), "chunks": [row.to_dict() for row in rows]}
            for manifest, rows in snapshots
        ],
    }
    target_dir = Path(directory)
    target_dir.mkdir(parents=True, exist_ok=True)
    path = target_dir / f"{backup_id}.json"
    path.write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")
    digest = _sha256_file(path)
    (target_dir / f"{backup_id}.json.sha256").write_text(f"{digest}  {path.name}\n", encoding="utf-8")
    chunk_total = sum(len(rows) for _, rows in snapshots)
    return BackupRecord(
        backup_id=backup_id,
        path=str(path),
        sha256=digest,
        snapshot_ids=[m.snapshot_id for m, _ in snapshots],
        chunk_count=chunk_total,
        created_at=created,
        alias=alias.to_dict(),
    )


def read_verified_backup(path: str | Path) -> dict:
    """Load a backup only if its bytes match the recorded SHA-256."""
    backup_path = Path(path)
    sidecar = backup_path.with_name(backup_path.name + ".sha256")
    if not backup_path.exists() or not sidecar.exists():
        raise BackupIntegrityError("backup file or checksum sidecar is missing")
    expected = sidecar.read_text(encoding="utf-8").split()[0]
    actual = _sha256_file(backup_path)
    if actual != expected:
        raise BackupIntegrityError(f"checksum mismatch: recorded {expected[:12]}, found {actual[:12]}")
    try:
        payload = json.loads(backup_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise BackupIntegrityError("backup is not valid JSON") from exc
    if payload.get("format") != BACKUP_FORMAT:
        raise BackupIntegrityError(f"unsupported backup format {payload.get('format')!r}")
    return payload


def payload_snapshots(payload: dict) -> list[tuple[SnapshotManifest, list[ChunkRow]]]:
    out = []
    for item in payload["snapshots"]:
        manifest = SnapshotManifest(**item["manifest"])
        rows = [ChunkRow(**chunk) for chunk in item["chunks"]]
        out.append((manifest, rows))
    return out


def restore_from_payload(
    store,
    payload: dict,
    *,
    expected_acl_version: str,
    expected_dimensions: int,
    retrieval_rate_for,
) -> dict:
    """Validate every snapshot in memory first, then write them, then reconcile.

    `retrieval_rate_for(rows)` returns the retrieval pass rate for a candidate's rows.
    """
    snapshots = payload_snapshots(payload)
    reports = []
    for manifest, rows in snapshots:
        reports.append(
            validate_candidate(
                manifest,
                rows,
                expected_acl_version=expected_acl_version,
                expected_dimensions=expected_dimensions,
                retrieval_pass_rate=retrieval_rate_for(rows),
            )
        )
    if not all(report.passed for report in reports):
        raise RestoreRejected(reports)

    alias = AliasState(**payload["alias"])
    for manifest, rows in snapshots:
        store.replace_snapshot(manifest, rows)
        store.set_status(manifest.snapshot_id, "restored")
    store.set_alias(alias)
    if alias.active:
        store.set_status(alias.active, "active")
    if alias.previous:
        store.set_status(alias.previous, "retired")

    # Reconciliation: the rows read back must match the manifests and the backup's counts.
    mismatches = []
    restored_chunks = 0
    for manifest, _ in snapshots:
        stored = store.get_rows(manifest.snapshot_id)
        restored_chunks += len(stored)
        if len(stored) != manifest.chunk_count:
            mismatches.append(f"{manifest.snapshot_id}: {len(stored)} rows, manifest says {manifest.chunk_count}")
        stored_check = validate_candidate(
            manifest,
            stored,
            expected_acl_version=expected_acl_version,
            expected_dimensions=expected_dimensions,
            retrieval_pass_rate=1.0,
        )
        if not stored_check.checks.get("index_checksum", False):
            mismatches.append(f"{manifest.snapshot_id}: index checksum differs after restore")
    if mismatches:
        raise RestoreRejected([ValidationReport(snapshot_id="reconcile", passed=False, failures=mismatches)])
    return {
        "restored_snapshots": [m.snapshot_id for m, _ in snapshots],
        "restored_chunks": restored_chunks,
        "alias": alias.to_dict(),
        "reconciled": True,
    }
