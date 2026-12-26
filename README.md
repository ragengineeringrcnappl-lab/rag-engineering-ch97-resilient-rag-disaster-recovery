# Chapter 97: Resilient RAG for Airline Operations

A retrieval-augmented assistant for airline operations staff (controllers, maintenance engineers, duty managers,
SREs, knowledge stewards, incident commanders). It answers from approved **synthetic** maintenance procedures,
disruption playbooks and airport guidance. When a dependency fails it keeps answering safely, says why it is
degraded, recovers from known-good snapshots, and proves its behaviour with reproducible chaos experiments.

> All documents, identities and procedures in this project are synthetic and labelled as such. They are not
> airline, regulator or manufacturer material and must not be used for operations.

## Screenshots

| | |
|---|---|
| ![Generated answer with citations and workflow stepper](docs/screenshots/01-ask-generated.png) | ![Partner observer with no roles is abstained](docs/screenshots/02-ask-abstained-no-roles.png) |
| Generated answer, with the workflow stepper and citations (01) | No roles, no evidence: the assistant abstains (02) |
| ![Retrieval-only degraded answer during a model outage](docs/screenshots/03-ask-retrieval-only-degraded.png) | ![Dependency health with the model breaker](docs/screenshots/04-dependency-health-model-open.png) |
| Model outage: retrieval-only answer with the reason and limitation shown (03) | Breaker view after the outage window; the model breaker is in its half-open probe state (04) |
| ![Snapshots and disaster recovery](docs/screenshots/05-snapshots-and-dr.png) | ![Chaos lab](docs/screenshots/06-chaos-lab.png) |
| Snapshots, alias, backups and the ingestion queue (05) | Chaos lab with the five experiments and stored evidence (06) |
| ![Evidence and audit](docs/screenshots/07-evidence-and-audit.png) | ![Policies and release evidence](docs/screenshots/08-policies-and-release.png) |
| AnswerTraces and the append-only audit log (07) | DependencyPolicy editor and release evidence (08) |
| ![API reference](docs/screenshots/09-api-reference.png) | ![Knowledge Base: About this Project](docs/screenshots/10-kb-about.png) |
| API reference rendered from the live OpenAPI documents (09) | Knowledge Base: About this Project (10) |
| ![Term Glossary](docs/screenshots/11-kb-glossary.png) | ![Tools and Frameworks](docs/screenshots/12-kb-tools.png) |
| Term Glossary (11) | Tools and Frameworks (12) |
| ![Explain the Code](docs/screenshots/13-kb-code.png) | ![Check My Understanding](docs/screenshots/14-check-understanding.png) |
| Explain the Code: one question from the browser to the audit trail (13) | Check My Understanding, at the bottom of the left menu (14) |

## What it does

- **Every dependency call has a policy**: deadline, bounded retries with jittered backoff, a retry budget, a circuit
  breaker, a bulkhead and a declared fallback. The five dependencies are `vector_store`, `model`,
  `source_connector`, `queue` and `index`.
- **Degraded modes that say why**: `generated` (normal), `cached_procedure` (approved answer, re-checked for ACL,
  freshness and evidence checksums), `retrieval_only` (top verified passage), `abstained`. Every degraded answer has
  a `fallback_reason` and a `limitation`.
- **Snapshots with a gate**: each build writes an immutable candidate. Counts, checksums, ACL version, embedding
  dimension and retrieval tests must pass before the `active` alias moves. Rollback returns to the previous
  known-good snapshot.
- **Backup and verified restore**: SHA-256 sidecars; a tampered backup is refused; restore validates in memory
  before writing and reconciles counts and index checksums afterwards.
- **Idempotency**: builds replay with `Idempotency-Key`; queue jobs are unique by key; `SKIP LOCKED` claims.
- **Chaos harness** (dev only): five experiments (model outage, vector store outage, queue backlog, source connector
  failure, corrupted candidate index). Each has a hypothesis, a seed, a release id, checks and a reproducible
  `report_hash`. Fault injection is off unless `FAULT_INJECTION_ENABLED=true`, and the configuration refuses it in
  production.

## Architecture

