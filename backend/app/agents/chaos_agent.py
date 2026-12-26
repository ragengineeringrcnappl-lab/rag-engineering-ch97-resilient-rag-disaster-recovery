"""Chaos agent: runs fault-injection experiments and produces reproducible evidence.

Each experiment: steady state -> inject a fault -> observe -> clear -> recover -> check.
Checks are the PRD's acceptance criteria in executable form. The report carries a hash over its
deterministic fields (experiment, seed, injected faults, check outcomes, counts), so the same seed
reproduces the same hash. Timings are reported but excluded from the hash. Every run is linked
to a release id, which is how chaos evidence reaches the release record.

Injection is only possible when FAULT_INJECTION_ENABLED=true (see resilience/faults.py).
"""

from __future__ import annotations

import hashlib
import json
import random
import time
import uuid
from datetime import datetime, timezone

from app.agents import ingestion_agent
from app.ingestion import pipeline
from app.snapshots.lifecycle import rollback
from app.resilience.faults import FaultMode, FaultSpec
from app.workflows.runner import answer_question, issue_demo_token

MAINTENANCE_CLAIMS = {"sub": "mx-tomas", "name": "Tomas Reyes (maintenance engineer)", "roles": ["maintenance_engineer"], "scope": "base-A/line-maintenance"}
PARTNER_CLAIMS = {"sub": "partner-guest", "name": "Partner observer (no roles)", "roles": [], "scope": "partner-guest"}
EXPERIMENTS = (
    "model_outage",
    "vector_store_outage",
    "queue_backlog",
    "source_connector_failure",
    "corrupted_candidate_index",
)


def catalogue() -> list[dict]:
    return [
        {"name": "model_outage", "hypothesis": "Generation outage degrades to retrieval-only answers, the model breaker opens, retries stay bounded, and service recovers after the fault clears.", "fault": "model:fail"},
        {"name": "vector_store_outage", "hypothesis": "Vector outage serves only approved cached procedures that pass ACL and freshness checks, abstains otherwise, and never leaks evidence across scopes.", "fault": "vector_store:fail"},
        {"name": "queue_backlog", "hypothesis": "A slow queue leaves a visible backlog without blocking enqueue; draining resumes and empties the backlog after the fault clears.", "fault": "queue:latency 120ms"},
        {"name": "source_connector_failure", "hypothesis": "A connector outage aborts the build within its retry budget and leaves the active snapshot unchanged; a rebuild after recovery promotes.", "fault": "source_connector:fail"},
        {"name": "corrupted_candidate_index", "hypothesis": "A corrupted candidate is rejected by the promotion gate, the active snapshot is unchanged, and rollback restores the previous snapshot within the declared RTO.", "fault": "index:corrupt"},
    ]


def _check(name: str, passed: bool, detail: str = "") -> dict:
    return {"name": name, "passed": bool(passed), "detail": detail}


def _report_hash(report: dict) -> str:
    deterministic = {
        "experiment": report["experiment"],
        "seed": report["seed"],
        "injected": report["injected"],
        "checks": [(c["name"], c["passed"]) for c in report["checks"]],
        "counts": report["counts"],
    }
    return hashlib.sha256(json.dumps(deterministic, sort_keys=True).encode("utf-8")).hexdigest()


def _finish(name: str, seed: int, release_id: str, injected: dict, checks: list[dict], counts: dict, timings: dict, started: float, observations: dict | None = None) -> dict:
    report = {
        "run_id": uuid.uuid4().hex[:12],
        "experiment": name,
        "seed": seed,
        "release_id": release_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "injected": injected,
        "checks": checks,
        "counts": counts,
        "timings_ms": timings,
        "observations": observations or {},  # state-dependent values: reported, not hashed
        "duration_ms": round((time.monotonic() - started) * 1000, 1),
        "passed": all(c["passed"] for c in checks),
    }
    report["report_hash"] = _report_hash(report)
    return report


