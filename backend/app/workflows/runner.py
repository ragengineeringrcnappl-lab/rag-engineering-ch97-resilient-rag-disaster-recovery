"""Entry point that runs the LangGraph query workflow for one request."""

from __future__ import annotations

import uuid

from app.security.tokens import issue_token
from app.workflows.query_graph import build_query_graph

_GRAPHS: dict[int, object] = {}


def graph_for(deps):
    key = id(deps)
    if key not in _GRAPHS:
        _GRAPHS[key] = build_query_graph(deps)
    return _GRAPHS[key]


def issue_demo_token(deps, claims: dict, ttl_seconds: int = 3600) -> str:
    return issue_token(deps.settings.identity_secret, claims, ttl_seconds=ttl_seconds)


def answer_question(deps, *, token: str, question: str, request_id: str | None = None) -> dict:
    state = graph_for(deps).invoke(
        {
            "request_id": request_id or uuid.uuid4().hex,
            "token": token,
            "question": question,
            "stages": [],
        }
    )
    return state
