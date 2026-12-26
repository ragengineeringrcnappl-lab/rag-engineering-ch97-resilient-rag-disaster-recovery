"""Recovery agent: backup of the active and previous snapshots, and verified restore.

Restore order: verify backup checksum -> validate every snapshot in memory -> write -> reconcile counts
and index checksums -> requeue ingestion jobs that were running when the failure happened.
RPO is the age of the newest backup at the moment of failure. RTO is measured by the caller
(time from restore request to the first successful answer).
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from pathlib import Path

from app.snapshots.backup import (
    BackupRecord,
    read_verified_backup,
    restore_from_payload,
    write_backup,
)
from app.snapshots.retrieval_tests import retrieval_pass_rate


def backup_active_and_previous(deps) -> BackupRecord:
    alias = deps.store.get_alias()
    if alias.active is None:
        raise ValueError("no active snapshot to back up")
    ids = [alias.active] + ([alias.previous] if alias.previous else [])
    snapshots = []
    for snapshot_id in ids:
        manifest = deps.store.get_manifest(snapshot_id)
        snapshots.append((manifest, deps.store.get_rows(snapshot_id)))
    backup_id = f"bk-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:6]}"
    record = write_backup(deps.settings.backup_dir, backup_id, snapshots, alias)
    deps.store.backup_put(record.to_dict())
    return record


def restore(deps, backup_id: str) -> dict:
    row = deps.store.backup_get(backup_id)
    if row is None:
        raise LookupError("backup not found")
    payload = read_verified_backup(Path(row["path"]))
    result = restore_from_payload(
        deps.store,
        payload,
        expected_acl_version=deps.acl_version,
        expected_dimensions=deps.expected_dimensions,
        retrieval_rate_for=lambda rows: retrieval_pass_rate(rows, deps.eval_queries, deps.embedder),
    )
    result["requeued_jobs"] = deps.store.reconcile_running_jobs()
    result["backup_id"] = backup_id
    return result
