"""Unit tests for RateLimitExceededError and rate limit Settings (GW-04)."""

import pytest
from pydantic import ValidationError

from maas_gateway.core.config import Settings
from maas_gateway.core.errors import RateLimitExceededError


def test_gw04_rate_limit_exceeded_error_format_and_retry_after_floor() -> None:
    """GW-04: RateLimitExceededError outputs 429 OpenAI error with Retry-After >= 1."""
    err = RateLimitExceededError("RPM limit exceeded", retry_after=15)
    assert err.http_status == 429
    assert err.error_type == "rate_limit_error"
    assert err.code == "rate_limit_exceeded"
    assert err.headers == {"Retry-After": "15"}
    assert err.to_dict() == {
        "error": {
            "message": "RPM limit exceeded",
            "type": "rate_limit_error",
            "param": None,
            "code": "rate_limit_exceeded",
        }
    }

    floored = RateLimitExceededError(retry_after=0)
    assert floored.retry_after == 1
    assert floored.headers == {"Retry-After": "1"}


def test_gw04_rate_limit_settings_defaults_override_and_invalid_backend(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GW-04: Verify MAAS_RATE_LIMIT_* defaults, env overrides, and invalid backend rejection."""
    defaults = Settings(_env_file=None)  # type: ignore[call-arg]
    assert defaults.rate_limit_backend == "memory"
    assert defaults.rate_limit_window_seconds == 60
    assert defaults.default_rpm_limit is None
    assert defaults.default_tpm_limit is None

    monkeypatch.setenv("MAAS_RATE_LIMIT_WINDOW_SECONDS", "30")
    monkeypatch.setenv("MAAS_DEFAULT_RPM_LIMIT", "120")
    monkeypatch.setenv("MAAS_DEFAULT_TPM_LIMIT", "50000")
    overridden = Settings(_env_file=None)  # type: ignore[call-arg]
    assert overridden.rate_limit_window_seconds == 30
    assert overridden.default_rpm_limit == 120
    assert overridden.default_tpm_limit == 50000

    monkeypatch.setenv("MAAS_RATE_LIMIT_BACKEND", "unsupported_backend")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)  # type: ignore[call-arg]
