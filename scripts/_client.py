"""Small HTTP client shared by the evaluation, chaos and screenshot scripts (standard library only)."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

CONTROL = os.getenv("CONTROL_URL", "http://localhost:8112")
DATA = os.getenv("DATA_URL", "http://localhost:8113")


def call(base: str, path: str, *, method: str = "GET", token: str | None = None, body: dict | None = None, headers: dict | None = None, timeout: float = 120.0):
    req_headers = {"Accept": "application/json", **(headers or {})}
    if token:
        req_headers["Authorization"] = f"Bearer {token}"
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        req_headers["Content-Type"] = "application/json"
    request = urllib.request.Request(f"{base}{path}", data=data, method=method, headers=req_headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8")
            return response.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8")
        try:
            return exc.code, json.loads(raw)
        except json.JSONDecodeError:
            return exc.code, raw


def login(user_id: str) -> str:
    status, body = call(CONTROL, "/v1/auth/login", method="POST", body={"user_id": user_id})
    if status != 200:
        raise RuntimeError(f"login failed for {user_id}: {status} {body}")
    return body["access_token"]
