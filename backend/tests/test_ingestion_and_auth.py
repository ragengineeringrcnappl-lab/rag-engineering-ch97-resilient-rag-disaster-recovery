"""Chunking, embeddings, durable queue idempotency, tokens and identity, and the ACL-safe search."""

import time

import pytest

from app.ingestion.chunking import CHUNK_SIZE, chunk_text
from app.llm.embeddings import HashingEmbeddings
from app.security.tokens import TokenError, issue_token, verify_token
from app.agents import ingestion_agent
from app.agents.identity_agent import authenticate
from tests.helpers import IDENTITY_SECRET, make_deps


def test_chunking_respects_the_size_limit():
    text = ("Inspect the actuator for leakage. " * 60).strip()
    chunks = chunk_text(text)
    assert len(chunks) > 1
    assert all(len(c) <= CHUNK_SIZE for c in chunks)


def test_short_text_is_one_chunk_and_empty_text_is_none():
    assert chunk_text("Short procedure.") == ["Short procedure."]
    assert chunk_text("   ") == []


def test_hashing_embeddings_are_deterministic_unit_length_and_right_size():
    emb = HashingEmbeddings(1536)
    v = emb.embed_query("nose wheel steering actuator")
    assert len(v) == 1536
    assert abs(sum(x * x for x in v) - 1.0) < 1e-6
    assert v == emb.embed_query("nose wheel steering actuator")


def test_token_round_trip_and_tamper_detection():
    token = issue_token(IDENTITY_SECRET, {"sub": "a", "roles": ["sre"]}, ttl_seconds=60)
    assert verify_token(IDENTITY_SECRET, token)["sub"] == "a"
    payload, sig = token.split(".", 1)
    with pytest.raises(TokenError):
        verify_token(IDENTITY_SECRET, payload + "." + sig[:-2] + "AA")


def test_token_signed_with_another_secret_is_refused():
    token = issue_token("other-secret-0123456789abcdef0123", {"sub": "a"})
    with pytest.raises(TokenError, match="bad signature"):
        verify_token(IDENTITY_SECRET, token)


def test_expired_token_is_refused_boundary():
    token = issue_token(IDENTITY_SECRET, {"sub": "a"}, ttl_seconds=10, now=1000)
    assert verify_token(IDENTITY_SECRET, token, now=1010)  # boundary: exp == now is still valid
    with pytest.raises(TokenError, match="expired"):
        verify_token(IDENTITY_SECRET, token, now=1011)


def test_malformed_token_is_refused():
    with pytest.raises(TokenError):
        verify_token(IDENTITY_SECRET, "not-a-token")


def test_identity_agent_returns_roles_and_scope():
    token = issue_token(IDENTITY_SECRET, {"sub": "mx", "name": "M", "roles": ["maintenance_engineer"], "scope": "base-A"})
    principal = authenticate(token, IDENTITY_SECRET)
    assert principal == {"subject": "mx", "display_name": "M", "roles": ["maintenance_engineer"], "scope": "base-A"}


def test_queue_enqueue_is_idempotent_by_key(tmp_path):
    deps = make_deps(str(tmp_path))
    first, created_first = deps.store.enqueue("key-00000001", "source_sync", {})
    second, created_second = deps.store.enqueue("key-00000001", "source_sync", {})
    assert created_first is True and created_second is False
    assert first["job_id"] == second["job_id"]


def test_drain_processes_jobs_and_marks_them_done(tmp_path):
    deps = make_deps(str(tmp_path))
    for i in range(3):
        deps.store.enqueue(f"drain-key-{i:08d}", "source_sync", {})
    result = ingestion_agent.drain_queue(deps, max_jobs=10)
    assert result["processed"] == 3 and result["done"] == 3 and result["failed"] == 0
    assert deps.store.queue_depth()["pending"] == 0


def test_failed_queue_job_is_requeued_until_attempt_budget_is_spent(tmp_path):
    from app.resilience.faults import FaultMode, FaultSpec

    deps = make_deps(str(tmp_path), sleep=lambda s: None)
    deps.store.enqueue("sync-key-00000001", "source_sync", {})
    deps.faults.inject(FaultSpec("source_connector", FaultMode.fail))
    for _ in range(ingestion_agent.MAX_JOB_ATTEMPTS + 1):
        ingestion_agent.drain_queue(deps, max_jobs=1)
    job = deps.store.jobs[0]
    assert job["status"] == "failed"
    assert job["attempts"] == ingestion_agent.MAX_JOB_ATTEMPTS
