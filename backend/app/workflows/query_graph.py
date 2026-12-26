"""LangGraph workflow for one question:

    identity -> retrieval -> generation -> verification -> fallback -> audit -> END

Routing:
* identity failure goes straight to audit (denied requests still leave evidence),
* retrieval failure or no evidence goes to fallback (cached procedure, else abstain),
* generation failure or failed verification goes to fallback (retrieval-only, else abstain),
* otherwise the generated answer passes through fallback unchanged ("not_needed").

Each node delegates to one agent module in app/agents/.
"""

from __future__ import annotations

from typing import Any, TypedDict

from langgraph.graph import END, StateGraph

from app.agents import audit_agent, fallback_agent, generation_agent, identity_agent, retrieval_agent, verification_agent


class QueryState(TypedDict, total=False):
    request_id: str
    token: str
    question: str
    top_k: int
    auth_error: str | None
    principal: dict[str, Any] | None
    roles: list[str]
    snapshot_id: str | None
    passages: list[dict[str, Any]]
    retrieval_error: str | None
    draft: dict[str, Any] | None
    generation_error: str | None
    verification: dict[str, Any]
    mode: str
    answer_text: str
    citations: list[str]
    fallback_reason: str | None
    limitation: str | None
    cited_evidence: list[dict[str, Any]]
    stages: list[dict[str, Any]]


def build_query_graph(deps):
    def identity(state: QueryState) -> dict:
        return identity_agent.run(state, deps)

    def retrieve(state: QueryState) -> dict:
        return retrieval_agent.run(state, deps)

    def generate(state: QueryState) -> dict:
        return generation_agent.run(state, deps)

    def verify(state: QueryState) -> dict:
        return verification_agent.run(state, deps)

    def fallback(state: QueryState) -> dict:
        return fallback_agent.run(state, deps)

    def audit(state: QueryState) -> dict:
        return audit_agent.run(state, deps)

    graph = StateGraph(QueryState)
    graph.add_node("identity", identity)
    graph.add_node("retrieval", retrieve)
    graph.add_node("generation", generate)
    graph.add_node("verification", verify)
    graph.add_node("fallback", fallback)
    graph.add_node("audit", audit)
    graph.set_entry_point("identity")

    graph.add_conditional_edges(
        "identity",
        lambda s: "audit" if s.get("auth_error") else "retrieval",
        {"audit": "audit", "retrieval": "retrieval"},
    )
    graph.add_conditional_edges(
        "retrieval",
        lambda s: "fallback" if (s.get("retrieval_error") or not s.get("passages")) else "generation",
        {"fallback": "fallback", "generation": "generation"},
    )
    graph.add_conditional_edges(
        "generation",
        lambda s: "fallback" if s.get("generation_error") or not s.get("draft") else "verification",
        {"fallback": "fallback", "verification": "verification"},
    )
    graph.add_edge("verification", "fallback")
    graph.add_edge("fallback", "audit")
    graph.add_edge("audit", END)
    return graph.compile()
