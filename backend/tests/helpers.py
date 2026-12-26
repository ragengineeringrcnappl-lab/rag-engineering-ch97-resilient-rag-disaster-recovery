"""Test helpers: an in-memory implementation of the store used by the agents, and a deps builder.

The in-memory store mirrors the PostgreSQL store's method names and semantics so the same agents run
in unit tests without a database. Live PostgreSQL behaviour is covered by test_live_stack.py.
"""

from __future__ import annotations

import json
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.config import Settings
from app.ingestion.source_connector import FixtureSourceConnector
from app.llm.answerer import ExtractiveAnswerer
from app.llm.embeddings import HashingEmbeddings
from app.resilience.executor import DependencyRegistry
from app.resilience.faults import FaultInjector
from app.resilience.policy import load_objectives, load_policies
from app.runtime import Deps
from app.snapshots.lifecycle import AliasState
from app.snapshots.manifest import ChunkRow, SnapshotManifest
from app.snapshots.retrieval_tests import search_rows

FIXTURES = Path(__file__).resolve().parents[1] / "data" / "fixtures"
IDENTITY_SECRET = "unit-test-identity-secret-0123456789"


def make_settings(backup_dir: str, **overrides) -> Settings:
    base = dict(
        service_name="test",
        environment="test",
        database_url="postgresql://unused",
        identity_secret=IDENTITY_SECRET,
        service_secret="unit-test-service-secret-0123456789",
        control_plane_url="http://control",
        data_plane_url="http://data",
        embedding_model_id="local-hash-1536",
        embedding_dimensions=1536,
        corpus_path=str(FIXTURES / "airline_ops_corpus.json"),
        identity_fixture_path=str(FIXTURES / "identities.json"),
        policy_bootstrap_path=str(FIXTURES / "dependency_policies.json"),
        eval_queries_path=str(FIXTURES / "eval_queries.json"),
        backup_dir=backup_dir,
        ingest_on_start=False,
        demo_identity_enabled=True,
        fault_injection_enabled=True,
        cache_max_staleness_seconds=3600.0,
        retry_budget_ratio=0.2,
    )
    base.update(overrides)
    return Settings(**base)


class MemoryStore:
    """Same method names as PgSnapshotStore, held in Python dicts."""

    def __init__(self) -> None:
        self.alias = AliasState(active=None, previous=None)
        self.snapshots: dict[str, dict] = {}
        self.cache: list[dict] = []
        self.traces: dict[str, dict] = {}
        self.jobs: list[dict] = []
        self.backups: dict[str, dict] = {}
        self.chaos: list[dict] = []
        self.idempotency: dict[str, dict] = {}

    # alias & snapshots
    def get_alias(self) -> AliasState:
        return AliasState(self.alias.active, self.alias.previous)

    def set_alias(self, state: AliasState) -> None:
        self.alias = AliasState(state.active, state.previous)

    def set_status(self, snapshot_id: str, status: str) -> None:
        self.snapshots[snapshot_id]["status"] = status

    def create_candidate(self, manifest: SnapshotManifest, rows: list[ChunkRow]) -> None:
        self.snapshots[manifest.snapshot_id] = {"manifest": manifest, "rows": [_copy_row(r) for r in rows], "status": "candidate", "created_at": manifest.created_at}

    def replace_snapshot(self, manifest: SnapshotManifest, rows: list[ChunkRow]) -> None:
        self.snapshots[manifest.snapshot_id] = {"manifest": manifest, "rows": [_copy_row(r) for r in rows], "status": "restored", "created_at": manifest.created_at}

    def get_manifest(self, snapshot_id: str):
        entry = self.snapshots.get(snapshot_id)
        return entry["manifest"] if entry else None

    def get_rows(self, snapshot_id: str) -> list[ChunkRow]:
        entry = self.snapshots.get(snapshot_id)
        return [_copy_row(r) for r in entry["rows"]] if entry else []

    def list_snapshots(self) -> list[dict]:
        return [
            {"snapshot_id": sid, "status": e["status"], "corpus_version": e["manifest"].corpus_version, "index_version": e["manifest"].index_version,
             "acl_version": e["manifest"].acl_version, "embedding_model": e["manifest"].embedding_model, "chunk_count": e["manifest"].chunk_count,
             "index_checksum": e["manifest"].index_checksum, "created_at": e["created_at"].isoformat()}
            for sid, e in self.snapshots.items()
        ]

    def current_checksums(self, snapshot_id: str, chunk_ids: list[str]) -> dict[str, str]:
        rows = {r.chunk_id: r.checksum for r in self.get_rows(snapshot_id)}
        return {cid: rows[cid] for cid in chunk_ids if cid in rows}

    def search(self, snapshot_id: str, roles: list[str], vector: list[float], top_k: int) -> list[dict]:
        ranked = search_rows(self.get_rows(snapshot_id), vector, roles, top_k)
        return [
            {"chunk_id": r.chunk_id, "doc_id": r.doc_id, "source_system": r.source_system, "title": r.title, "content": r.content, "acl": list(r.acl), "checksum": r.checksum}
            for r in ranked
        ]

    # cache, traces, idempotency
    def cache_put(self, entry: dict) -> None:
        self.cache.append({**entry, "cached_at": datetime.now(timezone.utc)})

    def cache_candidates(self, question_sha: str, acl_version: str, min_cached_at: datetime) -> list[dict]:
        rows = [c for c in self.cache if c["question_sha"] == question_sha and c["acl_version"] == acl_version and c["cached_at"] >= min_cached_at]
        return sorted(rows, key=lambda c: c["cached_at"], reverse=True)

    def age_cache(self, seconds: float) -> None:
        for entry in self.cache:
            entry["cached_at"] = entry["cached_at"] - timedelta(seconds=seconds)

    def trace_put(self, request_id: str, trace: dict) -> None:
        self.traces[request_id] = trace

    def trace_get(self, request_id: str):
        return self.traces.get(request_id)

    def trace_list(self, limit: int = 50) -> list[dict]:
        return list(self.traces.values())[-limit:]

    def idempotency_get(self, key: str):
        return self.idempotency.get(key)

    def idempotency_put(self, key: str, scope: str, request_hash: str, response: dict) -> None:
        self.idempotency.setdefault(key, {"scope": scope, "request_hash": request_hash, "response": response})

    # backups
    def backup_put(self, record: dict) -> None:
        self.backups[record["backup_id"]] = record

    def backup_get(self, backup_id: str):
        return self.backups.get(backup_id)

    def backup_list(self) -> list[dict]:
        return sorted(self.backups.values(), key=lambda b: b["created_at"], reverse=True)

    # chaos
    def chaos_put(self, run: dict) -> None:
        self.chaos.append(run)

    def chaos_list(self, release_id=None) -> list[dict]:
        return [r for r in self.chaos if release_id is None or r["release_id"] == release_id]

    # queue
    def enqueue(self, job_key: str, job_type: str, payload: dict):
        for job in self.jobs:
            if job["job_key"] == job_key:
                return job, False
        job = {"job_id": len(self.jobs) + 1, "job_key": job_key, "job_type": job_type, "payload": payload, "status": "pending", "attempts": 0, "last_error": None, "created_at": datetime.now(timezone.utc), "updated_at": datetime.now(timezone.utc)}
        self.jobs.append(job)
        return job, True

    def claim_next(self):
        for job in self.jobs:
            if job["status"] == "pending":
                job["status"] = "running"
                job["attempts"] += 1
                return dict(job)
        return None

    def complete_job(self, job_id: int, result: dict) -> None:
        self.jobs[job_id - 1]["status"] = "done"

    def fail_job(self, job_id: int, error: str, requeue: bool) -> None:
        job = self.jobs[job_id - 1]
        job["status"] = "pending" if requeue else "failed"
        job["last_error"] = error

    def reconcile_running_jobs(self) -> int:
        count = 0
        for job in self.jobs:
            if job["status"] == "running":
                job["status"] = "pending"
                count += 1
        return count

    def queue_depth(self) -> dict:
        depth = {"pending": 0, "running": 0, "done": 0, "failed": 0}
        for job in self.jobs:
            depth[job["status"]] += 1
        return depth