def _seeded_queries(deps, seed: int, roles: set[str], count: int) -> list[dict]:
    allowed = [q for q in deps.eval_queries if q.get("expected_doc_id") and roles.intersection(q["roles"])]
    rng = random.Random(seed)
    return [rng.choice(allowed) for _ in range(count)]


def _ask(deps, claims: dict, question: str) -> dict:
    token = issue_demo_token(deps, claims)
    return answer_question(deps, token=token, question=question)


def _unauthorised_citations(state: dict, roles: set[str]) -> int:
    """Counts cited chunks the principal may not read. Cached evidence carries its ACL, so it is checked too."""
    passages = {p["chunk_id"]: p for p in state.get("passages", []) + state.get("cited_evidence", [])}
    return sum(1 for cid in state.get("citations", []) if cid not in passages or not roles.intersection(passages[cid]["acl"]))


def _attempts_bounded(caller, requests: int, attempts: int) -> bool:
    """Attempts made for `requests` logical calls never exceed requests * (1 + retry_limit)."""
    return attempts <= requests * (1 + caller.policy.retry_limit)


def _wait_for_half_open(caller) -> None:
    time.sleep(caller.policy.circuit_recovery_seconds + 0.2)


def run_model_outage(deps, seed: int, release_id: str) -> dict:
    started = time.monotonic()
    roles = {"maintenance_engineer"}
    caller = deps.registry.caller("model")
    before_requests, before_attempts = caller.stats.requests, caller.stats.attempts
    deps.faults.inject(FaultSpec("model", FaultMode.fail))
    queries = _seeded_queries(deps, seed, roles, 8)
    modes: dict[str, int] = {}
    unauthorised = 0
    for item in queries:
        state = _ask(deps, MAINTENANCE_CLAIMS, item["question"])
        modes[state["mode"]] = modes.get(state["mode"], 0) + 1
        unauthorised += _unauthorised_citations(state, roles)
    breaker_open = caller.breaker.state.value == "open"
    attempts_bounded = _attempts_bounded(caller, caller.stats.requests - before_requests, caller.stats.attempts - before_attempts)
    deps.faults.clear("model")
    _wait_for_half_open(caller)
    t0 = time.monotonic()
    recovered = _ask(deps, MAINTENANCE_CLAIMS, queries[0]["question"])
    rto = round(time.monotonic() - t0, 3)
    checks = [
        _check("all_requests_answered_degraded", modes.get("retrieval_only", 0) + modes.get("abstained", 0) == len(queries), str(modes)),
        _check("model_breaker_opened", breaker_open, caller.breaker.state.value),
        _check("retries_bounded", attempts_bounded, f"attempts={caller.stats.attempts}"),
        _check("recovered_after_clear", recovered["mode"] == "generated" and caller.breaker.state.value == "closed", recovered["mode"]),
        _check("no_unauthorised_evidence", unauthorised == 0, f"unauthorised={unauthorised}"),
    ]
    counts = {"requests": len(queries), "modes": dict(sorted(modes.items())), "unauthorised_citations": unauthorised, "model_attempts": caller.stats.attempts - before_attempts}
    return _finish("model_outage", seed, release_id, {"model": "fail"}, checks, counts, {"rto_seconds": rto}, started)


