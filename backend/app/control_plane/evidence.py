"""Release evidence: chaos reports linked to a release id, with the snapshot manifests in force."""

from __future__ import annotations

from datetime import datetime, timezone


def release_evidence(pool, release_id: str) -> dict:
    with pool.connection() as conn:
        runs = conn.execute(
            "SELECT report FROM data.chaos_runs WHERE release_id = %s ORDER BY created_at", (release_id,)
        ).fetchall()
        snapshots = conn.execute(
            """SELECT snapshot_id, status, corpus_version, index_version, acl_version, embedding_model,
                      chunk_count, index_checksum, created_at
               FROM data.snapshots ORDER BY created_at DESC LIMIT 10"""
        ).fetchall()
    latest: dict[str, dict] = {}
    for row in runs:  # ordered by time: the newest run of each experiment is the one the release relies on
        latest[row["report"]["experiment"]] = row["report"]
    experiments = [latest[name] for name in sorted(latest)]
    for row in snapshots:
        row["created_at"] = row["created_at"].isoformat()
    return {
        "release_id": release_id,
        "experiments": experiments,
        "all_passed": bool(experiments) and all(e["passed"] for e in experiments),
        "run_count": len(runs),
        "snapshots": snapshots,
        "generated_at": datetime.now(timezone.utc),
    }
