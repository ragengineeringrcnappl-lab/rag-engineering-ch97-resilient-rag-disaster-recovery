# Evaluation report: Airline Operations Resilient RAG (Chapter 97)

All numbers below were measured on the local Docker Compose stack on the development machine on 2026-12-26, using
`scripts/run_evaluation.py` (raw output: `evaluation-report.json`) and `scripts/run_chaos_suite.py`
(raw output: `chaos-report.json`). The corpus is synthetic, the embedder is the offline hashing embedder,
and the generator is the extractive answerer. These are lab numbers, not production SLO attainment.

## 1. Normal operation (phase A)

| Measure | Value | Target (declared) |
|---|---|---|
| Requests (13 evaluation queries x 20 passes) | 260 | n/a |
| Availability (answered in any mode, no 5xx) | 100.0 % | 99 % |
| Grounded-answer success (generated, expected document cited) | 100.0 % | 90 % |
| Latency p50 / p95 / p99 (end to end, `/v1/query`) | 4.5 / 7.9 / 9.3 ms | p95 1500 ms |
| Unauthorised evidence returned | 0 by construction (ACL filter in SQL) | 0 |

Latency is low because the lab uses an offline embedder and extractive generation. An Azure deployment will be
dominated by the model call; this number does not predict it.

## 2. Model outage (phase B, fault injected on `model`)

| Measure | Value |
|---|---|
| Requests during outage | 65 |
| Answered in any mode | 65 (100 %) |
| Modes | 65 retrieval-only, 0 generated, 0 errors |
| Model breaker state after outage | open |
| Logical model calls vs. attempts made | 65 calls, 3 attempts |
| Retry amplification (attempts / calls) | 0.05 (bound: 1 + retry limit = 2) |
| Latency p50 / p95 / p99 | 3.8 / 8.6 / 39.2 ms |

The breaker opened after three consecutive failed attempts. The remaining 62 calls were rejected without touching
the model, which is the intended behaviour: no retry storm and fast degraded answers.

## 3. Vector store outage (phase C, fault injected on `vector_store`)

| Measure | Value |
|---|---|
| Requests (maintenance queries, warm cache) | 4 |
| Modes | 4 cached procedure, 0 generated |
| Unauthorised citations | 0 |
| Partner (no roles) probe during outage | abstained, no evidence |
| Latency p50 / p95 | 5.3 / 137.4 ms (includes the bounded retries) |

## 4. Disaster recovery (phase D)

| Measure | Measured | Declared |
|---|---|---|
| Recovery point (age of newest backup at failure, simulated 3 s later) | 3.0 s | 900 s |
| Recovery time (verify, validate, write, reconcile) | 0.084 s | 30 s |
| Restore reconciled (counts and index checksums) | yes | yes |
| Tampered backup refused | yes (live test, inside the tests container) | yes |

The recovery point is a lower bound for a real schedule: the test takes the backup seconds before the failure.

## 5. Chaos experiments (seed 97, release `release-2026.12`)

| Experiment | Result | Checks | Evidence |
|---|---|---|---|
| model_outage | passed | 5 of 5 | breaker opened, retries bounded, recovered after clear |
| vector_store_outage | passed | 6 of 6 | cached procedure only, cross-scope probe abstained, zero unauthorised citations |
| queue_backlog | passed | 5 of 5 | enqueue non-blocking (max 0.67 ms), backlog drained after clear in 0.02 s |
| source_connector_failure | passed | 4 of 4 | build aborted at fetch, active snapshot unchanged, rebuild promoted |
| corrupted_candidate_index | passed | 6 of 6 | corrupt candidate rejected, rollback restored previous in 0.001 s (declared 30 s) |

Reproducibility: re-running `model_outage` with seed 97 produced the same report hash
(`67d18b99c561...`) on both runs, so the report is reproducible from its seed and release id.

## 6. Test results

- Unit tests: 116 passed, 0 failed (run in a local virtual environment and inside the tests container).
- Live tests: 23 passed, 0 failed (inside the tests container with `FAULT_INJECTION_ENABLED=true`).

## 7. Cost during failure

Not measured. This lab has no cloud bill. The retry-amplification figure above is the proxy for extra model calls
during an outage: the bounded retry and the open breaker kept extra model attempts at 3 for 65 requests.

## 8. Limitations of this evaluation

- Small corpus (13 synthetic documents, 38 chunks) and 13 evaluation queries. Retrieval quality is not representative.
- The offline hashing embedder is lexical. Azure `text-embedding-3-large` was not called.
- Latency is measured on one laptop with one replica of each service.
- The faults are injected in-process at the adapter boundary. Real network partitions and slow TCP connections are not reproduced.
- No load test: the chaos experiments are sequential.
