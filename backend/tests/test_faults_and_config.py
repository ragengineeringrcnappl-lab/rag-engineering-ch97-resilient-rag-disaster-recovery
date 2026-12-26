"""Fault injection is dev-only and off by default. Config refuses unsafe production combinations."""

import pytest

from app.resilience.faults import FaultInjectionDisabled, FaultInjector, FaultMode, FaultSpec, InjectedFault
from tests.helpers import make_settings


def test_injection_is_refused_when_flag_is_off():
    injector = FaultInjector(enabled=False)
    with pytest.raises(FaultInjectionDisabled):
        injector.inject(FaultSpec("model", FaultMode.fail))


def test_disabled_injector_never_fails_a_call():
    injector = FaultInjector(enabled=False)
    assert injector.apply("model") is None  # no hook fires when the flag is off


def test_fail_fault_raises_until_cleared():
    injector = FaultInjector(enabled=True, sleep=lambda s: None)
    injector.inject(FaultSpec("vector_store", FaultMode.fail))
    with pytest.raises(InjectedFault):
        injector.apply("vector_store")
    injector.clear("vector_store")
    assert injector.apply("vector_store") is None


def test_bounded_fault_expires_after_remaining_applications():
    injector = FaultInjector(enabled=True, sleep=lambda s: None)
    injector.inject(FaultSpec("index", FaultMode.corrupt, remaining=2))
    assert injector.apply("index") == "corrupt"
    assert injector.apply("index") == "corrupt"
    assert injector.apply("index") is None  # boundary: expired after two uses
    assert injector.applied["index"] == 2


def test_latency_fault_sleeps_the_configured_time():
    slept = []
    injector = FaultInjector(enabled=True, sleep=slept.append)
    injector.inject(FaultSpec("queue", FaultMode.latency, latency_ms=120))
    injector.apply("queue")
    assert slept == [0.12]


def test_unknown_target_and_zero_latency_are_refused():
    injector = FaultInjector(enabled=True)
    with pytest.raises(ValueError):
        injector.inject(FaultSpec("payments", FaultMode.fail))
    with pytest.raises(ValueError):
        injector.inject(FaultSpec("queue", FaultMode.latency, latency_ms=0))


def test_fault_injection_is_off_by_default(monkeypatch, tmp_path):
    from app.config import load_settings

    monkeypatch.delenv("FAULT_INJECTION_ENABLED", raising=False)
    monkeypatch.setenv("ENVIRONMENT", "development")
    assert load_settings().fault_injection_enabled is False


def test_production_refuses_fault_injection(tmp_path):
    with pytest.raises(RuntimeError, match="never be true in production"):
        make_settings(str(tmp_path), environment="production", fault_injection_enabled=True, identity_secret="x" * 40, service_secret="y" * 40, demo_identity_enabled=False).validate()


def test_production_refuses_default_secrets(tmp_path):
    with pytest.raises(RuntimeError):
        make_settings(str(tmp_path), environment="production", fault_injection_enabled=False, identity_secret="change-me", service_secret="y" * 40, demo_identity_enabled=False).validate()
