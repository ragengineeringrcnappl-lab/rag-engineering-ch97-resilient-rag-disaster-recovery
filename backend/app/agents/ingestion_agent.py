"""Ingestion agent: reads source documents through the source_connector policy and drains the
durable queue through the queue policy.

Queue job `source_sync` checks one connector and records the document count. Jobs are claimed with
FOR UPDATE SKIP LOCKED, so two workers never process the same job, and a job that fails is requeued
until its attempt budget is spent.
"""

from __future__ import annotations

from app.resilience.executor import DependencyError
from app.workflows.stages import begin

MAX_JOB_ATTEMPTS = 3


def fetch_documents(deps) -> list[dict]:
    """Raises DependencyError when the connector cannot be read within its policy."""

    def fetch():
        deps.faults.apply("source_connector")
        return deps.source.fetch_documents()

    return deps.registry.caller("source_connector").call(fetch)


def drain_queue(deps, max_jobs: int) -> dict:
    processed, done, failed = 0, 0, 0
    started = begin()
    while processed < max_jobs:
        try:
            job = deps.registry.caller("queue").call(_claim, deps)
        except DependencyError:
            break  # the queue is unavailable; leave the backlog for the next drain
        if job is None:
            break
        processed += 1
        try:
            result = _process(job, deps)
        except DependencyError as exc:
            failed += 1
            deps.store.fail_job(job["job_id"], exc.reason, requeue=job["attempts"] < MAX_JOB_ATTEMPTS)
            continue
        done += 1
        deps.store.complete_job(job["job_id"], result)
    return {"processed": processed, "done": done, "failed": failed, "elapsed_ms": round((begin() - started) * 1000, 2), "depth": deps.store.queue_depth()}


def _claim(deps) -> dict | None:
    deps.faults.apply("queue")
    return deps.store.claim_next()


def _process(job: dict, deps) -> dict:
    if job["job_type"] == "source_sync":
        docs = [d for d in fetch_documents(deps)]
        return {"documents_seen": len(docs), "connector": deps.source.path.name}
    raise ValueError(f"unknown job type {job['job_type']}")
