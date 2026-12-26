"""Pydantic models shared by both services. They are the response schemas shown in Swagger and in the UI."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class ErrorBody(BaseModel):
    detail: str = Field(description="Human-readable reason. Never contains evidence text.")


class LoginIn(BaseModel):
    user_id: str = Field(min_length=1, max_length=64, description="Demo identity subject, e.g. mx-tomas.", examples=["mx-tomas"])


class Principal(BaseModel):
    subject: str
    display_name: str
    roles: list[str]
    scope: str


class TokenOut(BaseModel):
    access_token: str = Field(description="HMAC-signed bearer token. Send as Authorization: Bearer <token>.")
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    principal: Principal


class DependencyHealth(BaseModel):
    dependency: str
    breaker_state: Literal["closed", "open", "half_open"]
    consecutive_failures: int
    fallback_mode: str
    timeout_seconds: float
    retry_limit: int
    concurrency_limit: int
    requests: int
    attempts: int
    retries: int
    failures: int
    rejected_open: int
    last_reason: str | None
    last_latency_ms: float
    retry_budget_tokens: float


class StageOut(BaseModel):
    stage: str
    status: str
    latency_ms: float
    reason: str | None = None
    attempts: int | None = None
    model_config = {"extra": "allow"}


class QueryIn(BaseModel):
    question: str = Field(min_length=3, max_length=1000, description="The user's question. Not stored in plain text in the trace.")
    top_k: int = Field(default=4, ge=1, le=10, description="Number of chunks to retrieve before generation.")


class CitationOut(BaseModel):
    chunk_id: str
    doc_id: str
    title: str
    source_system: str
    checksum: str


class VerificationOut(BaseModel):
    passed: bool
    citations_valid: bool | None = None
    authorised: bool | None = None
    groundedness: float | None = None
    threshold: float | None = None
    reason: str | None = None


class QueryOut(BaseModel):
    request_id: str
    mode: Literal["generated", "cached_procedure", "retrieval_only", "abstained"] = Field(
        description="generated = normal path. The other three are degraded modes and say why in fallback_reason."
    )
    answer: str
    degraded: bool = Field(description="True for every mode except generated.")
    fallback_reason: str | None = Field(default=None, description="Reason code, e.g. circuit_open, timeout, dependency_error, verification_failed.")
    limitation: str | None = Field(default=None, description="What the caller must know about this answer.")
    snapshot_id: str | None
    freshness_seconds: float | None = Field(default=None, description="Age of the active snapshot.")
    citations: list[CitationOut]
    verification: VerificationOut | None = None
    stages: list[StageOut]


class SnapshotOut(BaseModel):
    snapshot_id: str
    status: Literal["candidate", "active", "retired", "rejected", "restored"]
    corpus_version: str
    index_version: str
    acl_version: str
    embedding_model: str
    chunk_count: int
    index_checksum: str
    created_at: str


class ValidationOut(BaseModel):
    snapshot_id: str
    passed: bool
    failures: list[str]
    checks: dict[str, bool]
    retrieval_pass_rate: float | None


class AliasOut(BaseModel):
    active: str | None
    previous: str | None


class BuildOut(BaseModel):
    status: Literal["promoted", "rejected", "failed"]
    stage: str
    reason: str | None
    attempts: int
    snapshot_id: str | None
    promoted: bool
    validation: ValidationOut | None = None
    alias: AliasOut | None = None


class BackupOut(BaseModel):
    backup_id: str
    path: str
    sha256: str
    snapshot_ids: list[str]
    chunk_count: int
    created_at: str
    alias: dict[str, Any]


class RestoreOut(BaseModel):
    restored_snapshots: list[str]
    restored_chunks: int
    alias: AliasOut
    reconciled: bool
    requeued_jobs: int
    backup_id: str
    elapsed_seconds: float | None = Field(default=None, description="Wall-clock time of verify, validate, write and reconcile.")


class FaultIn(BaseModel):
    dependency: Literal["vector_store", "model", "source_connector", "queue", "index"]
    mode: Literal["fail", "latency", "corrupt"]
    remaining: int | None = Field(default=None, ge=1, le=1000, description="Apply this many times, then clear. Omit to keep until cleared.")
    latency_ms: int = Field(default=0, ge=0, le=10000)


class FaultOut(FaultIn):
    pass


class JobIn(BaseModel):
    job_type: Literal["source_sync"] = Field(default="source_sync", description="Queue job type.")


class JobOut(BaseModel):
    job_id: int
    job_key: str
    job_type: str
    status: Literal["pending", "running", "done", "failed"]
    attempts: int
    last_error: str | None
    created_at: str
    updated_at: str
    created: bool | None = Field(default=None, description="False when the idempotency key matched an existing job.")


class DrainOut(BaseModel):
    processed: int
    done: int
    failed: int
    elapsed_ms: float
    depth: dict[str, int]


class ExperimentCheck(BaseModel):
    name: str
    passed: bool
    detail: str


class ExperimentReport(BaseModel):
    run_id: str
    experiment: str
    seed: int
    release_id: str
    created_at: str
    injected: dict[str, str]
    checks: list[ExperimentCheck]
    counts: dict[str, Any]
    timings_ms: dict[str, Any]
    duration_ms: float
    passed: bool
    report_hash: str = Field(description="SHA-256 over the deterministic fields. The same seed reproduces it.")


class ExperimentInfo(BaseModel):
    name: str
    hypothesis: str
    fault: str


class StatusOut(BaseModel):
    service: str
    alias: AliasOut
    dependencies: list[DependencyHealth]
    queue: dict[str, int]
    fault_injection_enabled: bool
    active_faults: list[FaultOut]
    latest_backup: str | None
    objectives: dict[str, Any]


class ObjectiveOut(BaseModel):
    objectives: dict[str, Any]
    sli_definitions: list[str]


class PolicyIn(BaseModel):
    dependency: str
    timeout_seconds: float = Field(gt=0, le=60)
    retry_limit: int = Field(ge=0, le=5)
    backoff_base_seconds: float = Field(default=0.05, ge=0, le=5)
    backoff_max_seconds: float = Field(default=0.5, ge=0, le=30)
    circuit_threshold: int = Field(ge=1, le=100)
    circuit_recovery_seconds: float = Field(default=5.0, gt=0, le=600)
    concurrency_limit: int = Field(ge=1, le=256)
    fallback_mode: str


class ReleaseEvidence(BaseModel):
    release_id: str
    experiments: list[ExperimentReport] = Field(description="Newest report per experiment for this release.")
    all_passed: bool
    run_count: int = Field(description="Total stored runs for this release, including superseded ones.")
    snapshots: list[SnapshotOut]
    generated_at: datetime