def _copy_row(row: ChunkRow) -> ChunkRow:
    return ChunkRow(**{**row.__dict__, "acl": list(row.acl), "embedding": list(row.embedding) if row.embedding else None})


class RecordingAudit:
    def __init__(self) -> None:
        self.events: list[dict] = []

    def record(self, **event) -> None:
        self.events.append(event)


def make_deps(backup_dir: str, *, flags: dict | None = None, answerer=None, sleep=None, **settings_overrides) -> Deps:
    from app.feature_flags import DEFAULT_FLAGS

    settings = make_settings(backup_dir, **settings_overrides)
    policies = load_policies(settings.policy_bootstrap_path)
    objectives = load_objectives(settings.policy_bootstrap_path)
    source = FixtureSourceConnector(settings.corpus_path)
    kwargs = {} if sleep is None else {"sleep": sleep}
    registry = DependencyRegistry(policies, settings.retry_budget_ratio, **kwargs)
    return Deps(
        settings=settings,
        flags={**DEFAULT_FLAGS, **(flags or {})},
        registry=registry,
        faults=FaultInjector(enabled=settings.fault_injection_enabled, sleep=time.sleep),
        store=MemoryStore(),
        audit=RecordingAudit(),
        embedder=HashingEmbeddings(1536),
        answerer=answerer or ExtractiveAnswerer(),
        source=source,
        eval_queries=json.loads((FIXTURES / "eval_queries.json").read_text(encoding="utf-8"))["queries"],
        acl_version=source.acl_version(),
        expected_dimensions=1536,
        objectives_rto_seconds=float(objectives["rto_seconds"]["target"]),
        objectives_rpo_seconds=float(objectives["rpo_seconds"]["target"]),
    )


def token_for(deps: Deps, sub: str, roles: list[str], scope: str = "test") -> str:
    from app.security.tokens import issue_token

    return issue_token(deps.settings.identity_secret, {"sub": sub, "name": sub, "roles": roles, "scope": scope})


def new_tmp_dir(prefix: str = "ch97") -> str:
    import tempfile

    return tempfile.mkdtemp(prefix=prefix + "-" + uuid.uuid4().hex[:4] + "-")
