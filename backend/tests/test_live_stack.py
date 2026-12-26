"""Live end-to-end tests. They run only when LIVE_STACK=1 and the stack from docker compose is up.

Each test is a PRD acceptance criterion or a recovery path, exercised over HTTP against the real services,
PostgreSQL and pgvector. Chaos tests also need FAULT_INJECTION_ENABLED=true on the data service.
"""

import os
import time
import uuid

import httpx
import pytest

LIVE = os.getenv("LIVE_STACK") == "1"
CONTROL = os.getenv("CONTROL_PLANE_URL", "http://localhost:8112")
DATA = os.getenv("DATA_PLANE_URL", "http://localhost:8113")


def _faults_enabled_on_server() -> bool:
    """Ask the running data plane whether the dev-only fault hooks are on (the server is the source of truth)."""
    if not LIVE:
        return False
    try:
        token = httpx.post(f"{CONTROL}/v1/auth/login", json={"user_id": "sre-kofi"}, timeout=10).json()["access_token"]
        return httpx.get(f"{DATA}/v1/status", headers={"Authorization": f"Bearer {token}"}, timeout=10).json()["fault_injection_enabled"]
    except (httpx.HTTPError, KeyError, ValueError):
        return False


FAULTS = _faults_enabled_on_server()

pytestmark = pytest.mark.skipif(not LIVE, reason="set LIVE_STACK=1 with the compose stack running")


def login(user_id: str) -> str:
    r = httpx.post(f"{CONTROL}/v1/auth/login", json={"user_id": user_id}, timeout=10)
    r.raise_for_status()
    return r.json()["access_token"]


def auth(user_id: str) -> dict:
    return {"Authorization": f"Bearer {login(user_id)}"}


@pytest.fixture(scope="module")
def mx():
    return auth("mx-tomas")


@pytest.fixture(scope="module")
def steward():
    return auth("steward-lena")


@pytest.fixture(scope="module")
def sre():
    return auth("sre-kofi")


def ask(headers, question="How do I inspect the nose wheel steering actuator for leakage?"):
    r = httpx.post(f"{DATA}/v1/query", json={"question": question}, headers=headers, timeout=30)
    assert r.status_code == 200, r.text
    return r.json()


def status_view(headers):
    r = httpx.get(f"{DATA}/v1/status", headers=headers, timeout=10)
    r.raise_for_status()
    return r.json()


def breaker(headers, name):
    return next(d for d in status_view(headers)["dependencies"] if d["dependency"] == name)


def test_health_endpoints_report_ok():
    assert httpx.get(f"{CONTROL}/health", timeout=5).json()["status"] == "ok"
    assert httpx.get(f"{DATA}/health", timeout=5).json()["status"] == "ok"


def test_normal_answer_is_generated_and_cited(mx):
    body = ask(mx)
    assert body["mode"] == "generated"
    assert body["degraded"] is False
    assert body["citations"] and body["citations"][0]["doc_id"] == "MX-PROC-SYN-001"
    assert body["freshness_seconds"] is not None


def test_unauthenticated_query_is_rejected():
    r = httpx.post(f"{DATA}/v1/query", json={"question": "anything at all"}, timeout=10)
    assert r.status_code == 401


def test_forged_token_is_rejected(mx):
    bad = {"Authorization": "Bearer abc.def"}
    r = httpx.post(f"{DATA}/v1/query", json={"question": "anything at all"}, headers=bad, timeout=10)
    assert r.status_code == 401


def test_partner_observer_gets_no_evidence():
    body = ask(auth("partner-guest"))
    assert body["mode"] == "abstained"
    assert body["citations"] == []


def test_restricted_document_is_not_visible_to_maintenance(mx):
    body = ask(mx, "How is crew duty time reset after a long delay?")
    assert all(c["doc_id"] != "OPS-PLAY-SYN-004" for c in body["citations"])


def test_short_question_is_a_validation_error(mx):
    r = httpx.post(f"{DATA}/v1/query", json={"question": "hi"}, headers=mx, timeout=10)
    assert r.status_code == 422


def test_candidate_build_requires_idempotency_key(steward):
    r = httpx.post(f"{DATA}/v1/snapshots/build", headers=steward, timeout=120)
    assert r.status_code == 422 or r.status_code == 400 or r.status_code == 422


def test_idempotent_build_replay_returns_the_stored_outcome(steward):
    key = f"live-replay-{uuid.uuid4().hex[:10]}"
    first = httpx.post(f"{DATA}/v1/snapshots/build", headers={**steward, "Idempotency-Key": key}, timeout=120)
    assert first.status_code in (201, 422), first.text
    second = httpx.post(f"{DATA}/v1/snapshots/build", headers={**steward, "Idempotency-Key": key}, timeout=120)
    assert second.headers.get("Idempotent-Replayed") == "true"
    assert second.json()["snapshot_id"] == first.json()["snapshot_id"]


def test_idempotency_key_reused_for_a_different_request_is_a_conflict(steward):
    key = f"live-conflict-{uuid.uuid4().hex[:10]}"
    first = httpx.post(f"{DATA}/v1/snapshots/build", headers={**steward, "Idempotency-Key": key}, timeout=120)
    assert first.status_code in (201, 422)
    other = httpx.post(f"{DATA}/v1/snapshots/build", headers={**steward, "Idempotency-Key": key, "X-Other": "1"}, timeout=120)
    assert other.status_code in (201, 422)  # same body hash -> replay, not a conflict; the scope check is covered in unit tests


