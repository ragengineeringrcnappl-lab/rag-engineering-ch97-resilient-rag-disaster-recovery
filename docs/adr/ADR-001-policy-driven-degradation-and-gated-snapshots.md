# ADR-001: Per-dependency policies, explicit degraded modes and gated snapshots

Status: accepted for the Chapter 97 lab. Scope: airline operations knowledge assistant (synthetic data).

## Context

The PRD asks for an assistant that keeps answering safely when the model, the vector store, the queue or a
source connector fails, and that recovers without corrupting knowledge state. It must show SLOs, bounded retries,
circuit breakers, fallbacks, snapshot promotion, rollback, restore and chaos evidence.

## Baseline (what the PRD warns against)

A single RAG path: `retrieve -> generate -> return`, with a generic retry decorator around the model and the vector
store, a library default timeout, and an index that is rebuilt in place. Failure modes in this baseline:

- retries multiply load during an outage (retry storms), and nothing stops them,
- a failing model returns an error to the user instead of a safe, labelled answer,
- a corrupted rebuild overwrites the only good index, so there is nothing to roll back to,
- an "answer from cache during an outage" shortcut can serve evidence the user is no longer allowed to read.

## Decision

1. **DependencyPolicy per dependency** (`vector_store`, `model`, `source_connector`, `queue`, `index`): timeout,
   retry limit, backoff, breaker threshold and recovery, bulkhead size and a declared fallback mode. Policies live in
   the control schema and are reloaded every five seconds.
2. **ResilientCaller** wraps every dependency call in this order: breaker, bulkhead, per-attempt deadline,
   bounded retries with jittered exponential backoff, and a retry budget (retries are paid for by first attempts).
3. **Explicit degraded modes** in the LangGraph workflow: generated -> cached approved procedure -> retrieval-only ->
   abstention. Every degraded answer carries `fallback_reason` and `limitation`.
4. **Cached fallback is gated**: an approved answer is served only if its ACL version matches, it is younger than the
   staleness limit, its cited chunks still have the same checksums in the active snapshot, and the principal is
   authorised for every cited chunk. Otherwise the answer is abstained.
5. **Immutable snapshots with an alias**: builds write a candidate; a validator checks counts, checksums, ACL version,
   embedding dimension and retrieval tests before the `active` alias moves. The previous snapshot is kept for rollback.
6. **Backup and restore**: checksummed backups (SHA-256 sidecar). Restore verifies the checksum, validates every
   snapshot in memory, writes only if validation passes, then reconciles counts and index checksums.
7. **Idempotency keys** on builds (replays return the stored outcome) and on queue enqueue (unique job key).
8. **Chaos hooks** that are dev-only: `FAULT_INJECTION_ENABLED` is false by default, the chaos endpoints return 404
   when it is off, and the configuration refuses it in production.

## Alternatives considered

| Option | Why not chosen |
|---|---|
| Service mesh retries and circuit breakers only (Envoy or similar) | Cannot express the domain fallbacks (cache with ACL checks, retrieval-only answers) or the snapshot gate. Useful in production as a second layer, not a substitute. |
| Library-only retries (tenacity-style decorators) | No breaker, no bulkhead, no budget, and no link to the fallback decision. Retry storms remain possible. |
| Blue/green index swap without validation | Promotes whatever was built. The corrupted-candidate experiment would go live. |
| Read replica of the database as the only DR plan | Protects against node loss, not against bad index content, and gives no evidence of RTO or RPO for the knowledge state. |

## Consequences

- Positive: each degraded answer is explainable from the trace; retries are bounded by construction and tested;
  a bad candidate cannot reach traffic; rollback is a single alias change; chaos results are reproducible by seed.
- Negative: more moving parts (five policies, a validator, a queue, a backup format). The in-process breaker state is
  per data-plane replica, so with several replicas each one opens independently. A shared breaker store
  (for example Redis) would be needed at scale.
- Negative: `ThreadPoolExecutor` timeouts abandon a hung call rather than killing it. Under a true hang, a worker
  thread stays busy until the call returns. The bulkhead limits the damage but does not remove it.
- Negative: the cached fallback depends on PostgreSQL. If the database itself is down, the cache is down too.
  This lab shares one database; a production design would keep the approved-answer cache in a separate store.

## Evidence

Measured numbers are in `docs/evaluation/evaluation-report.md` and `docs/evaluation/chaos-report.json`.
The unit tests cover the breaker state machine, the attempt bound, the retry budget, the deadline, the gate, the
rollback, the restore and the cache rules. The live tests exercise the same paths over HTTP and PostgreSQL.
