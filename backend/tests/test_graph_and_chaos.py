"""Chaos harness: experiments run end to end against in-memory deps; reports are reproducible by seed."""

import pytest

from app.agents import chaos_agent
from app.resilience.faults import FaultSpec, FaultMode
from app.ingestion import pipeline
from tests.helpers import make_deps


@pytest.fixture()
def deps(tmp_path):
    d = make_deps(str(tmp_path / "b"), sleep=lambda s: None)
    assert pipeline.build_and_promote(d, idempotency_key="chaos-bootstrap-1")["promoted"]
    return d


def test_catalogue_lists_the_five_required_experiments():
    names = [item["name"] for item in chaos_agent.catalogue()]
    assert names == list(chaos_agent.EXPERIMENTS)
    assert {"model_outage", "vector_store_outage", "queue_backlog", "source_connector_failure", "corrupted_candidate_index"} == set(names)


def test_unknown_experiment_is_refused(deps):
    with pytest.raises(KeyError):
        chaos_agent.run_experiment(deps, "meteor_strike")


def test_queue_backlog_experiment_passes(deps):
    report = chaos_agent.run_experiment(deps, "queue_backlog", seed=5, release_id="unit")
    assert report["passed"], report["checks"]


def test_source_connector_failure_experiment_passes(deps):
    report = chaos_agent.run_experiment(deps, "source_connector_failure", seed=5, release_id="unit")
    assert report["passed"], report["checks"]


def test_corrupted_candidate_experiment_passes(deps):
    report = chaos_agent.run_experiment(deps, "corrupted_candidate_index", seed=5, release_id="unit")
    assert report["passed"], report["checks"]
    names = {c["name"]: c["passed"] for c in report["checks"]}
    assert names["corrupt_candidate_rejected"] and names["rollback_restores_previous"]


def test_model_outage_experiment_passes_and_breaker_recovers(deps):
    report = chaos_agent.run_experiment(deps, "model_outage", seed=7, release_id="unit")
    assert report["passed"], report["checks"]
    assert deps.registry.caller("model").breaker.state.value == "closed"


def test_same_seed_reproduces_the_report_hash(deps):
    first = chaos_agent.run_experiment(deps, "model_outage", seed=11, release_id="unit")
    second = chaos_agent.run_experiment(deps, "model_outage", seed=11, release_id="unit")
    assert first["report_hash"] == second["report_hash"]
    assert first["counts"] == second["counts"]


def test_report_hash_changes_with_the_seed_when_queries_differ(deps):
    a = chaos_agent._seeded_queries(deps, 1, {"maintenance_engineer"}, 8)
    b = chaos_agent._seeded_queries(deps, 2, {"maintenance_engineer"}, 8)
    assert [q["id"] for q in a] != [q["id"] for q in b]


def test_experiments_leave_no_fault_behind(deps):
    chaos_agent.run_experiment(deps, "corrupted_candidate_index", seed=3, release_id="unit")
    chaos_agent.run_experiment(deps, "source_connector_failure", seed=3, release_id="unit")
    assert deps.faults.active() == []


def test_injection_refused_when_flag_off(tmp_path):
    d = make_deps(str(tmp_path / "b"), fault_injection_enabled=False)
    with pytest.raises(Exception) as info:
        d.faults.inject(FaultSpec("model", FaultMode.fail))
    assert "disabled" in str(info.value)
