"""LangGraph query workflow: normal, degraded and negative paths, and the ACL and cache rules.

Stub answerers and in-memory stores keep these deterministic. Live tests cover the real stack.
"""

import pytest

from app.resilience import approved_cache
from app.resilience.faults import FaultMode, FaultSpec
from app.snapshots.manifest import ChunkRow
from app.workflows.runner import answer_question
from app.agents import fallback_agent, verification_agent
from tests.helpers import make_deps, token_for

MX = ["maintenance_engineer"]
QUESTION = "How do I inspect the nose wheel steering actuator for leakage?"


@pytest.fixture()
def deps(tmp_path):
    from app.agents import promotion_agent
    from app.ingestion import pipeline

    d = make_deps(str(tmp_path / "b"))
    assert pipeline.build_and_promote(d, idempotency_key="query-bootstrap-1")["promoted"]
    return d


def ask(deps, roles, question=QUESTION, sub="u1"):
    token = token_for(deps, sub, roles)
    return answer_question(deps, token=token, question=question)


def test_normal_path_generates_a_grounded_answer_with_valid_citations(deps):
    state = ask(deps, MX)
    assert state["mode"] == "generated"
    assert state["fallback_reason"] is None
    assert state["citations"] and all(c.startswith("MX-PROC-SYN-001") for c in state["citations"])
    assert state["verification"]["passed"] is True
    assert "actuator" in state["answer_text"].lower()


def test_trace_is_written_without_question_or_evidence_text(deps):
    state = ask(deps, MX)
    trace = deps.store.trace_get(state["request_id"])
    assert trace["question_sha256"] and "question" not in trace
    assert all("content" not in str(v) for v in trace.values() if isinstance(v, dict))


def test_invalid_token_is_denied_and_still_audited(deps):
    state = answer_question(deps, token="garbage.token", question=QUESTION)
    assert state["auth_error"]
    assert state.get("mode") is None
    assert deps.audit.events[-1]["outcome"] == "denied"


def test_principal_without_roles_gets_no_evidence(deps):
    state = ask(deps, [], sub="partner")
    assert state["passages"] == []
    assert state["mode"] == "abstained"
    assert state["fallback_reason"] == "no_evidence"


def test_acl_filter_excludes_restricted_documents(deps):
    state = ask(deps, MX)
    assert not any(p["doc_id"] == "OPS-PLAY-SYN-004" for p in state["passages"])
    for passage in state["passages"]:
        assert set(MX) & set(passage["acl"])


def test_model_outage_degrades_to_retrieval_only(deps):
    deps.faults.inject(FaultSpec("model", FaultMode.fail))
    state = ask(deps, MX)
    assert state["mode"] == "retrieval_only"
    assert state["fallback_reason"] in ("dependency_error", "circuit_open")
    assert state["limitation"]
    assert state["citations"] == [state["passages"][0]["chunk_id"]]


def test_ungrounded_draft_fails_verification_and_degrades(deps):
    class Liar:
        model_revision = "liar"
        prompt_revision = "x"

        def answer(self, question, passages):
            return {"text": "Submarine hydraulic kraken protocol applies.", "citations": [passages[0]["chunk_id"]], "model_revision": "liar", "prompt_revision": "x"}

    deps.answerer = Liar()
    state = ask(deps, MX)
    assert state["verification"]["passed"] is False
    assert state["mode"] == "retrieval_only"
    assert state["fallback_reason"] == "ungrounded_or_invalid"


def test_draft_citing_unretrieved_evidence_is_rejected(deps):
    class Wrong:
        model_revision = "wrong"
        prompt_revision = "x"

        def answer(self, question, passages):
            return {"text": "actuator inspection leakage", "citations": ["OPS-PLAY-SYN-004#000"], "model_revision": "wrong", "prompt_revision": "x"}

    deps.answerer = Wrong()
    state = ask(deps, MX)
    assert state["verification"]["citations_valid"] is False
    assert state["mode"] == "retrieval_only"


def test_retrieval_outage_with_no_cache_abstains(deps):
    deps.faults.inject(FaultSpec("vector_store", FaultMode.fail))
    state = ask(deps, MX)
    assert state["mode"] == "abstained"
    assert state["fallback_reason"] in ("dependency_error", "circuit_open")


def test_retrieval_outage_serves_cached_procedure_when_fresh(deps):
    warm = ask(deps, MX)
    assert warm["mode"] == "generated"
    deps.faults.inject(FaultSpec("vector_store", FaultMode.fail))
    state = ask(deps, MX)
    assert state["mode"] == "cached_procedure"
    assert state["citations"] == warm["citations"]
    assert "cached" in state["limitation"].lower()


def test_cached_procedure_is_never_served_to_an_unauthorised_scope(deps):
    ask(deps, MX)
    deps.faults.inject(FaultSpec("vector_store", FaultMode.fail))
    state = ask(deps, [], sub="partner")
    assert state["mode"] == "abstained"


def test_stale_cache_entry_is_refused(deps):
    ask(deps, MX)
    deps.store.age_cache(deps.settings.cache_max_staleness_seconds + 1)
    deps.faults.inject(FaultSpec("vector_store", FaultMode.fail))
    assert ask(deps, MX)["mode"] == "abstained"  # boundary: just past max staleness


def test_cache_entry_is_refused_when_evidence_was_superseded(deps):
    ask(deps, MX)
    active = deps.store.get_alias().active
    rows = deps.store.snapshots[active]["rows"]
    for row in rows:
        if row.chunk_id.startswith("MX-PROC-SYN-001"):
            row.checksum = "superseded-" + row.checksum[:8]
    deps.faults.inject(FaultSpec("vector_store", FaultMode.fail))
    assert ask(deps, MX)["mode"] == "abstained"


def test_cache_refused_when_acl_version_changed(deps):
    ask(deps, MX)
    deps.acl_version = "acl-2027-01-v2"
    deps.faults.inject(FaultSpec("vector_store", FaultMode.fail))
    assert ask(deps, MX)["mode"] == "abstained"


def test_cache_can_be_disabled_by_flag(deps):
    ask(deps, MX)
    deps.flags["cached_procedure_fallback_enabled"] = False
    deps.faults.inject(FaultSpec("vector_store", FaultMode.fail))
    assert ask(deps, MX)["mode"] == "abstained"


def test_question_key_is_case_and_whitespace_insensitive():
    a = approved_cache.question_key("  How do I  INSPECT?  ")
    b = approved_cache.question_key("how do i inspect?")
    assert a == b


def test_verification_groundedness_boundaries():
    assert verification_agent.groundedness("", ["anything"]) == 0.0
    assert verification_agent.groundedness("actuator leakage", ["actuator leakage"]) == 1.0
    assert verification_agent.groundedness("actuator leakage check", ["actuator only"]) == round(1 / 3, 3)


def test_freshness_is_unknown_without_a_manifest_timestamp():
    assert fallback_agent._freshness_seconds(None) is None
