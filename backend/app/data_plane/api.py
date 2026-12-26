"""Data plane API (port 8000 in the container, 8113 on the host).

Query answering, the ingestion queue, snapshot build/validate/promote/rollback, backup and restore,
dependency health, and the dev-only chaos endpoints. Swagger: /docs. OpenAPI: /openapi.json.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse

from app import bootstrap
from app.agents import ingestion_agent, recovery_agent
from app.agents.chaos_agent import EXPERIMENTS, catalogue, run_experiment
from app.agents.promotion_agent import evaluate
from app.api_models import (
    AliasOut, BackupOut, BuildOut, CitationOut, DependencyHealth, DrainOut, ErrorBody, ExperimentInfo,
    ExperimentReport, FaultIn, FaultOut, JobIn, JobOut, QueryIn, QueryOut, RestoreOut, SnapshotOut,
    StageOut, StatusOut, ValidationOut, VerificationOut,
)
from app.config import load_settings
from app.ingestion import pipeline
from app.resilience.faults import FaultInjectionDisabled, FaultSpec
from app.security.auth import make_principal_dependency, require_roles
from app.snapshots.backup import BackupIntegrityError, RestoreRejected
from app.snapshots.lifecycle import PromotionRejected, RollbackUnavailable, rollback
from app.resilience.executor import DependencyError
from app.workflows.runner import answer_question

SETTINGS = load_settings()
_RELOAD_SECONDS = 5.0
_state_lock = threading.Lock()


@asynccontextmanager
async def lifespan(app: FastAPI):
    pool = bootstrap.open_pool(SETTINGS.database_url)
    deps, objectives = bootstrap.build_deps(SETTINGS, pool)
    deps.store.reconcile_running_jobs()
    if SETTINGS.ingest_on_start and deps.store.get_alias().active is None:
        pipeline.build_and_promote(deps, idempotency_key="bootstrap-v1")
    app.state.pool = pool
    app.state.deps = deps
    app.state.objectives = objectives
    app.state.policy_loaded_at = time.monotonic()
    yield
    pool.close()


app = FastAPI(
    title="Airline Operations Resilient RAG: Data Plane",
    version="1.0.0",
    summary="Answers, ingestion queue, snapshots, backup and restore, dependency health and chaos hooks.",
    description=(
        "Serves grounded answers from the active snapshot through a LangGraph workflow. Every dependency "
        "call runs under a DependencyPolicy (deadline, bounded retries, circuit breaker, bulkhead). "
        "Degraded answers state their fallback reason and limitation. Chaos endpoints exist only when "
        "FAULT_INJECTION_ENABLED=true and return 404 otherwise. All data is synthetic."
    ),
    lifespan=lifespan,
    docs_url="/docs",
    openapi_url="/openapi.json",
)

ERR_401 = {401: {"model": ErrorBody, "description": "Missing or invalid bearer token."}}
ERR_403 = {403: {"model": ErrorBody, "description": "Authenticated, but the principal lacks a required role."}}
ERR_404_CHAOS = {404: {"model": ErrorBody, "description": "Not found, or fault injection is disabled (dev-only flag)."}}


def _deps(request: Request):
    return request.app.state.deps


def _principal_dep():
    return make_principal_dependency(lambda: SETTINGS.identity_secret)


current_principal = _principal_dep()
ANY_ROLE = Depends(current_principal)
OPS_ROLES = require_roles(current_principal, "knowledge_steward", "sre")
SRE_ROLES = require_roles(current_principal, "sre")
RECOVERY_ROLES = require_roles(current_principal, "sre", "incident_commander")
TRACE_ROLES = require_roles(current_principal, "sre", "incident_commander", "knowledge_steward")


def _maybe_reload_policies(request: Request) -> None:
    now = time.monotonic()
    if now - request.app.state.policy_loaded_at >= _RELOAD_SECONDS:
        request.app.state.policy_loaded_at = now
        bootstrap.refresh_policies(request.app.state.deps, request.app.state.pool)


def _health_rows(deps) -> list[DependencyHealth]:
    return [DependencyHealth(**row) for row in deps.registry.health()]


def _snapshot_out(row: dict) -> SnapshotOut:
    return SnapshotOut(**{k: row[k] for k in SnapshotOut.model_fields})


@app.get("/health", tags=["Operations"], summary="Liveness and database readiness", response_model=dict)
def health(request: Request) -> dict:
    """Returns ok when the process can read the alias row. Used by Compose health checks."""
    deps = _deps(request)
    deps.store.get_alias()
    return {"status": "ok", "service": "data-plane"}


@app.get(
    "/v1/status",
    tags=["Operations"],
    summary="Dependency health, breaker states, queue depth, active snapshot and fault-injection state",
    response_model=StatusOut,
    responses={**ERR_401},
)
def status_view(request: Request, principal: dict = ANY_ROLE) -> StatusOut:
    """What an operator looks at during an incident: which dependency is open, what is serving, and whether
    any fault is currently injected."""
    deps = _deps(request)
    _maybe_reload_policies(request)
    alias = deps.store.get_alias()
    backups = deps.store.backup_list()
    faults = [FaultOut(dependency=s.dependency, mode=s.mode.value, remaining=s.remaining, latency_ms=s.latency_ms) for s in deps.faults.active()]
    return StatusOut(
        service="data-plane",
        alias=AliasOut(**alias.to_dict()),
        dependencies=_health_rows(deps),
        queue=deps.store.queue_depth(),
        fault_injection_enabled=deps.faults.enabled,
        active_faults=faults,
        latest_backup=backups[0]["created_at"] if backups else None,
        objectives=request.app.state.objectives,
    )


@app.post(
    "/v1/query",
    tags=["Answers"],
    summary="Ask a question; returns a grounded answer or the degraded mode that applies",
    response_model=QueryOut,
    responses={**ERR_401, 422: {"model": ErrorBody, "description": "Question too short or too long."}},
)
def query(request: Request, body: QueryIn, principal: dict = ANY_ROLE) -> QueryOut:
    """Runs the LangGraph workflow: identity -> retrieval -> generation -> verification -> fallback -> audit.

    `mode` is generated on the normal path. When a dependency is down the answer is cached_procedure,
    retrieval_only or abstained, with `fallback_reason` set to the dependency reason code and
    `limitation` describing what the caller must not assume.
    """
    _maybe_reload_policies(request)
    deps = _deps(request)
    token = request.headers["authorization"].split(" ", 1)[1]
    state = answer_question(deps, token=token, question=body.question)
    if state.get("auth_error"):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid token")
    snapshot_id = state.get("snapshot_id")
    freshness = None
    if snapshot_id:
        manifest = deps.store.get_manifest(snapshot_id)
        if manifest is not None:
            freshness = round((datetime.now(timezone.utc) - manifest.created_at).total_seconds(), 1)
    evidence = {p["chunk_id"]: p for p in state.get("passages", []) + state.get("cited_evidence", [])}
    citations = []
    for cid in state.get("citations", []):
        p = evidence.get(cid)
        if p is None:
            continue
        citations.append(CitationOut(chunk_id=cid, doc_id=p["doc_id"], title=p["title"], source_system=p["source_system"], checksum=p["checksum"]))
    verification = state.get("verification")
    return QueryOut(
        request_id=state["request_id"],
        mode=state.get("mode", "abstained"),
        answer=state.get("answer_text", ""),
        degraded=state.get("mode") not in (None, "generated"),
        fallback_reason=state.get("fallback_reason"),
        limitation=state.get("limitation"),
        snapshot_id=snapshot_id,
        freshness_seconds=freshness,
        citations=citations,
        verification=VerificationOut(**verification) if verification else None,
        stages=[StageOut(**s) for s in state.get("stages", [])],
    )


@app.get("/v1/traces", tags=["Evidence"], summary="Recent AnswerTrace records (no question or evidence text)", response_model=list[dict], responses={**ERR_401, **ERR_403})
def list_traces(request: Request, limit: int = Query(default=50, ge=1, le=200), principal: dict = Depends(TRACE_ROLES)) -> list[dict]:
    return _deps(request).store.trace_list(limit)


@app.get("/v1/traces/{request_id}", tags=["Evidence"], summary="One AnswerTrace by request id", response_model=dict, responses={**ERR_401, **ERR_403, 404: {"model": ErrorBody, "description": "Unknown request id."}})
def get_trace(request: Request, request_id: str, principal: dict = Depends(TRACE_ROLES)) -> dict:
    trace = _deps(request).store.trace_get(request_id)
    if trace is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "trace not found")
    return trace


@app.get("/v1/snapshots", tags=["Snapshots"], summary="List immutable snapshots and their status", response_model=list[SnapshotOut], responses={**ERR_401})
def list_snapshots(request: Request, principal: dict = ANY_ROLE) -> list[SnapshotOut]:
    return [_snapshot_out(row) for row in _deps(request).store.list_snapshots()]


@app.post(
    "/v1/snapshots/build",
    tags=["Snapshots"],
    summary="Run the ingestion pipeline and promote the candidate if the gate passes",
    response_model=BuildOut,
    responses={
        **ERR_401, **ERR_403,
        201: {"model": BuildOut, "description": "Candidate passed the gate and is now active."},
        400: {"model": ErrorBody, "description": "Idempotency-Key header is missing."},
        409: {"model": ErrorBody, "description": "Idempotency-Key was used with a different request."},
        422: {"model": BuildOut, "description": "Candidate rejected by the promotion gate. Active snapshot unchanged."},
        503: {"model": BuildOut, "description": "Source connector unavailable within its policy. Active snapshot unchanged."},
    },
)
def build_snapshot(
    request: Request,
    idempotency_key: str = Header(..., alias="Idempotency-Key", min_length=8, max_length=80, description="Client-chosen key. Replays return the stored result."),
    principal: dict = Depends(OPS_ROLES),
):
    """Fetch, chunk, embed, write a candidate, validate and promote. Replaying the same Idempotency-Key returns
    the stored outcome instead of building again."""
    deps = _deps(request)
    request_hash = hashlib.sha256(b"snapshot.build").hexdigest()
    existing = deps.store.idempotency_get(idempotency_key)
    if existing:
        if existing["scope"] != "snapshot.build" or existing["request_hash"] != request_hash:
            return JSONResponse(status_code=409, content={"detail": "Idempotency-Key reused with a different request"})
        return JSONResponse(status_code=201 if existing["response"]["status"] == "promoted" else 422, content=existing["response"], headers={"Idempotent-Replayed": "true"})
    result = pipeline.build_and_promote(deps, idempotency_key=idempotency_key)
    if result["status"] == "failed":
        return JSONResponse(status_code=503, content=result)
    deps.store.idempotency_put(idempotency_key, "snapshot.build", request_hash, result)
    code = 201 if result["status"] == "promoted" else 422
    return JSONResponse(status_code=code, content=result)


@app.post(
    "/v1/snapshots/{snapshot_id}/validate",
    tags=["Snapshots"],
    summary="Run the promotion gate on a snapshot without promoting it",
    response_model=ValidationOut,
    responses={**ERR_401, **ERR_403, 404: {"model": ErrorBody, "description": "Unknown snapshot."}},
)
def validate_snapshot(request: Request, snapshot_id: str, principal: dict = Depends(OPS_ROLES)) -> ValidationOut:
    report = evaluate(_deps(request), snapshot_id)
    if report.failures == ["snapshot not found"]:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "snapshot not found")
    return ValidationOut(**report.to_dict())


@app.post(
    "/v1/snapshots/{snapshot_id}/promote",
    tags=["Snapshots"],
    summary="Validate and promote a candidate to active",
    response_model=BuildOut,
    responses={**ERR_401, **ERR_403, 404: {"model": ErrorBody, "description": "Unknown snapshot."}, 422: {"model": BuildOut, "description": "Gate rejected the candidate."}},
)
def promote_snapshot(request: Request, snapshot_id: str, principal: dict = Depends(OPS_ROLES)):
    deps = _deps(request)
    if deps.store.get_manifest(snapshot_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "snapshot not found")
    from app.agents.promotion_agent import evaluate_and_promote

    report, alias = evaluate_and_promote(deps, snapshot_id)
    if alias is None:
        return JSONResponse(status_code=422, content={"status": "rejected", "stage": "promotion", "reason": "; ".join(report.failures), "attempts": 1, "snapshot_id": snapshot_id, "promoted": False, "validation": report.to_dict(), "alias": None})
    return {"status": "promoted", "stage": "promotion", "reason": None, "attempts": 1, "snapshot_id": snapshot_id, "promoted": True, "validation": report.to_dict(), "alias": alias.to_dict()}


@app.post(
    "/v1/snapshots/rollback",
    tags=["Snapshots"],
    summary="Swap active back to the previous known-good snapshot",
    response_model=AliasOut,
    responses={**ERR_401, **ERR_403, 409: {"model": ErrorBody, "description": "No previous snapshot is recorded."}},
)
def rollback_snapshot(request: Request, principal: dict = Depends(SRE_ROLES)) -> AliasOut:
    try:
        state = rollback(_deps(request).store)
    except RollbackUnavailable as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return AliasOut(**state.to_dict())


@app.post(
    "/v1/backups",
    tags=["Disaster recovery"],
    summary="Back up the active and previous snapshots to a checksummed file",
    response_model=BackupOut,
    responses={**ERR_401, **ERR_403, 409: {"model": ErrorBody, "description": "No active snapshot to back up."}},
)
def create_backup(request: Request, principal: dict = Depends(SRE_ROLES)) -> BackupOut:
    try:
        record = recovery_agent.backup_active_and_previous(_deps(request))
    except ValueError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return BackupOut(**record.to_dict())


@app.get("/v1/backups", tags=["Disaster recovery"], summary="List backups (newest first)", response_model=list[BackupOut], responses={**ERR_401, **ERR_403})
def list_backups(request: Request, principal: dict = Depends(RECOVERY_ROLES)) -> list[BackupOut]:
    rows = _deps(request).store.backup_list()
    return [BackupOut(backup_id=r["backup_id"], path=r["path"], sha256=r["sha256"], snapshot_ids=list(r["snapshot_ids"]), chunk_count=r["chunk_count"], created_at=r["created_at"], alias=r["alias"]) for r in rows]


@app.post(
    "/v1/backups/{backup_id}/restore",
    tags=["Disaster recovery"],
    summary="Verify, validate and restore a backup, then reconcile counts and checksums",
    response_model=RestoreOut,
    responses={
        **ERR_401, **ERR_403,
        404: {"model": ErrorBody, "description": "Unknown backup id."},
        422: {"model": ErrorBody, "description": "Checksum mismatch, malformed backup, or validation failed. Nothing was written."},
    },
)
def restore_backup(request: Request, backup_id: str, principal: dict = Depends(RECOVERY_ROLES)) -> RestoreOut:
    deps = _deps(request)
    started = time.monotonic()
    try:
        result = recovery_agent.restore(deps, backup_id)
    except LookupError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "backup not found") from exc
    except (BackupIntegrityError, RestoreRejected) as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    result["elapsed_seconds"] = round(time.monotonic() - started, 3)
    return RestoreOut(**result)


@app.post(
    "/v1/ingest/jobs",
    tags=["Ingestion"],
    summary="Enqueue an ingestion job (202). Idempotency-Key makes replays return the same job.",
    response_model=JobOut,
    status_code=202,
    responses={**ERR_401, 400: {"model": ErrorBody, "description": "Idempotency-Key missing."}},
)
def enqueue_job(request: Request, body: JobIn, idempotency_key: str = Header(..., alias="Idempotency-Key", min_length=8, max_length=80), principal: dict = ANY_ROLE) -> JobOut:
    """Enqueueing never calls a dependency, so a slow connector or queue does not block producers."""
    row, created = _deps(request).store.enqueue(idempotency_key, body.job_type, {"requested_by": principal["subject"]})
    return _job_out(row, created)


@app.get("/v1/ingest/jobs", tags=["Ingestion"], summary="Recent queue jobs and their status", response_model=list[JobOut], responses={**ERR_401})
def list_jobs(request: Request, principal: dict = ANY_ROLE) -> list[JobOut]:
    return [_job_out(row, None) for row in _deps(request).store.list_jobs()]


@app.post(
    "/v1/ingest/drain",
    tags=["Ingestion"],
    summary="Process up to max_jobs queued jobs through the queue policy",
    response_model=DrainOut,
    responses={**ERR_401, **ERR_403},
)
def drain(request: Request, max_jobs: int = Query(default=50, ge=1, le=1000), principal: dict = Depends(OPS_ROLES)) -> DrainOut:
    return DrainOut(**ingestion_agent.drain_queue(_deps(request), max_jobs))


def _job_out(row: dict, created: bool | None) -> JobOut:
    return JobOut(
        job_id=row["job_id"], job_key=row["job_key"], job_type=row["job_type"], status=row["status"],
        attempts=row["attempts"], last_error=row["last_error"],
        created_at=row["created_at"].isoformat() if hasattr(row["created_at"], "isoformat") else str(row["created_at"]),
        updated_at=row["updated_at"].isoformat() if hasattr(row["updated_at"], "isoformat") else str(row["updated_at"]),
        created=created,
    )


# ---- chaos (dev only) -------------------------------------------------------

@app.get("/v1/chaos/experiments", tags=["Chaos (dev only)"], summary="Catalogue of the five chaos experiments", response_model=list[ExperimentInfo], responses={**ERR_401})
def list_experiments(principal: dict = ANY_ROLE) -> list[ExperimentInfo]:
    return [ExperimentInfo(**item) for item in catalogue()]


@app.post(
    "/v1/chaos/faults",
    tags=["Chaos (dev only)"],
    summary="Inject a fault into one dependency (dev only; needs FAULT_INJECTION_ENABLED=true)",
    response_model=FaultOut,
    responses={**ERR_401, **ERR_403, **ERR_404_CHAOS},
)
def inject_fault(request: Request, body: FaultIn, principal: dict = Depends(SRE_ROLES)) -> FaultOut:
    deps = _deps(request)
    try:
        spec = deps.faults.inject(FaultSpec(body.dependency, _mode(body.mode), body.remaining, body.latency_ms))
    except FaultInjectionDisabled as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    return FaultOut(dependency=spec.dependency, mode=spec.mode.value, remaining=spec.remaining, latency_ms=spec.latency_ms)


@app.get("/v1/chaos/faults", tags=["Chaos (dev only)"], summary="Faults currently injected", response_model=list[FaultOut], responses={**ERR_401, **ERR_404_CHAOS})
def list_faults(request: Request, principal: dict = ANY_ROLE) -> list[FaultOut]:
    deps = _deps(request)
    if not deps.faults.enabled:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "fault injection is disabled")
    return [FaultOut(dependency=s.dependency, mode=s.mode.value, remaining=s.remaining, latency_ms=s.latency_ms) for s in deps.faults.active()]


@app.delete("/v1/chaos/faults", tags=["Chaos (dev only)"], summary="Clear all injected faults", response_model=dict, responses={**ERR_401, **ERR_403, **ERR_404_CHAOS})
def clear_faults(request: Request, principal: dict = Depends(SRE_ROLES)) -> dict:
    deps = _deps(request)
    try:
        deps.faults.clear()
    except FaultInjectionDisabled as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    return {"cleared": True}


@app.post(
    "/v1/chaos/experiments/{name}/run",
    tags=["Chaos (dev only)"],
    summary="Run one chaos experiment and store its reproducible report",
    response_model=ExperimentReport,
    responses={**ERR_401, **ERR_403, **ERR_404_CHAOS, 422: {"model": ErrorBody, "description": "Unknown experiment name."}},
)
def run_chaos(request: Request, name: str, seed: int = Query(default=97, ge=0, le=10**6), release_id: str = Query(default="dev", min_length=1, max_length=40), principal: dict = Depends(RECOVERY_ROLES)) -> ExperimentReport:
    """Runs inject -> observe -> clear -> recover -> check. The same seed and release id give the same report_hash."""
    deps = _deps(request)
    if name not in EXPERIMENTS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"unknown experiment; choose one of {', '.join(EXPERIMENTS)}")
    if not deps.faults.enabled:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "fault injection is disabled (dev-only flag FAULT_INJECTION_ENABLED)")
    with _state_lock:
        report = run_experiment(deps, name, seed=seed, release_id=release_id)
    deps.store.chaos_put(report)
    return ExperimentReport(**report)


@app.get("/v1/chaos/runs", tags=["Chaos (dev only)"], summary="Stored chaos reports, optionally for one release", response_model=list[ExperimentReport], responses={**ERR_401})
def list_runs(request: Request, release_id: str | None = Query(default=None), principal: dict = ANY_ROLE) -> list[ExperimentReport]:
    return [ExperimentReport(**r) for r in _deps(request).store.chaos_list(release_id)]


def _mode(value: str):
    from app.resilience.faults import FaultMode

    return FaultMode(value)
