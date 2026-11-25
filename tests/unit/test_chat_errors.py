"""Unit tests for chat proxy and upstream MaasError subclasses and config defaults."""

import pytest

from maas_gateway.core.config import Settings
from maas_gateway.core.errors import (
    MaasError,
    ModelNotAllowedError,
    ModelNotFoundError,
    ModelUnavailableError,
    StreamingNotSupportedError,
    UpstreamBadRequestError,
    UpstreamError,
    UpstreamTimeoutError,
)


@pytest.mark.parametrize(
    ("exc_cls", "status", "error_type", "code"),
    [
        (ModelNotFoundError, 404, "invalid_request_error", "model_not_found"),
        (ModelNotAllowedError, 403, "invalid_request_error", "model_not_allowed"),
        (ModelUnavailableError, 503, "api_error", "model_unavailable"),
        (StreamingNotSupportedError, 400, "invalid_request_error", "streaming_not_supported"),
        (UpstreamError, 502, "api_error", "upstream_error"),
        (UpstreamTimeoutError, 504, "api_error", "upstream_timeout"),
        (UpstreamBadRequestError, 400, "invalid_request_error", "upstream_bad_request"),
    ],
)
def test_chat_error_subclasses_contract(
    exc_cls: type[MaasError],
    status: int,
    error_type: str,
    code: str,
) -> None:
    """Verify chat proxy MaasError subclasses serialize to OpenAI error format."""
    err = exc_cls("Failure reason")
    assert err.http_status == status
    assert err.error_type == error_type
    assert err.code == code
    assert err.to_dict() == {
        "error": {
            "message": "Failure reason",
            "type": error_type,
            "param": None,
            "code": code,
        }
    }


def test_upstream_client_settings_defaults_and_env_override(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify MAAS_UPSTREAM_* config defaults and environment overrides."""
    defaults = Settings(_env_file=None)  # type: ignore[call-arg]
    assert defaults.upstream_connect_timeout == 5.0
    assert defaults.upstream_read_timeout == 60.0
    assert defaults.upstream_pool_timeout == 5.0
    assert defaults.upstream_max_connections == 200
    assert defaults.upstream_max_keepalive_connections == 50

    monkeypatch.setenv("MAAS_UPSTREAM_READ_TIMEOUT", "120.5")
    monkeypatch.setenv("MAAS_UPSTREAM_MAX_CONNECTIONS", "500")
    overridden = Settings(_env_file=None)  # type: ignore[call-arg]
    assert overridden.upstream_read_timeout == 120.5
    assert overridden.upstream_max_connections == 500
