"""Promotion gate: a candidate is promoted only when counts, checksums, ACLs and retrieval tests all match.
Promotion, rejection and rollback move the alias as the PRD requires."""

import pytest

from app.agents import index_agent, promotion_agent
from app.ingestion.source_connector import FixtureSourceConnector
from app.snapshots.lifecycle import PromotionRejected, RollbackUnavailable, promote, rollback
from app.snapshots.manifest import ChunkRow, ManifestDraft, SnapshotManifest, compute_index_checksum, sha256_text
from app.snapshots.validator import validate_candidate
from tests.helpers import FIXTURES, make_deps


@pytest.fixture()
def deps(tmp_path):
    return make_deps(str(tmp_path))


def build(deps, corrupt=False):
    docs = FixtureSourceConnector(deps.settings.corpus_path).fetch_documents()
    if corrupt:
        deps.faults.inject(__import__("app.resilience.faults", fromlist=["FaultSpec"]).FaultSpec("index", __import__("app.resilience.faults", fromlist=["FaultMode"]).FaultMode.corrupt, remaining=1))
    return index_agent.build_candidate(deps, docs, idempotency_key=None, corpus_version="corpus-test", index_version="idx-test")


def test_clean_candidate_passes_every_check(deps):
    manifest = build(deps)
    report, alias = promotion_agent.evaluate_and_promote(deps, manifest.snapshot_id)
    assert report.passed, report.failures
    assert alias.active == manifest.snapshot_id and alias.previous is None
    assert all(report.checks.values())
    assert report.retrieval_pass_rate >= 0.9


def test_damaged_candidate_fails_promotion_and_active_is_unchanged(deps):
    good = build(deps)
    promotion_agent.evaluate_and_promote(deps, good.snapshot_id)
    bad = build(deps, corrupt=True)
    report, alias = promotion_agent.evaluate_and_promote(deps, bad.snapshot_id)
    assert report.passed is False
    assert alias is None
    assert report.checks["chunk_checksums"] is False
    assert deps.store.get_alias().active == good.snapshot_id  # nothing moved
    assert deps.store.snapshots[bad.snapshot_id]["status"] == "rejected"


def test_count_mismatch_is_detected(deps):
    manifest = build(deps)
    rows = deps.store.get_rows(manifest.snapshot_id)
    report = validate_candidate(manifest, rows[:-1], expected_acl_version=deps.acl_version, expected_dimensions=1536, retrieval_pass_rate=1.0)
    assert report.passed is False and report.checks["source_counts"] is False


def test_acl_version_mismatch_is_detected(deps):
    manifest = build(deps)
    rows = deps.store.get_rows(manifest.snapshot_id)
    report = validate_candidate(manifest, rows, expected_acl_version="acl-other", expected_dimensions=1536, retrieval_pass_rate=1.0)
    assert report.checks["acl_version"] is False


def test_empty_acl_on_a_chunk_is_detected(deps):
    manifest = build(deps)
    rows = deps.store.get_rows(manifest.snapshot_id)
    rows[0].acl = []
    report = validate_candidate(manifest, rows, expected_acl_version=deps.acl_version, expected_dimensions=1536, retrieval_pass_rate=1.0)
    assert report.checks["acl_present"] is False


def test_wrong_embedding_dimension_is_detected(deps):
    manifest = build(deps)
    rows = deps.store.get_rows(manifest.snapshot_id)
    rows[0].embedding = rows[0].embedding[:10]
    report = validate_candidate(manifest, rows, expected_acl_version=deps.acl_version, expected_dimensions=1536, retrieval_pass_rate=1.0)
    assert report.checks["embeddings"] is False


@pytest.mark.parametrize("rate, expected", [(0.9, True), (0.89, False), (None, False)])
def test_retrieval_threshold_boundary(deps, rate, expected):
    manifest = build(deps)
    rows = deps.store.get_rows(manifest.snapshot_id)
    report = validate_candidate(manifest, rows, expected_acl_version=deps.acl_version, expected_dimensions=1536, retrieval_pass_rate=rate)
    assert report.passed is expected


def test_empty_candidate_is_rejected(deps):
    manifest = build(deps)
    report = validate_candidate(manifest, [], expected_acl_version=deps.acl_version, expected_dimensions=1536, retrieval_pass_rate=1.0)
    assert report.passed is False and report.checks["non_empty"] is False


def test_promote_to_same_snapshot_is_idempotent(deps):
    manifest = build(deps)
    report, _ = promotion_agent.evaluate_and_promote(deps, manifest.snapshot_id)
    first = promote(deps.store, manifest.snapshot_id, report)
    second = promote(deps.store, manifest.snapshot_id, report)
    assert first == second


def test_rollback_restores_previous_known_good(deps):
    a = build(deps)
    promotion_agent.evaluate_and_promote(deps, a.snapshot_id)
    b = build(deps)
    promotion_agent.evaluate_and_promote(deps, b.snapshot_id)
    state = rollback(deps.store)
    assert state.active == a.snapshot_id and state.previous == b.snapshot_id


def test_rollback_without_previous_is_refused(deps):
    a = build(deps)
    promotion_agent.evaluate_and_promote(deps, a.snapshot_id)
    with pytest.raises(RollbackUnavailable):
        rollback(deps.store)


def test_promotion_rejected_raises_with_failure_reasons(deps):
    manifest = build(deps)
    report = validate_candidate(manifest, [], expected_acl_version=deps.acl_version, expected_dimensions=1536, retrieval_pass_rate=0.0)
    with pytest.raises(PromotionRejected) as info:
        promote(deps.store, manifest.snapshot_id, report)
    assert info.value.report.failures


def test_checksums_are_order_independent():
    pairs = [("a#000", "x"), ("b#000", "y")]
    assert compute_index_checksum(pairs) == compute_index_checksum(list(reversed(pairs)))
    assert sha256_text("abc") != sha256_text("abd")