```
 browser ──> nginx :8206 ──┬── /api/control ──> control-plane :8112 (8001 in container)
                           │                    policies, objectives, release evidence, audit reads, demo login
                           └── /api/data ─────> data-plane    :8113 (8000 in container)
                                                 LangGraph: identity -> retrieval -> generation -> verification
                                                            -> fallback (cache | retrieval-only | abstain) -> audit
                                                 ResilientCaller per dependency (breaker, bulkhead, deadline, retries)
                                                 snapshots, promotion gate, queue, backup/restore, chaos (dev)
                                                              │
                                           PostgreSQL 17 + pgvector :5446 (schemas control, data, audit)
```

Agents (one file each under `backend/app/agents/`): `identity_agent`, `retrieval_agent`, `generation_agent`,
`verification_agent`, `fallback_agent`, `audit_agent`, `ingestion_agent`, `index_agent`, `promotion_agent`,
`recovery_agent`, `chaos_agent`. The query path is a LangGraph workflow in `backend/app/workflows/query_graph.py`.
The ingestion pipeline (`backend/app/ingestion/pipeline.py`) uses LangChain's recursive splitter and embeddings.

## Run it

Requirements: Docker Desktop (Compose v2). No Python or Node is needed on the host to run the stack.

```bash
cd "projects/Chapter_97_Resilient_RAG_Disaster_Recovery"
docker compose up --build
```

Then open:

- UI: http://localhost:8206
- Control plane Swagger: http://localhost:8112/docs
- Data plane Swagger: http://localhost:8113/docs
- PostgreSQL (host port): localhost:5446, user `ops`, database `airline_ops`

Demo sign-in: the topbar lists synthetic identities (no passwords). `mx-tomas` is a maintenance engineer;
`partner-guest` has no roles and receives no evidence.

Settings are read from the environment or from a `.env` file (copy `.env.example`). The important ones:

| Variable | Default | Meaning |
|---|---|---|
| `FAULT_INJECTION_ENABLED` | `false` | Dev-only chaos hooks. Set `true` to run experiments. Refused when `ENVIRONMENT=production`. |
| `FF_AZURE_EMBEDDINGS_ENABLED` | `false` | Azure `text-embedding-3-large` (dimensions 1536) instead of the offline embedder. |
| `FF_AZURE_CHAT_ENABLED` | `false` | Azure OpenAI chat for generation instead of the extractive answerer. |
| `FF_CACHED_PROCEDURE_FALLBACK_ENABLED` | `true` | Allow the approved-answer cache as a fallback. |
| `FF_RETRIEVAL_ONLY_FALLBACK_ENABLED` | `true` | Allow retrieval-only answers when generation fails. |
| `CACHE_MAX_STALENESS_SECONDS` | `3600` | Maximum age of a cached approved answer. |
| `IDENTITY_SECRET`, `SERVICE_SECRET` | `change-me` | Development secrets. Use 32+ characters elsewhere. |

To run the chaos experiments with the stack:

```bash
FAULT_INJECTION_ENABLED=true docker compose up -d --force-recreate data-plane
python3 scripts/run_chaos_suite.py --seed 97 --release release-2026.12
```

## Tests

Unit tests (no database) and live end-to-end tests (`LIVE_STACK=1`) both run in the tests container:

```bash
docker compose up -d --build                          # stack must be healthy
FAULT_INJECTION_ENABLED=true docker compose --profile test run --rm tests
```

Without `FAULT_INJECTION_ENABLED=true` the chaos live tests skip. The tampered-backup live test runs only inside
the tests container, because it edits the backup file on the shared volume.

Unit tests can also run on the host in a virtual environment outside the project folder:

```bash
python3 -m venv /path/outside/box-sync/venv-ch97
/path/outside/box-sync/venv-ch97/bin/pip install -r backend/requirements.txt
cd backend && /path/outside/box-sync/venv-ch97/bin/python -m pytest -q
```

Test coverage by PRD acceptance criterion:

| Criterion | Where it is tested |
|---|---|
| No unbounded retries or retry storms | `test_retry_and_deadline.py` (attempt bound, retry budget), chaos `model_outage` |
| Breaker opens and recovers at its thresholds | `test_circuit_breaker.py`, `test_retry_and_deadline.py`, live `model_outage` |
| Unauthorised or stale cached evidence never served | `test_query_path.py` (ACL, staleness, superseded checksums, ACL version), chaos `vector_store_outage` |
| Candidate fails promotion on counts, checksums, ACLs or retrieval | `test_snapshot_gate.py`, chaos `corrupted_candidate_index` |
| Rollback within declared RTO | `test_snapshot_gate.py`, chaos `corrupted_candidate_index` |
| Restore meets declared RPO and keeps source/index consistency | `test_backup_restore.py`, live backup and restore, `scripts/run_evaluation.py` phase D |
| Degraded answers disclose limitation and freshness | `test_query_path.py`, live `test_model_outage_degrades_and_breaker_opens` |
| Chaos evidence reproducible and linked to release | `test_graph_and_chaos.py` (seed reproduces hash), live release evidence test |
| Dev-only fault hooks | `test_faults_and_config.py`, `test_api_contract.py`, live `test_chaos_endpoints_follow_the_dev_flag` |

