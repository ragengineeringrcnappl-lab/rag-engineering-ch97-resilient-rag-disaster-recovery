"""Control plane API (port 8001 in the container, 8112 on the host).

Demo login, dependency policies (SRE-editable), service objectives, release evidence and audit reads.
The control plane never touches retrieval or answer text. Swagger: /docs.
"""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query, Request, status

from app import bootstrap
from app.api_models import ErrorBody, LoginIn, ObjectiveOut, PolicyIn, Principal, ReleaseEvidence, TokenOut
from app.audit.store import AuditStore
from app.config import load_settings
from app.control_plane.evidence import release_evidence
from app.control_plane.policy_store import list_policies, upsert_policy, seed_policies
from app.resilience.policy import DependencyPolicy, KNOWN_DEPENDENCIES, load_objectives, load_policies
from app.security.auth import make_principal_dependency, require_roles
from app.security.tokens import issue_token

SETTINGS = load_settings()
_ANY = make_principal_dependency(lambda: SETTINGS.identity_secret)
SRE = require_roles(_ANY, "sre")
STEWARD_OR_IC = require_roles(_ANY, "knowledge_steward", "sre", "incident_commander")


@asynccontextmanager
async def lifespan(app: FastAPI):
    pool = bootstrap.open_pool(SETTINGS.database_url)
    seed_policies(pool, load_policies(SETTINGS.policy_bootstrap_path))
    app.state.pool = pool
    app.state.audit = AuditStore(pool)
    app.state.objectives = load_objectives(SETTINGS.policy_bootstrap_path)
    app.state.identities = json.loads(Path(SETTINGS.identity_fixture_path).read_text(encoding="utf-8"))["identities"]
    yield
    pool.close()


app = FastAPI(
    title="Airline Operations Resilient RAG: Control Plane",
    version="1.0.0",
    summary="Demo login, dependency policies, service objectives, release evidence and audit reads.",
    description=(
        "Owns the resilience contracts (DependencyPolicy per dependency) and the declared objectives "
        "(SLO, RTO, RPO). Chaos evidence is linked to a release here. The control plane is never on the "
        "answer path. All identities are synthetic demo accounts."
    ),
    lifespan=lifespan,
    docs_url="/docs",
    openapi_url="/openapi.json",
)

ERR_401 = {401: {"model": ErrorBody, "description": "Missing or invalid bearer token."}}
ERR_403 = {403: {"model": ErrorBody, "description": "Authenticated, but the principal lacks a required role."}}


@app.get("/health", tags=["Operations"], summary="Liveness and database readiness", response_model=dict)
def health(request: Request) -> dict:
    with request.app.state.pool.connection() as conn:
        conn.execute("SELECT 1")
    return {"status": "ok", "service": "control-plane"}


@app.post(
    "/v1/auth/login",
    tags=["Identity"],
    summary="Demo login: exchange a synthetic identity id for a signed bearer token",
    response_model=TokenOut,
    responses={403: {"model": ErrorBody, "description": "Demo identities are disabled."}, 404: {"model": ErrorBody, "description": "Unknown demo identity."}},
)
def login(request: Request, body: LoginIn) -> TokenOut:
    """Demo identities have no password. Set DEMO_IDENTITY_ENABLED=false for any shared environment."""
    if not SETTINGS.demo_identity_enabled:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "demo identities are disabled")
    identity = next((i for i in request.app.state.identities if i["sub"] == body.user_id), None)
    if identity is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown demo identity")
    claims = {"sub": identity["sub"], "name": identity["name"], "roles": identity["roles"], "scope": identity["scope"]}
    ttl = 3600
    token = issue_token(SETTINGS.identity_secret, claims, ttl_seconds=ttl)
    principal = Principal(subject=claims["sub"], display_name=claims["name"], roles=claims["roles"], scope=claims["scope"])
    return TokenOut(access_token=token, expires_in=ttl, principal=principal)


@app.get("/v1/me", tags=["Identity"], summary="The principal behind the bearer token", response_model=Principal, responses={**ERR_401})
def me(principal: dict = Depends(_ANY)) -> Principal:
    return Principal(subject=principal["subject"], display_name=principal["display_name"], roles=principal["roles"], scope=principal["scope"])


@app.get("/v1/policies", tags=["Resilience policy"], summary="DependencyPolicy for every dependency", response_model=list[dict], responses={**ERR_401})
def get_policies(request: Request, principal: dict = Depends(_ANY)) -> list[dict]:
    return [p.model_dump(mode="json") for p in list_policies(request.app.state.pool).values()]


@app.put(
    "/v1/policies/{dependency}",
    tags=["Resilience policy"],
    summary="Change one dependency's timeout, retries, breaker, bulkhead or fallback (SRE only)",
    response_model=dict,
    responses={**ERR_401, **ERR_403, 404: {"model": ErrorBody, "description": "Unknown dependency."}, 422: {"model": ErrorBody, "description": "Policy values are out of range."}},
)
def put_policy(request: Request, dependency: str, body: PolicyIn, principal: dict = Depends(SRE)) -> dict:
    """The data plane reloads policies within 5 seconds. Breaker state is kept when the settings are unchanged."""
    if dependency not in KNOWN_DEPENDENCIES:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown dependency")
    if body.dependency != dependency:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "path and body dependency differ")
    try:
        policy = DependencyPolicy(**body.model_dump())
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    upsert_policy(request.app.state.pool, policy, updated_by=principal["subject"])
    return policy.model_dump(mode="json")


@app.get("/v1/objectives", tags=["Service objectives"], summary="Declared SLO/SLI targets, RTO and RPO", response_model=ObjectiveOut, responses={**ERR_401})
def objectives(request: Request, principal: dict = Depends(_ANY)) -> ObjectiveOut:
    return ObjectiveOut(
        objectives=request.app.state.objectives,
        sli_definitions=[
            "availability = answered queries / total queries (any mode, no 5xx)",
            "grounded-answer success = generated or cached answers with valid, authorised, grounded citations",
            "freshness = age of the active snapshot",
            "p95/p99 latency = end-to-end /v1/query latency",
            "unauthorised evidence = cited or returned chunks the principal may not read (must be 0)",
            "retry amplification = attempts / logical requests per dependency",
        ],
    )


@app.get(
    "/v1/releases/{release_id}/evidence",
    tags=["Release evidence"],
    summary="Chaos reports and snapshot manifests linked to one release",
    response_model=ReleaseEvidence,
    responses={**ERR_401, **ERR_403},
)
def evidence(request: Request, release_id: str, principal: dict = Depends(STEWARD_OR_IC)) -> ReleaseEvidence:
    """Chaos evidence is reproducible: each report carries the seed and a report_hash over its deterministic fields."""
    return ReleaseEvidence(**release_evidence(request.app.state.pool, release_id))


@app.get("/v1/audit/events", tags=["Audit"], summary="Append-only audit events (hashes and reason codes only)", response_model=list[dict], responses={**ERR_401, **ERR_403})
def audit_events(request: Request, limit: int = Query(default=100, ge=1, le=500), principal: dict = Depends(STEWARD_OR_IC)) -> list[dict]:
    return request.app.state.audit.list_events(limit)
