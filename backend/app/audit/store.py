"""Append-only audit trail. The database trigger in db/schema.sql rejects UPDATE and DELETE.

Audit rows never contain the question text or evidence content: only a SHA-256 of the question,
the decision and reason codes. Minimising retained payloads limits what an incident can leak.
"""

from __future__ import annotations

import hashlib

from psycopg.types.json import Jsonb


class AuditStore:
    def __init__(self, pool) -> None:
        self.pool = pool

    def record(
        self,
        *,
        request_id: str,
        principal: str,
        action: str,
        outcome: str,
        snapshot_id: str | None = None,
        reason_code: str | None = None,
        question: str | None = None,
        detail: dict | None = None,
    ) -> None:
        question_hash = hashlib.sha256(question.encode("utf-8")).hexdigest() if question else None
        with self.pool.connection() as conn:
            conn.execute(
                """INSERT INTO audit.events
                   (request_id, principal, action, outcome, snapshot_id, reason_code, question_sha256, detail)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                (request_id, principal, action, outcome, snapshot_id, reason_code, question_hash, Jsonb(detail or {})),
            )

    def list_events(self, limit: int = 100) -> list[dict]:
        with self.pool.connection() as conn:
            rows = conn.execute("SELECT * FROM audit.events ORDER BY id DESC LIMIT %s", (limit,)).fetchall()
        for row in rows:
            row["event_time"] = row["event_time"].isoformat()
        return rows
