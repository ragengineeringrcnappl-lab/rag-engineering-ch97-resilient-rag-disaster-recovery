"""Demo bearer tokens: HMAC-SHA256 signed, short-lived, carry the principal's roles.

Demo identities have no password. In production the same claims come from an OIDC provider
(Entra ID); this module only verifies the signature and expiry.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time


class TokenError(ValueError):
    """Raised for malformed, tampered or expired tokens."""


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    padded = text + "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(padded.encode("ascii"))


def issue_token(secret: str, claims: dict, ttl_seconds: int = 3600, now: float | None = None) -> str:
    issued = int(time.time() if now is None else now)
    body = dict(claims, iat=issued, exp=issued + ttl_seconds)
    payload = _b64(json.dumps(body, sort_keys=True).encode("utf-8"))
    signature = _b64(hmac.new(secret.encode("utf-8"), payload.encode("ascii"), hashlib.sha256).digest())
    return f"{payload}.{signature}"


def verify_token(secret: str, token: str, now: float | None = None) -> dict:
    try:
        payload, signature = token.split(".", 1)
    except ValueError as exc:
        raise TokenError("malformed token") from exc
    expected = _b64(hmac.new(secret.encode("utf-8"), payload.encode("ascii"), hashlib.sha256).digest())
    if not hmac.compare_digest(expected, signature):
        raise TokenError("bad signature")
    try:
        claims = json.loads(_unb64(payload))
    except (ValueError, UnicodeDecodeError) as exc:
        raise TokenError("unreadable claims") from exc
    current = time.time() if now is None else now
    if int(claims.get("exp", 0)) < current:
        raise TokenError("token expired")
    return claims
