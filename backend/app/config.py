"""Runtime configuration, loaded from environment variables (12-factor style).

Every secret has a development default so `docker compose up` works out of the box.
`validate()` refuses those defaults when ENVIRONMENT=production, and refuses to enable
fault injection in production under any circumstances.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

DEV_SECRET_MARKER = "change-me"


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    service_name: str
    environment: str
    database_url: str
    identity_secret: str
    service_secret: str
    control_plane_url: str
    data_plane_url: str
    embedding_model_id: str
    embedding_dimensions: int
    corpus_path: str
    identity_fixture_path: str
    policy_bootstrap_path: str
    eval_queries_path: str
    backup_dir: str
    ingest_on_start: bool
    demo_identity_enabled: bool
    fault_injection_enabled: bool
    cache_max_staleness_seconds: float
    retry_budget_ratio: float

    def validate(self) -> None:
        if self.fault_injection_enabled and self.environment == "production":
            raise RuntimeError("FAULT_INJECTION_ENABLED must never be true in production")
        if self.environment != "production":
            return
        for name, value in (
            ("IDENTITY_SECRET", self.identity_secret),
            ("SERVICE_SECRET", self.service_secret),
        ):
            if value == DEV_SECRET_MARKER or len(value) < 32:
                raise RuntimeError(f"{name} must be a strong secret (32+ chars) in production")
        if self.demo_identity_enabled:
            raise RuntimeError("DEMO_IDENTITY_ENABLED must be false in production")


def load_settings() -> Settings:
    settings = Settings(
        service_name=os.getenv("SERVICE_NAME", "data-plane"),
        environment=os.getenv("ENVIRONMENT", "development"),
        database_url=os.getenv("DATABASE_URL", "postgresql://ops:ops@localhost:5432/airline_ops"),
        identity_secret=os.getenv("IDENTITY_SECRET", DEV_SECRET_MARKER),
        service_secret=os.getenv("SERVICE_SECRET", DEV_SECRET_MARKER),
        control_plane_url=os.getenv("CONTROL_PLANE_URL", "http://localhost:8001"),
        data_plane_url=os.getenv("DATA_PLANE_URL", "http://localhost:8000"),
        embedding_model_id=os.getenv("EMBEDDING_MODEL_ID", "local-hash-1536"),
        embedding_dimensions=int(os.getenv("EMBEDDING_DIMENSIONS", "1536")),
        corpus_path=os.getenv("CORPUS_PATH", "/app/data/fixtures/airline_ops_corpus.json"),
        identity_fixture_path=os.getenv("IDENTITY_FIXTURE_PATH", "/app/data/fixtures/identities.json"),
        policy_bootstrap_path=os.getenv("POLICY_BOOTSTRAP_PATH", "/app/data/fixtures/dependency_policies.json"),
        eval_queries_path=os.getenv("EVAL_QUERIES_PATH", "/app/data/fixtures/eval_queries.json"),
        backup_dir=os.getenv("BACKUP_DIR", "/app/backups"),
        ingest_on_start=_env_bool("INGEST_ON_START", False),
        demo_identity_enabled=_env_bool("DEMO_IDENTITY_ENABLED", True),
        # Dev-only fault injection hooks. Off by default; the chaos endpoints return 404 when off.
        fault_injection_enabled=_env_bool("FAULT_INJECTION_ENABLED", False),
        cache_max_staleness_seconds=float(os.getenv("CACHE_MAX_STALENESS_SECONDS", "3600")),
        retry_budget_ratio=float(os.getenv("RETRY_BUDGET_RATIO", "0.2")),
    )
    settings.validate()
    return settings
