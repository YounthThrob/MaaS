"""Unit tests for the unified MaasError hierarchy and OpenAI error serialization."""

import pytest

from maas_gateway.core.errors import (
    AuthenticationError,
    BudgetExceededError,
    ConflictError,
    InternalServerError,
    InvalidRequestError,
    MaasError,
    NotFoundError,
    PermissionDeniedError,
    RateLimitError,
    UpstreamError,
    UpstreamTimeoutError,
    format_openai_error,
)


@pytest.mark.parametrize(
    ("exc_cls", "expected_status", "expected_type", "expected_code"),
    [
        (InvalidRequestError, 400, "invalid_request_error", "invalid_request"),
        (AuthenticationError, 401, "authentication_error", "invalid_api_key"),
        (BudgetExceededError, 402, "budget_exceeded_error", "budget_exceeded"),
        (PermissionDeniedError, 403, "permission_error", "permission_denied"),
        (NotFoundError, 404, "invalid_request_error", "not_found"),
        (ConflictError, 409, "invalid_request_error", "conflict"),
        (RateLimitError, 429, "rate_limit_error", "rate_limit_exceeded"),
        (InternalServerError, 500, "server_error", "internal_error"),
        (UpstreamError, 502, "upstream_error", "upstream_error"),
        (UpstreamTimeoutError, 504, "upstream_error", "upstream_timeout"),
    ],
)
def test_maas_error_subclasses_defaults(
    exc_cls: type[MaasError],
    expected_status: int,
    expected_type: str,
    expected_code: str,
) -> None:
    """Verify each MaasError subclass carries the expected HTTP status, type, and code."""
    err = exc_cls("Test error message")
    assert err.http_status == expected_status
    assert err.error_type == expected_type
    assert err.code == expected_code
    assert err.to_dict() == {
        "error": {
            "message": "Test error message",
            "type": expected_type,
            "param": None,
            "code": expected_code,
        }
    }


def test_rate_limit_error_sets_retry_after_header() -> None:
    """Verify RateLimitError attaches Retry-After header when retry_after is provided."""
    err = RateLimitError("Too many requests", retry_after=30)
    assert err.http_status == 429
    assert err.headers == {"Retry-After": "30"}


def test_maas_error_overrides_and_format_helper() -> None:
    """Verify MaasError supports custom code/param/headers and format helper matches schema."""
    err = PermissionDeniedError(
        "Model not allowed",
        code="model_not_allowed",
        param="model",
        headers={"X-Custom": "1"},
    )
    assert err.to_dict() == format_openai_error(
        message="Model not allowed",
        error_type="permission_error",
        code="model_not_allowed",
        param="model",
    )
    assert err.headers == {"X-Custom": "1"}