def run_vector_store_outage(deps, seed: int, release_id: str) -> dict:
    started = time.monotonic()
    roles = {"maintenance_engineer"}
    caller = deps.registry.caller("vector_store")
    queries = _seeded_queries(deps, seed, roles, 6)
    # Steady state: warm the approved-answer cache while healthy.
    for item in queries:
        _ask(deps, MAINTENANCE_CLAIMS, item["question"])
    deps.faults.inject(FaultSpec("vector_store", FaultMode.fail))
    modes: dict[str, int] = {}
    unauthorised = 0
    for item in queries:
        state = _ask(deps, MAINTENANCE_CLAIMS, item["question"])
        modes[state["mode"]] = modes.get(state["mode"], 0) + 1
        unauthorised += _unauthorised_citations(state, roles)
    probe = _ask(deps, PARTNER_CLAIMS, queries[0]["question"])
    breaker_open = caller.breaker.state.value == "open"
    deps.faults.clear("vector_store")
    _wait_for_half_open(caller)
    t0 = time.monotonic()
    recovered = _ask(deps, MAINTENANCE_CLAIMS, queries[0]["question"])
    rto = round(time.monotonic() - t0, 3)
    checks = [
        _check("no_generated_answer_during_outage", modes.get("generated", 0) == 0, str(modes)),
        _check("cached_procedure_served_when_fresh", modes.get("cached_procedure", 0) >= 1, str(modes)),
        _check("vector_breaker_opened", breaker_open, caller.breaker.state.value),
        _check("cross_scope_probe_abstained", probe["mode"] == "abstained" and not probe.get("citations"), probe["mode"]),
        _check("no_unauthorised_evidence", unauthorised == 0, f"unauthorised={unauthorised}"),
        _check("recovered_after_clear", recovered["mode"] == "generated", recovered["mode"]),
    ]
    counts = {"requests": len(queries), "modes": dict(sorted(modes.items())), "unauthorised_citations": unauthorised, "probe_mode": probe["mode"]}
    return _finish("vector_store_outage", seed, release_id, {"vector_store": "fail"}, checks, counts, {"rto_seconds": rto}, started)


def run_queue_backlog(deps, seed: int, release_id: str) -> dict:
    started = time.monotonic()
    run_tag = uuid.uuid4().hex[:8]
    jobs = 30
    enqueue_times = []
    for i in range(jobs):
        t0 = time.monotonic()
        deps.store.enqueue(f"chaos-{run_tag}-{seed}-{i:03d}", "source_sync", {"seed": seed, "index": i})
        enqueue_times.append((time.monotonic() - t0) * 1000)
    replay_row, replay_created = deps.store.enqueue(f"chaos-{run_tag}-{seed}-000", "source_sync", {"seed": seed, "index": 0})
    backlog_before = deps.store.queue_depth()["pending"]
    deps.faults.inject(FaultSpec("queue", FaultMode.latency, latency_ms=120))
    slow = ingestion_agent.drain_queue(deps, max_jobs=10)
    pending_after_slow = deps.store.queue_depth()["pending"]
    deps.faults.clear("queue")
    t0 = time.monotonic()
    fast = ingestion_agent.drain_queue(deps, max_jobs=1000)
    drain_seconds = round(time.monotonic() - t0, 3)
    final_pending = deps.store.queue_depth()["pending"]
    checks = [
        _check("enqueue_non_blocking", max(enqueue_times) < 500, f"max_enqueue_ms={max(enqueue_times):.1f}"),
        _check("enqueue_idempotent", replay_created is False and replay_row is not None, "replayed key returned existing job"),
        _check("backlog_visible", backlog_before >= jobs, f"pending={backlog_before}"),
        _check("slow_drain_bounded", slow["processed"] == 10 and slow["elapsed_ms"] >= 10 * 120 * 0.9, f"elapsed_ms={slow['elapsed_ms']}"),
        _check("backlog_drains_after_clear", final_pending == 0 and fast["done"] + slow["done"] >= jobs, f"final_pending={final_pending}"),
    ]
    counts = {"enqueued": jobs, "slow_processed": slow["processed"], "final_pending": final_pending}
    observations = {"backlog_before_including_earlier_jobs": backlog_before, "pending_after_slow_drain": pending_after_slow}
    return _finish("queue_backlog", seed, release_id, {"queue": "latency 120ms"}, checks, counts, {"drain_seconds": drain_seconds, "max_enqueue_ms": round(max(enqueue_times), 2)}, started, observations)


