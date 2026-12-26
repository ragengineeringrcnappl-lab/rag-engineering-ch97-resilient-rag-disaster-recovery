-- Chapter 97 schema. Idempotent: safe to run on every `migrate` start.
-- Schemas: control (policies, objectives), data (snapshots, chunks, cache, queue, traces, backups,
-- chaos runs), audit (append-only events).

CREATE EXTENSION IF NOT EXISTS vector;
CREATE SCHEMA IF NOT EXISTS control;
CREATE SCHEMA IF NOT EXISTS data;
CREATE SCHEMA IF NOT EXISTS audit;

-- control: per-dependency resilience contracts (DependencyPolicy)
CREATE TABLE IF NOT EXISTS control.dependency_policies (
    dependency     TEXT PRIMARY KEY,
    policy         JSONB NOT NULL,
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_by     TEXT NOT NULL DEFAULT 'bootstrap'
);

-- data: immutable snapshots. manifest holds the SnapshotManifest contract as JSON.
CREATE TABLE IF NOT EXISTS data.snapshots (
    snapshot_id      TEXT PRIMARY KEY,
    status           TEXT NOT NULL CHECK (status IN ('candidate', 'active', 'retired', 'rejected', 'restored')),
    corpus_version   TEXT NOT NULL,
    index_version    TEXT NOT NULL,
    acl_version      TEXT NOT NULL,
    embedding_model  TEXT NOT NULL,
    chunk_count      INTEGER NOT NULL CHECK (chunk_count >= 0),
    index_checksum   TEXT NOT NULL,
    manifest         JSONB NOT NULL,
    idempotency_key  TEXT,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- The alias row decides what queries see. `previous` is the last known-good snapshot for rollback.
CREATE TABLE IF NOT EXISTS data.alias (
    name                 TEXT PRIMARY KEY,
    active_snapshot_id   TEXT REFERENCES data.snapshots (snapshot_id),
    previous_snapshot_id TEXT REFERENCES data.snapshots (snapshot_id),
    updated_at           TIMESTAMPTZ NOT NULL DEFAULT now()
);
INSERT INTO data.alias (name) VALUES ('current') ON CONFLICT (name) DO NOTHING;

CREATE TABLE IF NOT EXISTS data.chunks (
    snapshot_id      TEXT NOT NULL REFERENCES data.snapshots (snapshot_id) ON DELETE CASCADE,
    chunk_id         TEXT NOT NULL,
    doc_id           TEXT NOT NULL,
    source_system    TEXT NOT NULL,
    title            TEXT NOT NULL DEFAULT '',
    content          TEXT NOT NULL,
    acl              TEXT[] NOT NULL,
    checksum         TEXT NOT NULL,
    embedding_model  TEXT NOT NULL,
    embedding        vector(1536) NOT NULL,
    PRIMARY KEY (snapshot_id, chunk_id)
);
CREATE INDEX IF NOT EXISTS chunks_acl_gin ON data.chunks USING GIN (acl);
CREATE INDEX IF NOT EXISTS chunks_embedding_hnsw ON data.chunks USING hnsw (embedding vector_cosine_ops);

-- Approved answers kept for the cached-procedure fallback. Served only while the evidence checksums
-- still match the active snapshot and the ACL version is unchanged.
CREATE TABLE IF NOT EXISTS data.approved_answers (
    id              BIGSERIAL PRIMARY KEY,
    question_sha    TEXT NOT NULL,
    acl_version     TEXT NOT NULL,
    snapshot_id     TEXT NOT NULL,
    answer          JSONB NOT NULL,
    evidence        JSONB NOT NULL,
    cached_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS approved_answers_lookup ON data.approved_answers (question_sha, acl_version, cached_at DESC);

-- AnswerTrace: one row per request. Stores hashes and identifiers, never the question or evidence text.
CREATE TABLE IF NOT EXISTS data.answer_traces (
    request_id   TEXT PRIMARY KEY,
    trace        JSONB NOT NULL,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Durable ingestion queue. job_key is the idempotency key: a replayed enqueue returns the same job.
CREATE TABLE IF NOT EXISTS data.ingest_queue (
    job_id      BIGSERIAL PRIMARY KEY,
    job_key     TEXT NOT NULL UNIQUE,
    job_type    TEXT NOT NULL,
    payload     JSONB NOT NULL DEFAULT '{}'::jsonb,
    status      TEXT NOT NULL CHECK (status IN ('pending', 'running', 'done', 'failed')),
    attempts    INTEGER NOT NULL DEFAULT 0,
    last_error  TEXT,
    result      JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Idempotency records for write APIs: the same key with the same body returns the stored response.
CREATE TABLE IF NOT EXISTS data.idempotency_keys (
    idem_key      TEXT PRIMARY KEY,
    scope         TEXT NOT NULL,
    request_hash  TEXT NOT NULL,
    response      JSONB NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS data.backups (
    backup_id    TEXT PRIMARY KEY,
    path         TEXT NOT NULL,
    sha256       TEXT NOT NULL,
    snapshot_ids TEXT[] NOT NULL,
    chunk_count  INTEGER NOT NULL,
    alias        JSONB NOT NULL,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS data.chaos_runs (
    run_id       TEXT PRIMARY KEY,
    experiment   TEXT NOT NULL,
    release_id   TEXT NOT NULL,
    seed         INTEGER NOT NULL,
    passed       BOOLEAN NOT NULL,
    report       JSONB NOT NULL,
    report_hash  TEXT NOT NULL,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- audit: append-only. Updates and deletes are rejected by trigger.
CREATE TABLE IF NOT EXISTS audit.events (
    id              BIGSERIAL PRIMARY KEY,
    event_time      TIMESTAMPTZ NOT NULL DEFAULT now(),
    request_id      TEXT NOT NULL,
    principal       TEXT NOT NULL,
    action          TEXT NOT NULL,
    outcome         TEXT NOT NULL,
    snapshot_id     TEXT,
    reason_code     TEXT,
    question_sha256 TEXT,
    detail          JSONB NOT NULL DEFAULT '{}'::jsonb
);

CREATE OR REPLACE FUNCTION audit.reject_mutation() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'audit.events is append-only';
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS events_no_update ON audit.events;
CREATE TRIGGER events_no_update BEFORE UPDATE OR DELETE ON audit.events
    FOR EACH ROW EXECUTE FUNCTION audit.reject_mutation();
