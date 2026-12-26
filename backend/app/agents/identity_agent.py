"""Identity agent: verifies the bearer token and extracts the principal used by every other agent."""

from __future__ import annotations

from app.security.tokens import TokenError, verify_token
from app.workflows.stages import begin, record


def authenticate(token: str, secret: str) -> dict:
    """Raises TokenError for missing, forged or expired tokens."""
    claims = verify_token(secret, token)
    return {
        "subject": claims["sub"],
        "display_name": claims.get("name", claims["sub"]),
        "roles": list(claims.get("roles", [])),
        "scope": claims.get("scope", "unscoped"),
    }


def run(state: dict, deps) -> dict:
    started = begin()
    try:
        principal = authenticate(state["token"], deps.settings.identity_secret)
    except TokenError as exc:
        return {
            "auth_error": str(exc),
            "principal": None,
            "roles": [],
            "stages": record(state, "identity", "failed", started, reason=str(exc)),
        }
    return {
        "auth_error": None,
        "principal": principal,
        "roles": principal["roles"],
        "stages": record(state, "identity", "ok", started, scope=principal["scope"]),
    }