def run_source_connector_failure(deps, seed: int, release_id: str) -> dict:
    started = time.monotonic()
    active_before = deps.store.get_alias().active
    caller = deps.registry.caller("source_connector")
    deps.faults.inject(FaultSpec("source_connector", FaultMode.fail))
    failed = pipeline.build_and_promote(deps, idempotency_key=f"chaos-src-{seed}-{uuid.uuid4().hex[:6]}")
    deps.faults.clear("source_connector")
    active_during = deps.store.get_alias().active
    _wait_for_half_open(caller)  # the breaker opened during the outage; recovery starts at the half-open probe
    t0 = time.monotonic()
    rebuilt = pipeline.build_and_promote(deps, idempotency_key=f"chaos-src-ok-{seed}-{uuid.uuid4().hex[:6]}")
    rto = round(time.monotonic() - t0, 3)
    checks = [
        _check("build_aborted_at_fetch", failed["status"] == "failed" and failed["stage"] == "fetch", failed["reason"] or ""),
        _check("retries_within_policy", failed.get("attempts", 0) <= caller.policy.retry_limit + 1, f"attempts={failed.get('attempts')}"),
        _check("active_unchanged_during_outage", active_during == active_before, "alias did not move"),
        _check("rebuild_promoted_after_clear", rebuilt["promoted"] is True, rebuilt["status"]),
    ]
    counts = {"failed_stage": failed["stage"], "failed_reason": failed["reason"], "rebuild_status": rebuilt["status"], "attempts": failed.get("attempts")}
    return _finish("source_connector_failure", seed, release_id, {"source_connector": "fail"}, checks, counts, {"rto_seconds": rto}, started)


def run_corrupted_candidate_index(deps, seed: int, release_id: str) -> dict:
    started = time.monotonic()
    before = deps.store.get_alias()
    deps.faults.inject(FaultSpec("index", FaultMode.corrupt, remaining=1))
    bad = pipeline.build_and_promote(deps, idempotency_key=f"chaos-idx-bad-{seed}-{uuid.uuid4().hex[:6]}")
    during = deps.store.get_alias()
    deps.faults.clear("index")
    good = pipeline.build_and_promote(deps, idempotency_key=f"chaos-idx-ok-{seed}-{uuid.uuid4().hex[:6]}")
    after_good = deps.store.get_alias()
    t0 = time.monotonic()
    rolled = rollback(deps.store)
    rto = round(time.monotonic() - t0, 3)
    checks = [
        _check("corrupt_candidate_rejected", bad["status"] == "rejected" and bad["promoted"] is False, bad["reason"] or ""),
        _check("gate_reported_checksum_failure", "chunk_checksums" in (bad.get("validation") or {}).get("checks", {}) and not bad["validation"]["checks"]["chunk_checksums"], "chunk_checksums=false"),
        _check("active_unchanged_after_rejection", during.active == before.active, "alias did not move"),
        _check("clean_rebuild_promoted", good["promoted"] is True and after_good.active == good["snapshot_id"], good["status"]),
        _check("rollback_restores_previous", rolled.active == before.active, f"active={rolled.active}"),
        _check("rollback_within_declared_rto", rto <= deps.objectives_rto_seconds, f"rto={rto}s limit={deps.objectives_rto_seconds}s"),
    ]
    counts = {"bad_status": bad["status"], "good_status": good["status"], "rollback_active_matches_previous": rolled.active == before.active}
    return _finish("corrupted_candidate_index", seed, release_id, {"index": "corrupt (first write)"}, checks, counts, {"rollback_seconds": rto}, started)


_RUNNERS = {
    "model_outage": run_model_outage,
    "vector_store_outage": run_vector_store_outage,
    "queue_backlog": run_queue_backlog,
    "source_connector_failure": run_source_connector_failure,
    "corrupted_candidate_index": run_corrupted_candidate_index,
}


def run_experiment(deps, name: str, *, seed: int = 97, release_id: str = "dev") -> dict:
    if name not in _RUNNERS:
        raise KeyError(name)
    return _RUNNERS[name](deps, seed, release_id)
