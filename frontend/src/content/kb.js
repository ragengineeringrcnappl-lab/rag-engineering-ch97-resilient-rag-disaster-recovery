// Knowledge Base content: about, glossary, tools and frameworks, code walkthrough, and quizzes.
// Every quiz has at least seven questions. All airline data in the project is synthetic.

export const ABOUT = {
  title: "Airline Operations Resilient Knowledge Assistant",
  summary:
    "Operations staff ask for maintenance procedures, disruption playbooks and airport guidance and get grounded answers from approved sources. When a dependency fails, the assistant keeps answering safely: cached approved procedures, retrieval-only passages, or an explicit abstention, each with a stated reason and limitation. Based on Chapter 97 of Complete RAG Engineering (fault tolerance, disaster recovery and chaos testing). All data is synthetic.",
  goals: [
    "Bound every dependency call with a deadline, a retry budget and a circuit breaker.",
    "Never serve unauthorised or stale evidence as a fallback.",
    "Promote an index only after counts, checksums, ACLs and retrieval tests pass.",
    "Recover from a known-good snapshot within a declared RTO, and restore backups within a declared RPO.",
    "Prove resilience with reproducible chaos experiments linked to a release.",
  ],
  personas: [
    ["Airport operations controller", "Asks for ground delay, gate and low-visibility procedures."],
    ["Maintenance engineer", "Asks for inspection and fault isolation steps, sees maintenance documents only."],
    ["Duty manager", "Asks about AOG swaps, rebooking rules and crew duty, with restricted playbooks."],
    ["SRE", "Watches breakers and queues, runs backups and restores, runs chaos experiments."],
    ["Knowledge steward", "Builds candidate snapshots, validates and promotes them, edits policies."],
    ["Incident commander", "Reads traces and release evidence, approves recovery actions."],
  ],
  acceptance: [
    ["No retry storms", "Attempts never exceed requests x (1 + retry limit); retries are paid for by a budget.", "unit: retry budget and attempt bound; chaos: model_outage"],
    ["Breaker behaviour", "Breaker opens at its threshold, admits one probe, and closes when the probe succeeds.", "unit: circuit breaker; live: model breaker opens"],
    ["No unsafe fallback", "A cached answer is served only when ACL, freshness and evidence checksums still match.", "unit: stale, superseded and ACL cases; chaos: cross-scope probe"],
    ["Gate before promotion", "A damaged candidate is rejected and the active snapshot stays unchanged.", "chaos: corrupted_candidate_index"],
    ["Rollback within RTO", "Rollback restores the previous snapshot within the declared RTO (30 s).", "chaos: rollback_within_declared_rto"],
    ["Restore integrity", "A tampered backup is refused; a good restore reconciles counts and checksums.", "live: tampered backup refused; restore reconciled"],
    ["Degraded honesty", "Every degraded answer names its fallback reason and limitation.", "live: model outage returns retrieval_only with reason"],
    ["Reproducible evidence", "The same seed reproduces the same report hash; evidence is linked to the release.", "unit: seed reproducibility; live: release evidence"],
  ],
  architecture: [
    "Control plane (FastAPI, :8112): demo login, DependencyPolicy edits, objectives, release evidence, audit reads.",
    "Data plane (FastAPI, :8113): LangGraph query workflow, dependency wrappers, snapshots, queue, backup, restore, chaos hooks.",
    "PostgreSQL 17 with pgvector (:5446): control, data and audit schemas. Chunks are searched with ACL filters in SQL.",
    "Frontend (React + nginx, :8206): this UI. It calls both services through /api/control and /api/data.",
    "Fault injection exists only when FAULT_INJECTION_ENABLED=true. It is off by default and refused in production.",
  ],
};

