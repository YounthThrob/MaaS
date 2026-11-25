"""Unit tests for healthcheck Settings validation and ModelHealthCheckResult DTO (REG-05)."""

from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from maas_gateway.core.config import Settings
from maas_gateway.modules.registry.schemas import HealthStatus, ModelHealthCheckResult


def test_reg05_healthcheck_settings_defaults_and_validation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """REG-05: healthcheck settings load defaults, support env overrides, and validate bounds."""
    defaults = Settings(_env_file=None)  # type: ignore[call-arg]
    assert defaults.healthcheck_enabled is True
    assert defaults.healthcheck_interval_seconds == 30.0
    assert defaults.healthcheck_timeout_seconds == 5.0
    assert defaults.healthcheck_failure_threshold == 3
    assert defaults.healthcheck_recovery_threshold == 1
    assert defaults.healthcheck_concurrency == 10

    monkeypatch.setenv("MAAS_HEALTHCHECK_ENABLED", "false")
    monkeypatch.setenv("MAAS_HEALTHCHECK_INTERVAL_SECONDS", "15.5")
    monkeypatch.setenv("MAAS_HEALTHCHECK_TIMEOUT_SECONDS", "2.5")
    monkeypatch.setenv("MAAS_HEALTHCHECK_FAILURE_THRESHOLD", "5")
    monkeypatch.setenv("MAAS_HEALTHCHECK_RECOVERY_THRESHOLD", "2")
    monkeypatch.setenv("MAAS_HEALTHCHECK_CONCURRENCY", "4")

    overridden = Settings(_env_file=None)  # type: ignore[call-arg]
    assert overridden.healthcheck_enabled is False
    assert overridden.healthcheck_interval_seconds == 15.5
    assert overridden.healthcheck_timeout_seconds == 2.5
    assert overridden.healthcheck_failure_threshold == 5
    assert overridden.healthcheck_recovery_threshold == 2
    assert overridden.healthcheck_concurrency == 4

    for kwargs in (
        {"healthcheck_interval_seconds": 0},
        {"healthcheck_timeout_seconds": -1.0},
        {"healthcheck_failure_threshold": 0},
        {"healthcheck_recovery_threshold": 0},
        {"healthcheck_concurrency": 0},
    ):
        with pytest.raises(ValidationError):
            Settings(_env_file=None, **kwargs)  # type: ignore[call-arg]


def test_reg05_model_healthcheck_result_is_immutable() -> None:
    """REG-05: ModelHealthCheckResult is frozen and serializes expected fields."""
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    result = ModelHealthCheckResult(
        model_id="qwen-14b-private",
        healthy=True,
        health_status=HealthStatus.ACTIVE,
        previous_status=HealthStatus.DEGRADED,
        latency_ms=12,
        checked_at=now,
        error=None,
    )
    assert result.model_dump() == {
        "model_id": "qwen-14b-private",
        "healthy": True,
        "health_status": HealthStatus.ACTIVE,
        "previous_status": HealthStatus.DEGRADED,
        "latency_ms": 12,
        "checked_at": now,
        "error": None,
    }
    with pytest.raises(ValidationError):
        result.healthy = False  # type: ignore[misc]
