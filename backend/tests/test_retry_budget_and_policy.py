"""Retry budget arithmetic and DependencyPolicy validation (normal, boundary and negative cases)."""

import json

import pytest
from pydantic import ValidationError

from app.resilience.policy import KNOWN_DEPENDENCIES, DependencyPolicy, FallbackMode, load_policies
from app.resilience.retry_budget import RetryBudget
from tests.helpers import FIXTURES


def valid(**overrides):
    base = dict(
        dependency="model", timeout_seconds=2.0, retry_limit=1, backoff_base_seconds=0.05,
        backoff_max_seconds=0.3, circuit_threshold=3, circuit_recovery_seconds=2.0,
        concurrency_limit=4, fallback_mode="retrieval_only",
    )
    base.update(overrides)
    return base


def test_budget_starts_at_floor_and_spends_one_token_per_retry():
    budget = RetryBudget(ratio=0.2, floor=3.0)
    assert [budget.try_withdraw() for _ in range(4)] == [True, True, True, False]


def test_budget_refills_by_ratio_and_respects_cap():
    budget = RetryBudget(ratio=0.5, floor=0.0, cap=1.0)
    for _ in range(10):
        budget.deposit()
    assert budget.tokens == 1.0  # boundary: capped


def test_budget_rejects_invalid_ratio():
    with pytest.raises(ValueError):
        RetryBudget(ratio=1.5)


def test_valid_policy_is_accepted():
    policy = DependencyPolicy(**valid())
    assert policy.fallback_mode is FallbackMode.retrieval_only


@pytest.mark.parametrize(
    "overrides",
    [
        {"timeout_seconds": 0},  # boundary: must be > 0
        {"timeout_seconds": 61},  # above the maximum
        {"retry_limit": -1},
        {"retry_limit": 6},
        {"circuit_threshold": 0},
        {"concurrency_limit": 0},
        {"backoff_base_seconds": 0.5, "backoff_max_seconds": 0.1},  # max below base
        {"fallback_mode": "guess"},  # not a known fallback
        {"dependency": ""},
    ],
)
def test_out_of_range_policies_are_refused(overrides):
    with pytest.raises((ValidationError, ValueError)):
        DependencyPolicy(**valid(**overrides))


def test_bootstrap_file_covers_every_known_dependency():
    policies = load_policies(FIXTURES / "dependency_policies.json")
    assert set(policies) == set(KNOWN_DEPENDENCIES)


def test_missing_dependency_in_bootstrap_is_an_error(tmp_path):
    raw = json.loads((FIXTURES / "dependency_policies.json").read_text())
    raw["policies"] = [p for p in raw["policies"] if p["dependency"] != "queue"]
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(raw))
    with pytest.raises(ValueError, match="queue"):
        load_policies(path)