export const GLOSSARY = [
  ["Circuit breaker", "A state machine per dependency: closed (calls flow), open (fail fast after repeated failures), half-open (one probe decides)."],
  ["Retry budget", "A token pool paid for by first attempts. Retries spend tokens, so a failing dependency cannot be amplified into a storm."],
  ["Deadline (timeout)", "The longest time one attempt may take. The caller stops waiting at the deadline and classifies the call as a timeout."],
  ["Bulkhead", "A cap on in-flight calls to one dependency, so one slow dependency cannot exhaust the whole service."],
  ["DependencyPolicy", "The contract for one dependency: timeout, retry limit, breaker threshold, concurrency limit and fallback mode."],
  ["Fallback mode", "What happens when a dependency is unavailable: cached_procedure, retrieval_only, abstain, reject_candidate, defer or none."],
  ["Degraded answer", "An answer that is not the normal generated path. It always carries a reason code and a limitation."],
  ["Snapshot", "An immutable corpus and index build with a manifest of counts and checksums. Once promoted it is never edited."],
  ["SnapshotManifest", "The contract for a snapshot: corpus and index versions, source counts, checksums, ACL version, embedding model and build parameters."],
  ["Active alias", "The pointer that decides which snapshot answers queries. Promotion and rollback move it."],
  ["Promotion gate", "The validation step that must pass before a candidate becomes active: counts, checksums, ACLs, embeddings and retrieval tests."],
  ["Rollback", "Moving the active alias back to the previous known-good snapshot. Measured against the RTO."],
  ["RTO", "Recovery time objective: the maximum acceptable time from failure to restored service."],
  ["RPO", "Recovery point objective: the maximum acceptable age of the data restored from the newest usable backup."],
  ["SLO / SLI", "Service level objective (the target) and service level indicator (the measured quantity), such as availability or p95 latency."],
  ["Idempotency key", "A client-chosen key. Replaying a write with the same key returns the stored result instead of repeating the work."],
  ["Durable queue", "Jobs stored in PostgreSQL and claimed with SKIP LOCKED. Enqueueing never blocks on a slow consumer."],
  ["Chaos experiment", "A planned fault with a hypothesis, a seed and checks. It injects, observes, clears, recovers and records evidence."],
  ["Blast radius", "How much of the system a fault can touch. Experiments are limited to the training environment."],
  ["Groundedness", "The share of an answer's content terms that appear in the cited evidence. Below the threshold, the answer fails verification."],
  ["ACL", "Access control list. Each chunk lists the roles allowed to read it. Filters run in SQL before any evidence leaves the database."],
  ["AnswerTrace", "One record per request: versions, evidence ids, verification result, fallback reason and stage timings. No question or evidence text."],
  ["Retry amplification", "Total attempts divided by logical requests for one dependency. A value near 1 means no extra load from retries."],
];

export const TOOLS = [
  {
    group: "Backend and orchestration",
    items: [
      ["Python 3.12", "Runtime for both services.", "backend/Dockerfile"],
      ["FastAPI and Pydantic v2", "HTTP APIs, request validation, response models and OpenAPI for Swagger.", "backend/app/control_plane/api.py, backend/app/data_plane/api.py, backend/app/api_models.py"],
      ["LangGraph", "Typed state machine for the query workflow with conditional routing to fallback.", "backend/app/workflows/query_graph.py"],
      ["LangChain core and text splitters", "Embeddings interface and the recursive character splitter used for chunking.", "backend/app/ingestion/chunking.py, backend/app/llm/embeddings.py"],
      ["langchain-openai", "Azure OpenAI embeddings and chat, enabled only by feature flags.", "backend/app/llm/embeddings.py, backend/app/llm/answerer.py"],
    ],
  },
  {
    group: "Resilience",
    items: [
      ["Circuit breaker (own implementation)", "Closed, open and half-open states with a single probe.", "backend/app/resilience/circuit_breaker.py"],
      ["ResilientCaller", "Deadline, bounded retries with jittered exponential backoff, bulkhead and breaker in one wrapper.", "backend/app/resilience/executor.py"],
      ["Retry budget", "Token pool that caps retries as a share of first attempts.", "backend/app/resilience/retry_budget.py"],
      ["Fault injection hooks", "Dev-only fail, latency and corrupt faults behind FAULT_INJECTION_ENABLED.", "backend/app/resilience/faults.py"],
      ["DependencyPolicy (Pydantic)", "Validated contract per dependency, stored in the control schema.", "backend/app/resilience/policy.py, backend/app/control_plane/policy_store.py"],
    ],
  },
  {
    group: "Data and retrieval",
    items: [
      ["PostgreSQL 17", "Snapshots, chunks, cache, queue, traces, backups, chaos runs and the append-only audit table.", "backend/app/db/schema.sql"],
      ["pgvector", "vector(1536) column with an HNSW cosine index and ACL filtering in the same query.", "backend/app/data_plane/store.py"],
      ["psycopg 3 and psycopg-pool", "Database driver and connection pool with dict rows.", "backend/app/bootstrap.py, backend/app/data_plane/store.py"],
      ["Azure text-embedding-3-large", "Production embedding model with dimensions=1536. Offline hashing embedder for local runs.", "backend/app/llm/embeddings.py"],
      ["Snapshot validator", "Counts, checksums, ACL and embedding checks, plus retrieval tests.", "backend/app/snapshots/validator.py, backend/app/snapshots/retrieval_tests.py"],
      ["Backup and restore", "Checksummed JSON backups with SHA-256 sidecars and reconciliation after restore.", "backend/app/snapshots/backup.py, backend/app/agents/recovery_agent.py"],
    ],
  },
  {
    group: "Frontend",
    items: [
      ["React 18", "Pages, state and components for the workspace and the Knowledge Base.", "frontend/src/App.jsx"],
      ["Vite 5", "Build tool and development proxy to the two services.", "frontend/vite.config.js"],
      ["nginx 1.27", "Serves the built UI and proxies /api/control and /api/data to the services.", "frontend/nginx.conf"],
      ["Plain CSS with keyframes", "Count-up stats, stepper animation, animated SVG architecture and breaker tracks. No chart library.", "frontend/src/styles.css, frontend/src/components/"],
    ],
  },
  {
    group: "Operations, testing and delivery",
    items: [
      ["Docker Compose", "One command starts Postgres, the one-shot migration, both services and the UI.", "docker-compose.yml"],
      ["pytest", "Unit tests for normal, boundary, negative and recovery cases; live tests behind LIVE_STACK=1.", "backend/tests/"],
      ["Playwright (Python)", "Screenshots of the running UI for the README and docs.", "scripts/take_screenshots.py"],
      ["Azure Bicep", "Container Apps, PostgreSQL Flexible Server with pgvector, Azure OpenAI deployments and feature flags. Not validated here.", "deploy/azure/main.bicep"],
    ],
  },
];