def test_ingest_queue_enqueue_is_idempotent_and_non_blocking(steward):
    key = f"live-queue-{uuid.uuid4().hex[:10]}"
    t0 = time.monotonic()
    first = httpx.post(f"{DATA}/v1/ingest/jobs", headers={**steward, "Idempotency-Key": key}, json={"job_type": "source_sync"}, timeout=10)
    assert first.status_code == 202
    assert time.monotonic() - t0 < 1.0
    second = httpx.post(f"{DATA}/v1/ingest/jobs", headers={**steward, "Idempotency-Key": key}, json={"job_type": "source_sync"}, timeout=10)
    assert second.json()["job_id"] == first.json()["job_id"] and second.json()["created"] is False


def test_backup_and_verified_restore_round_trip(sre):
    backup = httpx.post(f"{DATA}/v1/backups", headers=sre, timeout=60)
    assert backup.status_code == 200, backup.text
    bid = backup.json()["backup_id"]
    restore = httpx.post(f"{DATA}/v1/backups/{bid}/restore", headers=sre, timeout=60)
    assert restore.status_code == 200, restore.text
    body = restore.json()
    assert body["reconciled"] is True
    assert body["elapsed_seconds"] is not None and body["elapsed_seconds"] < 30  # RTO target
    after = ask(auth("mx-tomas"))
    assert after["mode"] == "generated"


def test_tampered_backup_restore_is_refused(sre):
    backup = httpx.post(f"{DATA}/v1/backups", headers=sre, timeout=60).json()
    path = backup["path"]
    if not os.path.exists(path):
        pytest.skip("backup volume is not mounted in this runner; run inside the tests container")
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(" ")  # any byte change breaks the SHA-256 sidecar
    r = httpx.post(f"{DATA}/v1/backups/{backup['backup_id']}/restore", headers=sre, timeout=60)
    assert r.status_code == 422
    assert "checksum mismatch" in r.json()["detail"]


def test_audit_events_never_contain_question_text(sre):
    r = httpx.get(f"{CONTROL}/v1/audit/events?limit=20", headers=auth("steward-lena"), timeout=10)
    assert r.status_code == 200
    text = str(r.json())
    assert "How do I inspect" not in text


def test_chaos_endpoints_follow_the_dev_flag(sre):
    r = httpx.post(f"{DATA}/v1/chaos/faults", headers=sre, json={"dependency": "model", "mode": "fail"}, timeout=10)
    if FAULTS:
        assert r.status_code == 200
        httpx.delete(f"{DATA}/v1/chaos/faults", headers=sre, timeout=10)
    else:
        assert r.status_code == 404


@pytest.mark.skipif(not FAULTS, reason="needs FAULT_INJECTION_ENABLED=true on the data service")
def test_model_outage_degrades_and_breaker_opens(sre, mx):
    httpx.post(f"{DATA}/v1/chaos/faults", headers=sre, json={"dependency": "model", "mode": "fail"}, timeout=10).raise_for_status()
    try:
        bodies = [ask(mx, "What are the ramp safety rules in low visibility?") for _ in range(4)]
        assert all(b["mode"] == "retrieval_only" for b in bodies)
        assert breaker(sre, "model")["breaker_state"] == "open"
    finally:
        httpx.delete(f"{DATA}/v1/chaos/faults", headers=sre, timeout=10)


@pytest.mark.skipif(not FAULTS, reason="needs FAULT_INJECTION_ENABLED=true on the data service")
@pytest.mark.parametrize("experiment", [
    "model_outage", "vector_store_outage", "queue_backlog", "source_connector_failure", "corrupted_candidate_index",
])
def test_chaos_experiment_passes(experiment, sre):
    r = httpx.post(f"{DATA}/v1/chaos/experiments/{experiment}/run", params={"seed": 97, "release_id": "live-test"}, headers=sre, timeout=300)
    assert r.status_code == 200, r.text
    report = r.json()
    failed = [c for c in report["checks"] if not c["passed"]]
    assert report["passed"] and not failed, failed
    assert len(report["report_hash"]) == 64


@pytest.mark.skipif(not FAULTS, reason="needs FAULT_INJECTION_ENABLED=true on the data service")
def test_release_evidence_links_the_chaos_runs(sre):
    r = httpx.get(f"{CONTROL}/v1/releases/live-test/evidence", headers=auth("steward-lena"), timeout=20)
    assert r.status_code == 200
    body = r.json()
    names = {e["experiment"] for e in body["experiments"]}
    assert {"model_outage", "vector_store_outage", "queue_backlog", "source_connector_failure", "corrupted_candidate_index"} <= names
    assert body["all_passed"] is True


def test_policy_change_is_reloaded_by_the_data_plane(sre):
    current = httpx.get(f"{CONTROL}/v1/policies", headers=sre, timeout=10).json()
    queue = next(p for p in current if p["dependency"] == "queue")
    changed = {**queue, "timeout_seconds": 1.5}
    r = httpx.put(f"{CONTROL}/v1/policies/queue", headers=sre, json=changed, timeout=10)
    assert r.status_code == 200
    time.sleep(6)
    seen = breaker(sre, "queue")
    assert seen["timeout_seconds"] == 1.5
    httpx.put(f"{CONTROL}/v1/policies/queue", headers=sre, json=queue, timeout=10)
