"""Unit tests for core infrastructure: Settings, Clock, and structlog logging."""

import json
from datetime import timezone

import pytest
import structlog

from maas_gateway.core.clock import SystemClock
from maas_gateway.core.config import Settings
from maas_gateway.core.logging import configure_logging, get_logger


def test_settings_defaults_and_secret_masking(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify Settings defaults and SecretStr masking against repr/str leakage."""
    for key in (
        "MAAS_ENV",
        "MAAS_HOST",
        "MAAS_PORT",
        "MAAS_LOG_LEVEL",
        "MAAS_DATABASE_URL",
        "MAAS_REDIS_URL",
        "MAAS_ADMIN_MASTER_TOKEN",
        "MAAS_KEY_HASH_SALT",
        "MAAS_MODELS_CONFIG",
    ):
        monkeypatch.delenv(key, raising=False)

    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.env == "dev"
    assert settings.port == 8080
    assert settings.database_url == "sqlite+aiosqlite:///./data/maas.db"
    assert settings.models_config == "config/models.yaml"
    assert "change-me" not in repr(settings)
    assert "change-me" not in str(settings.admin_master_token)
    assert "change-me" not in str(settings.key_hash_salt)
    assert settings.admin_master_token.get_secret_value() == "change-me"


def test_settings_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify MAAS_* environment variables override defaults."""
    monkeypatch.setenv("MAAS_ENV", "prod")
    monkeypatch.setenv("MAAS_PORT", "9090")
    monkeypatch.setenv("MAAS_ADMIN_MASTER_TOKEN", "super-secret-token")
    monkeypatch.setenv("MAAS_AUTH_CACHE_TTL_SECONDS", "120")
    monkeypatch.setenv("MAAS_AUTH_CACHE_MAX_SIZE", "5000")

    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.env == "prod"
    assert settings.port == 9090
    assert settings.auth_cache_ttl_seconds == 120
    assert settings.auth_cache_max_size == 5000
    assert settings.admin_master_token.get_secret_value() == "super-secret-token"
    assert "super-secret-token" not in repr(settings)


def test_system_clock_returns_utc_aware_datetime() -> None:
    """Verify SystemClock always returns timezone-aware UTC datetime."""
    now = SystemClock().now()
    assert now.tzinfo is timezone.utc


def test_structlog_json_and_contextvars_binding(capsys: pytest.CaptureFixture[str]) -> None:
    """Verify configure_logging outputs JSON with bound contextvars like trace_id."""
    configure_logging("INFO")
    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(trace_id="4bf92f3577b34da6a3ce929d0e0e4736")
    try:
        logger = get_logger("test.core")
        logger.info("bootstrap_check", component="core")
    finally:
        structlog.contextvars.clear_contextvars()

    captured = capsys.readouterr().out.strip().splitlines()
    assert captured
    payload = json.loads(captured[-1])
    assert payload["event"] == "bootstrap_check"
    assert payload["trace_id"] == "4bf92f3577b34da6a3ce929d0e0e4736"
    assert payload["component"] == "core"
    assert payload["level"] == "info"
    assert "timestamp" in payload