export const CODE_GUIDE = [
  { title: "1. The browser calls the data plane", file: "frontend/src/api.js → data.query()", text: "The Ask page sends the question with the bearer token to /api/data/v1/query. nginx strips the prefix and forwards to the data-plane container on port 8000." },
  { title: "2. The endpoint hands off to the workflow", file: "backend/app/data_plane/api.py → query()", text: "The endpoint runs the LangGraph workflow through answer_question() and turns the final state into a QueryOut response with mode, reason, limitation and citations." },
  { title: "3. Identity: verify the token", file: "backend/app/agents/identity_agent.py", text: "The identity agent verifies the HMAC signature and expiry, then reads the subject, roles and scope. A forged or expired token stops the graph and the request is still audited as denied." },
  { title: "4. Retrieval runs behind a policy", file: "backend/app/agents/retrieval_agent.py + backend/app/resilience/executor.py", text: "The retrieval agent embeds the question and calls the vector store through ResilientCaller. The caller checks the breaker, takes a bulkhead slot, enforces the deadline and retries within the budget. On failure it returns a reason code such as circuit_open or timeout." },
  { title: "5. The ACL is applied in SQL", file: "backend/app/data_plane/store.py → search()", text: "The pgvector query filters on snapshot_id and on ACL overlap with the principal's roles, then orders by cosine distance. Unauthorised chunks never leave the database." },
  { title: "6. Generation and verification", file: "backend/app/agents/generation_agent.py, verification_agent.py", text: "Generation calls the model through its own policy. Verification checks that every citation was retrieved for this request, that each cited chunk is authorised, and that groundedness meets 0.6." },
  { title: "7. Fallback when something failed", file: "backend/app/agents/fallback_agent.py + backend/app/resilience/approved_cache.py", text: "A failed retrieval first tries the approved-answer cache. A cache hit must match the ACL version, be younger than the staleness limit, cite chunks whose checksums still match the active snapshot, and be authorised for the principal. Otherwise the answer is retrieval-only or an abstention." },
  { title: "8. Audit without payloads", file: "backend/app/agents/audit_agent.py, backend/app/audit/store.py", text: "The audit agent stores the AnswerTrace (identifiers, versions, reason codes, stage timings and a question hash) and an append-only audit event. Database triggers reject updates and deletes." },
  { title: "9. Snapshots, promotion and recovery", file: "backend/app/ingestion/pipeline.py, backend/app/agents/promotion_agent.py, backend/app/snapshots/", text: "Ingestion fetches documents, chunks them with LangChain, embeds them, writes a candidate and reads it back. The promotion gate validates it and only then moves the active alias. Rollback and verified restore use the same validator." },
  { title: "10. Chaos experiments and evidence", file: "backend/app/agents/chaos_agent.py + control_plane/evidence.py", text: "Each experiment injects a fault, observes the modes and counts, clears the fault, waits for the breaker's half-open probe and checks the acceptance criteria. The report hash covers the deterministic fields, so the same seed reproduces it. Release evidence reads the newest report per experiment." },
];

