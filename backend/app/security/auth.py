"""FastAPI dependencies for bearer authentication and role checks, shared by both services."""

from __future__ import annotations

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.agents.identity_agent import authenticate
from app.security.tokens import TokenError

_bearer = HTTPBearer(auto_error=False, description="Demo bearer token from POST /v1/auth/login.")


def make_principal_dependency(get_secret):
    def current_principal(credentials: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> dict:
        if credentials is None:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "missing bearer token")
        try:
            return authenticate(credentials.credentials, get_secret())
        except TokenError as exc:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, f"invalid token: {exc}") from exc

    return current_principal


def require_roles(principal_dep, *roles: str):
    def checker(principal: dict = Depends(principal_dep)) -> dict:
        if roles and not set(roles).intersection(principal["roles"]):
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"requires one of roles: {', '.join(roles)}")
        return principal

    return checker