Measured results are in `docs/evaluation/evaluation-report.md`.

## API

Both services publish OpenAPI, and the UI's **API reference** page renders the live documents. Every operation has
a summary, a tag, a description where useful, and documented error responses. The contract test in
`backend/tests/test_api_contract.py` checks this.

Control plane (`:8112`): `POST /v1/auth/login`, `GET /v1/me`, `GET /v1/policies`, `PUT /v1/policies/{dependency}`,
`GET /v1/objectives`, `GET /v1/releases/{release_id}/evidence`, `GET /v1/audit/events`.

Data plane (`:8113`): `POST /v1/query`, `GET /v1/status`, `GET /v1/traces`, `GET /v1/traces/{request_id}`,
`GET /v1/snapshots`, `POST /v1/snapshots/build` (needs `Idempotency-Key`), `POST /v1/snapshots/{id}/validate`,
`POST /v1/snapshots/{id}/promote`, `POST /v1/snapshots/rollback`, `POST|GET /v1/backups`,
`POST /v1/backups/{id}/restore`, `POST|GET /v1/ingest/jobs` (needs `Idempotency-Key` on POST),
`POST /v1/ingest/drain`, and the dev-only chaos endpoints `GET /v1/chaos/experiments`,
`POST|GET|DELETE /v1/chaos/faults`, `POST /v1/chaos/experiments/{name}/run`, `GET /v1/chaos/runs`.

## Knowledge Base

Left menu, in the **Knowledge Base** group:

- **About this Project**: goals, personas, architecture, acceptance criteria and the evidence for each.
- **Term Glossary**: 23 terms with a search box.
- **Tools & Frameworks**: every technology used, and the file where it appears.
- **Explain the Code**: one question followed from the browser through each file to the audit trail.

**Check My Understanding** is the last item of the left menu. It has at least seven multiple-choice questions for each
of the four Knowledge Base topics, with feedback on every answer.

## Repository layout

```
backend/app/        agents/ (one file per agent), workflows/ (LangGraph), resilience/ (policy, breaker, executor, budget, faults)
                    snapshots/ (manifest, validator, lifecycle, backup, retrieval tests), ingestion/, llm/, data_plane/, control_plane/
backend/tests/      unit tests (normal, boundary, negative, recovery) and test_live_stack.py (LIVE_STACK=1)
backend/data/fixtures/   synthetic corpus, identities, dependency policies with objectives, evaluation queries
frontend/           React 18 + Vite, plain CSS, nginx
scripts/            run_evaluation.py, run_chaos_suite.py, take_screenshots.py (Playwright), _client.py
docs/               adr/ADR-001, evaluation/ (evaluation-report.md, evaluation-report.json, chaos-report.json), screenshots/
deploy/azure/       main.bicep (reference deployment, see limitations)
```

## Limitations

- **Synthetic data only.** The corpus, identities and procedures are invented for teaching.
- **Azure is not deployed.** `deploy/azure/main.bicep` compiles with the Bicep CLI (0.49.2) but has not been
  deployed, and `az` was not available for validation or what-if. The Azure embedding and chat paths were not called.
- **Bicep secrets are in plain environment values.** A production deployment should use Key Vault references.
- **Offline defaults.** The default embedder is lexical (hashing) and the default generator is extractive. Answer
  quality is not representative of a hosted model.
- **Breaker state is per process.** With several data-plane replicas each one opens its own breakers.
- **Timeouts abandon calls, they do not kill them.** A hung dependency call keeps a worker thread busy until it returns.
- **Shared database.** The approved-answer cache lives in the same PostgreSQL as the snapshots. If the database is
  down, the cache is down too.
- **Demo auth.** Identities have no passwords and are HMAC tokens. Production should use OIDC (for example Entra ID).
- **Small evaluation.** 13 queries and 38 chunks; the numbers in `docs/evaluation/` describe this lab only.
- **No load test.** Chaos experiments run one at a time.
