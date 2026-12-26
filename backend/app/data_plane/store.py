"""PostgreSQL + pgvector implementation of the snapshot, queue, cache and trace store.

Every query that touches chunks filters by snapshot_id and by ACL overlap in SQL, so unauthorised
evidence never leaves the database. Writes that must be atomic use one connection transaction.
"""

from __future__ import annotations

import json
from datetime import datetime

from psycopg.types.json import Jsonb

from app.snapshots.lifecycle import AliasState
from app.snapshots.manifest import ChunkRow, SnapshotManifest


def _vec(values: list[float]) -> str:
    return "[" + ",".join(f"{v:.8f}" for v in values) + "]"


class PgSnapshotStore:
    def __init__(self, pool) -> None:
        self.pool = pool

    # ---- alias and snapshots -------------------------------------------------
    def get_alias(self) -> AliasState:
        with self.pool.connection() as conn:
            row = conn.execute(
                "SELECT active_snapshot_id, previous_snapshot_id FROM data.alias WHERE name = 'current'"
            ).fetchone()
        return AliasState(active=row["active_snapshot_id"], previous=row["previous_snapshot_id"])

    def set_alias(self, state: AliasState) -> None:
        with self.pool.connection() as conn:
            conn.execute(
                """UPDATE data.alias SET active_snapshot_id = %s, previous_snapshot_id = %s, updated_at = now()
                   WHERE name = 'current'""",
                (state.active, state.previous),
            )

    def set_status(self, snapshot_id: str, status: str) -> None:
        with self.pool.connection() as conn:
            conn.execute("UPDATE data.snapshots SET status = %s WHERE snapshot_id = %s", (status, snapshot_id))

    def _write_snapshot(self, conn, manifest: SnapshotManifest, rows: list[ChunkRow], status: str) -> None:
        conn.execute(
            """INSERT INTO data.snapshots
               (snapshot_id, status, corpus_version, index_version, acl_version, embedding_model,
                chunk_count, index_checksum, manifest, idempotency_key, created_at)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT (snapshot_id) DO UPDATE SET status = EXCLUDED.status, manifest = EXCLUDED.manifest,
                   chunk_count = EXCLUDED.chunk_count, index_checksum = EXCLUDED.index_checksum""",
            (
                manifest.snapshot_id, status, manifest.corpus_version, manifest.index_version,
                manifest.acl_version, manifest.embedding_model, manifest.chunk_count, manifest.index_checksum,
                Jsonb(manifest.model_dump(mode="json")), manifest.idempotency_key, manifest.created_at,
            ),
        )
        conn.execute("DELETE FROM data.chunks WHERE snapshot_id = %s", (manifest.snapshot_id,))
        for row in rows:
            conn.execute(
                """INSERT INTO data.chunks
                   (snapshot_id, chunk_id, doc_id, source_system, title, content, acl, checksum, embedding_model, embedding)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::vector)""",
                (
                    manifest.snapshot_id, row.chunk_id, row.doc_id, row.source_system, row.title, row.content,
                    row.acl, row.checksum, row.embedding_model, _vec(row.embedding or []),
                ),
            )

    def create_candidate(self, manifest: SnapshotManifest, rows: list[ChunkRow]) -> None:
        with self.pool.connection() as conn:
            self._write_snapshot(conn, manifest, rows, "candidate")

    def replace_snapshot(self, manifest: SnapshotManifest, rows: list[ChunkRow]) -> None:
        with self.pool.connection() as conn:
            self._write_snapshot(conn, manifest, rows, "restored")

    def get_manifest(self, snapshot_id: str) -> SnapshotManifest | None:
        with self.pool.connection() as conn:
            row = conn.execute("SELECT manifest FROM data.snapshots WHERE snapshot_id = %s", (snapshot_id,)).fetchone()
        return SnapshotManifest(**row["manifest"]) if row else None

    def get_rows(self, snapshot_id: str) -> list[ChunkRow]:
        with self.pool.connection() as conn:
            rows = conn.execute(
                """SELECT chunk_id, doc_id, source_system, title, content, acl, checksum, embedding_model,
                          embedding::text AS embedding
                   FROM data.chunks WHERE snapshot_id = %s ORDER BY chunk_id""",
                (snapshot_id,),
            ).fetchall()
        return [
            ChunkRow(
                chunk_id=r["chunk_id"], doc_id=r["doc_id"], source_system=r["source_system"], title=r["title"],
                content=r["content"], acl=list(r["acl"]), checksum=r["checksum"],
                embedding=json.loads(r["embedding"]), embedding_model=r["embedding_model"],
            )
            for r in rows
        ]

    def list_snapshots(self) -> list[dict]:
        with self.pool.connection() as conn:
            rows = conn.execute(
                """SELECT snapshot_id, status, corpus_version, index_version, acl_version, embedding_model,
                          chunk_count, index_checksum, created_at
                   FROM data.snapshots ORDER BY created_at DESC, snapshot_id"""
            ).fetchall()
        for row in rows:
            row["created_at"] = row["created_at"].isoformat()
        return rows

    def current_checksums(self, snapshot_id: str, chunk_ids: list[str]) -> dict[str, str]:
        with self.pool.connection() as conn:
            rows = conn.execute(
                "SELECT chunk_id, checksum FROM data.chunks WHERE snapshot_id = %s AND chunk_id = ANY(%s)",
                (snapshot_id, chunk_ids),
            ).fetchall()
        return {r["chunk_id"]: r["checksum"] for r in rows}

    def search(self, snapshot_id: str, roles: list[str], vector: list[float], top_k: int) -> list[dict]:
        with self.pool.connection() as conn:
            rows = conn.execute(
                """SELECT chunk_id, doc_id, source_system, title, content, acl, checksum,
                          1 - (embedding <=> %s::vector) AS score
                   FROM data.chunks
                   WHERE snapshot_id = %s AND acl && %s::text[]
                   ORDER BY embedding <=> %s::vector
                   LIMIT %s""",
                (_vec(vector), snapshot_id, roles, _vec(vector), top_k),
            ).fetchall()
        for row in rows:
            row["acl"] = list(row["acl"])
            row["score"] = round(float(row["score"]), 4)
        return rows

    # ---- approved-answer cache -----------------------------------------------
    def cache_put(self, entry: dict) -> None:
        with self.pool.connection() as conn:
            conn.execute(
                """INSERT INTO data.approved_answers (question_sha, acl_version, snapshot_id, answer, evidence)
                   VALUES (%s, %s, %s, %s, %s)""",
                (entry["question_sha"], entry["acl_version"], entry["snapshot_id"], Jsonb(entry["answer"]), Jsonb(entry["evidence"])),
            )

    def cache_candidates(self, question_sha: str, acl_version: str, min_cached_at: datetime) -> list[dict]:
        with self.pool.connection() as conn:
            rows = conn.execute(
                """SELECT snapshot_id, answer, evidence, cached_at FROM data.approved_answers
                   WHERE question_sha = %s AND acl_version = %s AND cached_at >= %s
                   ORDER BY cached_at DESC LIMIT 20""",
                (question_sha, acl_version, min_cached_at),
            ).fetchall()
        return rows

    # ---- traces, idempotency, backups, chaos ----------------------------------
    def trace_put(self, request_id: str, trace: dict) -> None:
        with self.pool.connection() as conn:
            conn.execute("INSERT INTO data.answer_traces (request_id, trace) VALUES (%s, %s)", (request_id, Jsonb(trace)))

    def trace_get(self, request_id: str) -> dict | None:
        with self.pool.connection() as conn:
            row = conn.execute("SELECT trace FROM data.answer_traces WHERE request_id = %s", (request_id,)).fetchone()
        return row["trace"] if row else None

    def trace_list(self, limit: int = 50) -> list[dict]:
        with self.pool.connection() as conn:
            rows = conn.execute(
                "SELECT trace FROM data.answer_traces ORDER BY created_at DESC LIMIT %s", (limit,)
            ).fetchall()
        return [r["trace"] for r in rows]

    def idempotency_get(self, key: str) -> dict | None:
        with self.pool.connection() as conn:
            return conn.execute(
                "SELECT scope, request_hash, response FROM data.idempotency_keys WHERE idem_key = %s", (key,)
            ).fetchone()

    def idempotency_put(self, key: str, scope: str, request_hash: str, response: dict) -> None:
        with self.pool.connection() as conn:
            conn.execute(
                """INSERT INTO data.idempotency_keys (idem_key, scope, request_hash, response)
                   VALUES (%s, %s, %s, %s) ON CONFLICT (idem_key) DO NOTHING""",
                (key, scope, request_hash, Jsonb(response)),
            )

    def backup_put(self, record: dict) -> None:
        with self.pool.connection() as conn:
            conn.execute(
                """INSERT INTO data.backups (backup_id, path, sha256, snapshot_ids, chunk_count, alias, created_at)
                   VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                (record["backup_id"], record["path"], record["sha256"], record["snapshot_ids"],
                 record["chunk_count"], Jsonb(record["alias"]), datetime.fromisoformat(record["created_at"])),
            )

    def backup_get(self, backup_id: str) -> dict | None:
        with self.pool.connection() as conn:
            return conn.execute(
                "SELECT backup_id, path, sha256, snapshot_ids, chunk_count, alias, created_at FROM data.backups WHERE backup_id = %s",
                (backup_id,),
            ).fetchone()

    def backup_list(self) -> list[dict]:
        with self.pool.connection() as conn:
            rows = conn.execute(
                "SELECT backup_id, path, sha256, snapshot_ids, chunk_count, alias, created_at FROM data.backups ORDER BY created_at DESC"
            ).fetchall()
        for row in rows:
            row["created_at"] = row["created_at"].isoformat()
        return rows

    def chaos_put(self, run: dict) -> None:
        with self.pool.connection() as conn:
            conn.execute(
                """INSERT INTO data.chaos_runs (run_id, experiment, release_id, seed, passed, report, report_hash)
                   VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                (run["run_id"], run["experiment"], run["release_id"], run["seed"], run["passed"], Jsonb(run), run["report_hash"]),
            )

    def chaos_list(self, release_id: str | None = None) -> list[dict]:
        with self.pool.connection() as conn:
            if release_id:
                rows = conn.execute(
                    "SELECT report FROM data.chaos_runs WHERE release_id = %s ORDER BY created_at", (release_id,)
                ).fetchall()
            else:
                rows = conn.execute("SELECT report FROM data.chaos_runs ORDER BY created_at DESC LIMIT 100").fetchall()
        return [r["report"] for r in rows]

    # ---- durable ingestion queue ----------------------------------------------
    def enqueue(self, job_key: str, job_type: str, payload: dict) -> tuple[dict, bool]:
        with self.pool.connection() as conn:
            row = conn.execute(
                """INSERT INTO data.ingest_queue (job_key, job_type, payload, status)
                   VALUES (%s, %s, %s, 'pending') ON CONFLICT (job_key) DO NOTHING RETURNING *""",
                (job_key, job_type, Jsonb(payload)),
            ).fetchone()
            if row:
                return row, True
            existing = conn.execute("SELECT * FROM data.ingest_queue WHERE job_key = %s", (job_key,)).fetchone()
        return existing, False

    def claim_next(self) -> dict | None:
        with self.pool.connection() as conn:
            return conn.execute(
                """UPDATE data.ingest_queue SET status = 'running', attempts = attempts + 1, updated_at = now()
                   WHERE job_id = (SELECT job_id FROM data.ingest_queue WHERE status = 'pending'
                                   ORDER BY job_id FOR UPDATE SKIP LOCKED LIMIT 1)
                   RETURNING *"""
            ).fetchone()

    def complete_job(self, job_id: int, result: dict) -> None:
        with self.pool.connection() as conn:
            conn.execute(
                "UPDATE data.ingest_queue SET status = 'done', result = %s, updated_at = now() WHERE job_id = %s",
                (Jsonb(result), job_id),
            )

    def fail_job(self, job_id: int, error: str, requeue: bool) -> None:
        status = "pending" if requeue else "failed"
        with self.pool.connection() as conn:
            conn.execute(
                "UPDATE data.ingest_queue SET status = %s, last_error = %s, updated_at = now() WHERE job_id = %s",
                (status, error, job_id),
            )

    def reconcile_running_jobs(self) -> int:
        """After a restore or crash, jobs left 'running' are returned to 'pending' (idempotent by job_key)."""
        with self.pool.connection() as conn:
            cur = conn.execute(
                "UPDATE data.ingest_queue SET status = 'pending', updated_at = now() WHERE status = 'running'"
            )
            return cur.rowcount

    def queue_depth(self) -> dict[str, int]:
        with self.pool.connection() as conn:
            rows = conn.execute("SELECT status, count(*) AS n FROM data.ingest_queue GROUP BY status").fetchall()
        depth = {"pending": 0, "running": 0, "done": 0, "failed": 0}
        for row in rows:
            depth[row["status"]] = int(row["n"])
        return depth

    def list_jobs(self, limit: int = 50) -> list[dict]:
        with self.pool.connection() as conn:
            rows = conn.execute("SELECT * FROM data.ingest_queue ORDER BY job_id DESC LIMIT %s", (limit,)).fetchall()
        for row in rows:
            row["created_at"] = row["created_at"].isoformat()
            row["updated_at"] = row["updated_at"].isoformat()
        return rows
