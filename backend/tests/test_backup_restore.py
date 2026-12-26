"""Backup, tamper detection, restore and reconciliation (RPO and RTO evidence comes from these paths)."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.agents import promotion_agent, recovery_agent
from app.ingestion import pipeline
from app.snapshots.backup import BackupIntegrityError, RestoreRejected, read_verified_backup
from app.snapshots.lifecycle import AliasState, rpo_seconds
from tests.helpers import make_deps


@pytest.fixture()
def deps(tmp_path):
    d = make_deps(str(tmp_path / "backups"))
    result = pipeline.build_and_promote(d, idempotency_key="unit-bootstrap")
    assert result["promoted"]
    return d


def test_backup_writes_a_checksum_sidecar_and_verifies(deps):
    record = recovery_agent.backup_active_and_previous(deps)
    assert Path(record.path).exists()
    assert len(record.sha256) == 64
    payload = read_verified_backup(record.path)
    assert payload["alias"]["active"] == deps.store.get_alias().active


def test_tampered_backup_is_refused(deps):
    record = recovery_agent.backup_active_and_previous(deps)
    path = Path(record.path)
    data = json.loads(path.read_text())
    data["snapshots"][0]["chunks"][0]["content"] = "changed by an attacker"
    path.write_text(json.dumps(data, sort_keys=True))
    with pytest.raises(BackupIntegrityError, match="checksum mismatch"):
        read_verified_backup(path)


def test_missing_sidecar_is_refused(deps):
    record = recovery_agent.backup_active_and_previous(deps)
    Path(record.path + ".sha256").unlink()
    with pytest.raises(BackupIntegrityError, match="missing"):
        read_verified_backup(record.path)


def test_restore_after_loss_recovers_the_same_index(deps):
    before = deps.store.get_alias().active
    before_checksum = deps.store.get_manifest(before).index_checksum
    record = recovery_agent.backup_active_and_previous(deps)
    # Simulate loss: the active snapshot's rows and manifest are gone.
    deps.store.snapshots.pop(before)
    deps.store.set_alias(AliasState(active=None, previous=None))
    result = recovery_agent.restore(deps, record.backup_id)
    assert result["reconciled"] is True
    assert deps.store.get_alias().active == before
    assert deps.store.get_manifest(before).index_checksum == before_checksum
    assert len(deps.store.get_rows(before)) == deps.store.get_manifest(before).chunk_count


def test_restore_of_a_damaged_backup_writes_nothing(deps):
    record = recovery_agent.backup_active_and_previous(deps)
    payload = json.loads(Path(record.path).read_text())
    # Damage the content and re-sign the file so the checksum passes: validation must still catch it.
    payload["snapshots"][0]["chunks"][0]["content"] = payload["snapshots"][0]["chunks"][0]["content"][:20]
    Path(record.path).write_text(json.dumps(payload, sort_keys=True))
    import hashlib

    digest = hashlib.sha256(Path(record.path).read_bytes()).hexdigest()
    Path(record.path + ".sha256").write_text(f"{digest}  {Path(record.path).name}\n")
    before_alias = deps.store.get_alias()
    with pytest.raises(RestoreRejected):
        recovery_agent.restore(deps, record.backup_id)
    assert deps.store.get_alias() == before_alias


def test_restore_unknown_backup_is_a_lookup_error(deps):
    with pytest.raises(LookupError):
        recovery_agent.restore(deps, "bk-does-not-exist")


def test_restore_requeues_jobs_left_running(deps):
    record = recovery_agent.backup_active_and_previous(deps)
    deps.store.enqueue("job-running-1", "source_sync", {})
    deps.store.claim_next()  # the job is now 'running', as if the process died mid-job
    result = recovery_agent.restore(deps, record.backup_id)
    assert result["requeued_jobs"] == 1
    assert deps.store.queue_depth()["pending"] == 1


def test_rpo_is_the_age_of_the_newest_backup():
    last = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
    assert rpo_seconds(last, last + timedelta(minutes=10)) == 600
    assert rpo_seconds(last, last - timedelta(minutes=1)) == 0  # clock skew never yields a negative RPO
