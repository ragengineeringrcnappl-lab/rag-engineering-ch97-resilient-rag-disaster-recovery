"""Dependency policies in the control schema. The data plane reloads them every few seconds, so an SRE
change takes effect without a restart. Seeded from the bootstrap file when the table is empty."""

from __future__ import annotations

from psycopg.types.json import Jsonb

from app.resilience.policy import DependencyPolicy


def seed_policies(pool, policies: dict[str, DependencyPolicy]) -> None:
    with pool.connection() as conn:
        for name, policy in policies.items():
            conn.execute(
                """INSERT INTO control.dependency_policies (dependency, policy, updated_by)
                   VALUES (%s, %s, 'bootstrap') ON CONFLICT (dependency) DO NOTHING""",
                (name, Jsonb(policy.model_dump(mode="json"))),
            )


def list_policies(pool) -> dict[str, DependencyPolicy]:
    with pool.connection() as conn:
        rows = conn.execute("SELECT policy FROM control.dependency_policies ORDER BY dependency").fetchall()
    return {row["policy"]["dependency"]: DependencyPolicy(**row["policy"]) for row in rows}


def upsert_policy(pool, policy: DependencyPolicy, updated_by: str) -> None:
    with pool.connection() as conn:
        conn.execute(
            """INSERT INTO control.dependency_policies (dependency, policy, updated_by, updated_at)
               VALUES (%s, %s, %s, now())
               ON CONFLICT (dependency) DO UPDATE SET policy = EXCLUDED.policy,
                   updated_by = EXCLUDED.updated_by, updated_at = now()""",
            (policy.dependency, Jsonb(policy.model_dump(mode="json")), updated_by),
        )