export const QUIZZES = {
  "kb-about": {
    title: "About this Project",
    questions: [
      { question: "What must happen before a damaged candidate index can serve queries?", options: ["Nothing: the active alias moves first", "It must pass the promotion gate: counts, checksums, ACLs, embeddings and retrieval tests", "Only an SRE restart is required", "The model must approve it"], answer: 1, explain: "The promotion gate validates the candidate by reading it back from the store. A damaged candidate is rejected and the active snapshot is unchanged." },
      { question: "What does 'degraded' mean for an answer in this project?", options: ["The answer is slower", "Any mode other than generated, with a reason code and a limitation", "The answer was truncated", "The user is logged out"], answer: 1, explain: "Cached procedure, retrieval-only and abstention are degraded modes. Each names its fallback_reason and its limitation." },
      { question: "Which principle governs fallbacks?", options: ["Always return the best cached answer", "Serve nothing that is unauthorised or stale", "Serve the newest unvalidated candidate", "Ask the model to guess"], answer: 1, explain: "A cache entry is served only when ACL version, freshness, evidence checksums and the principal's authorisation all match." },
      { question: "Where is the chaos hook switched on?", options: ["In the UI settings page", "FAULT_INJECTION_ENABLED=true on the data service, which is off by default and refused in production", "It is always on in Docker", "In the Azure portal only"], answer: 1, explain: "The fault hooks are dev-only. The chaos endpoints return 404 when the flag is off." },
      { question: "What is the purpose of the RTO and RPO declared for this lab?", options: ["Decoration for the README", "They are the targets the rollback, restore and backup evidence are measured against", "They set the model temperature", "They control the page size of the API"], answer: 1, explain: "RTO is the recovery time target (30 s here). RPO is the maximum age of restored data (900 s here). Both are checked in the evidence." },
      { question: "Which services does the UI call?", options: ["Only the database", "The control plane (8112) and data plane (8113) through nginx prefixes", "Azure directly from the browser", "A third-party chatbot API"], answer: 1, explain: "nginx proxies /api/control and /api/data to the two FastAPI services. The browser never talks to the database." },
      { question: "What data does this project use?", options: ["Real airline manuals", "Synthetic procedures, playbooks and identities, labelled as synthetic", "Customer bookings", "Live flight tracking"], answer: 1, explain: "Everything is synthetic and labelled. The project makes no claim about real airline procedures." },
    ],
  },
  "kb-glossary": {
    title: "Term Glossary",
    questions: [
      { question: "What does a circuit breaker do in the half-open state?", options: ["Blocks all calls forever", "Admits one probe call to test recovery", "Retries every request ten times", "Deletes the snapshot"], answer: 1, explain: "Half-open admits a single probe. Success closes the breaker; failure opens it again." },
      { question: "Why is a retry budget used?", options: ["To make retries faster", "To stop retries from amplifying load on a failing dependency", "To store retry logs", "To encrypt tokens"], answer: 1, explain: "Retries are paid for by first attempts, so a storm of failures cannot multiply the load." },
      { question: "What is a bulkhead?", options: ["A cap on in-flight calls to one dependency", "A database index", "A kind of backup", "A UI theme"], answer: 0, explain: "The bulkhead (concurrency limit) keeps one slow dependency from exhausting the service." },
      { question: "What does RPO measure?", options: ["Time to restore service", "Maximum acceptable age of restored data", "Number of retries", "Token lifetime"], answer: 1, explain: "RPO is the data-loss window: the age of the newest usable backup at failure time." },
      { question: "What is an idempotency key for?", options: ["Encrypting the request", "Making a replayed write return the stored result", "Counting users", "Sorting results"], answer: 1, explain: "Replaying the same key returns the stored response, so retries of a build do not build twice." },
      { question: "What is the active alias?", options: ["A user name", "The pointer that decides which snapshot answers queries", "A log level", "A feature flag"], answer: 1, explain: "Promotion moves the alias to a validated candidate. Rollback moves it back to the previous snapshot." },
      { question: "What does groundedness measure?", options: ["How long the answer is", "The share of answer terms found in the cited evidence", "The model's temperature", "The number of users online"], answer: 1, explain: "Verification fails an answer whose groundedness is below 0.6, and falls back to the retrieved passage." },
      { question: "What does a DependencyPolicy NOT contain?", options: ["Timeout", "Retry limit", "The text of the documents", "Fallback mode"], answer: 2, explain: "Policies hold resilience settings only. Document text lives in snapshots and never in policy records." },
    ],
  },
  "kb-tools": {
    title: "Tools & Frameworks",
    questions: [
      { question: "Which framework runs the query workflow?", options: ["Celery", "LangGraph", "Airflow", "Kubernetes"], answer: 1, explain: "LangGraph holds the typed state and the conditional routing to fallback (app/workflows/query_graph.py)." },
      { question: "Where is the resilience wrapper for dependency calls?", options: ["frontend/src/api.js", "backend/app/resilience/executor.py", "docker-compose.yml", "scripts/take_screenshots.py"], answer: 1, explain: "ResilientCaller combines the breaker, bulkhead, deadline, retries and budget." },
      { question: "Which extension stores the embeddings?", options: ["PostGIS", "pgvector", "Redis", "SQLite"], answer: 1, explain: "pgvector provides the vector(1536) column and the HNSW index in PostgreSQL 17." },
      { question: "Which splitter chunks the documents?", options: ["A regex in the UI", "LangChain RecursiveCharacterTextSplitter", "A GPU kernel", "Manual copy-paste"], answer: 1, explain: "ingestion/chunking.py uses the LangChain recursive splitter with a 500 character size and 60 character overlap." },
      { question: "How does the UI reach the services?", options: ["Direct browser connections to the database", "nginx proxies /api/control and /api/data", "Through a WebSocket to Azure", "Through a browser extension"], answer: 1, explain: "frontend/nginx.conf strips the prefixes and forwards to control-plane:8001 and data-plane:8000." },
      { question: "Which build tool compiles the React UI?", options: ["Webpack 2", "Vite", "Gulp", "Parcel 1"], answer: 1, explain: "Vite builds the frontend inside the frontend Docker image." },
      { question: "What is the Azure embedding model used with the Azure flag?", options: ["text-embedding-ada-001", "text-embedding-3-large with dimensions=1536", "all-MiniLM", "A local BERT"], answer: 1, explain: "The Azure path requests dimensions=1536 so the vector fits the pgvector HNSW index limit." },
      { question: "Where is the Azure infrastructure described?", options: ["In a screenshot only", "deploy/azure/main.bicep (not validated in this environment)", "In the browser cache", "In the migrate container"], answer: 1, explain: "The Bicep file defines Container Apps, PostgreSQL with pgvector, Azure OpenAI and the FF_* flags. It is not validated here because no az CLI is available." },
    ],
  },
  "kb-code": {
    title: "Explain the Code",
    questions: [
      { question: "Which agent verifies the bearer token?", options: ["retrieval_agent", "identity_agent", "audit_agent", "chaos_agent"], answer: 1, explain: "identity_agent.authenticate() verifies the HMAC signature and expiry and returns the principal." },
      { question: "When does the workflow go straight to audit?", options: ["When retrieval succeeds", "When identity fails, so denied requests still leave evidence", "When the cache is warm", "Never"], answer: 1, explain: "identity -> audit on auth_error. The request is recorded as denied." },
      { question: "Where is the ACL enforced for retrieval?", options: ["In the browser", "In the SQL WHERE clause (acl && roles) before results leave the database", "In the nginx config", "In a Docker label"], answer: 1, explain: "store.search() filters snapshot_id and ACL overlap in the same query." },
      { question: "What does fallback_agent do first when retrieval fails?", options: ["Calls the model without evidence", "Tries the approved-answer cache with ACL, freshness and checksum checks", "Deletes the trace", "Promotes a candidate"], answer: 1, explain: "approved_cache.lookup() must pass all checks; otherwise the answer is retrieval-only or an abstention." },
      { question: "What does the promotion gate do when a checksum fails?", options: ["Promotes anyway", "Marks the candidate rejected and leaves the alias unchanged", "Deletes the active snapshot", "Retries the build forever"], answer: 1, explain: "promotion_agent.evaluate_and_promote() sets status rejected and returns without moving the alias." },
      { question: "Why does the chaos report hash exclude timings?", options: ["Timings are secret", "So the same seed reproduces the same hash on different machines", "Timings are not measured", "The hash is random"], answer: 1, explain: "The hash covers experiment, seed, injected faults, check outcomes and counts. Timings are reported but excluded." },
      { question: "What happens to jobs left 'running' after a restore?", options: ["They are deleted", "They are returned to 'pending' (reconciliation), keyed by idempotency", "They are marked done", "They are exported to Azure"], answer: 1, explain: "recovery_agent.restore() calls reconcile_running_jobs(), and the queue's unique job_key prevents duplicates." },
    ],
  },
};
