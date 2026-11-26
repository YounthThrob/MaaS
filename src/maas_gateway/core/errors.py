"""Unified MaaS error hierarchy and OpenAI-compatible exception handlers."""

from collections.abc import Mapping, Sequence
from typing import Any
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from maas_gateway.core.logging import get_logger

TRACE_ID_HEADER = "X-Maas-Trace-Id"


def format_openai_error(
    *,
    message: str,
    error_type: str,
    code: str,
    param: str | None = None,
) -> dict[str, dict[str, str | None]]:
    """Serialize an error into the standard OpenAI error response envelope."""
    return {
        "error": {
            "message": message,
            "type": error_type,
            "param": param,
            "code": code,
        }
    }


class MaasError(Exception):
    """Base application error mapped directly to an OpenAI-compatible HTTP response."""

    http_status: int = 500
    error_type: str = "server_error"
    code: str = "internal_error"

    def __init__(
        self,
        message: str,
        *,
        http_status: int | None = None,
        error_type: str | None = None,
        code: str | None = None,
        param: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if http_status is not None:
            self.http_status = http_status
        if error_type is not None:
            self.error_type = error_type
        if code is not None:
            self.code = code
        self.param = param
        self.headers = dict(headers) if headers else None

    def to_dict(self) -> dict[str, dict[str, str | None]]:
        """Serialize this exception into OpenAI error format."""
        return format_openai_error(
            message=self.message,
            error_type=self.error_type,
            code=self.code,
            param=self.param,
        )

    def to_openai_error_payload(self) -> dict[str, dict[str, str | None]]:
        """Return OpenAI error response payload dict (alias of to_dict)."""
        return self.to_dict()


class InvalidRequestError(MaasError):
    """HTTP 400 invalid request error."""

    http_status = 400
    error_type = "invalid_request_error"
    code = "invalid_request"


class AuthenticationError(MaasError):
    """HTTP 401 authentication failure."""

    http_status = 401
    error_type = "authentication_error"
    code = "invalid_api_key"


class BudgetExceededError(MaasError):
    """HTTP 402 budget or quota exceeded."""

    http_status = 402
    error_type = "budget_exceeded_error"
    code = "budget_exceeded"


class PermissionDeniedError(MaasError):
    """HTTP 403 permission or tenant isolation violation."""

    http_status = 403
    error_type = "permission_error"
    code = "permission_denied"


class NotFoundError(MaasError):
    """HTTP 404 resource not found."""

    http_status = 404
    error_type = "invalid_request_error"
    code = "not_found"


class ConflictError(MaasError):
    """HTTP 409 resource state or uniqueness conflict."""

    http_status = 409
    error_type = "invalid_request_error"
    code = "conflict"


class RateLimitError(MaasError):
    """HTTP 429 rate limit exceeded."""

    http_status = 429
    error_type = "rate_limit_error"
    code = "rate_limit_exceeded"

    def __init__(
        self,
        message: str = "Rate limit exceeded",
        *,
        code: str | None = None,
        retry_after: int | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        merged_headers = dict(headers) if headers else {}
        if retry_after is not None:
            merged_headers["Retry-After"] = str(max(1, retry_after))
        super().__init__(
            message,
            code=code,
            headers=merged_headers or None,
        )


class RateLimitExceededError(RateLimitError):
    """HTTP 429 virtual key RPM/TPM rate limit exceeded with mandatory Retry-After header."""

    def __init__(
        self,
        message: str = "Rate limit exceeded",
        *,
        retry_after: int = 1,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.retry_after = max(1, retry_after)
        super().__init__(message, retry_after=self.retry_after, headers=headers)


class InternalServerError(MaasError):
    """HTTP 500 internal server error."""

    http_status = 500
    error_type = "server_error"
    code = "internal_error"


class UpstreamError(MaasError):
    """HTTP 502 upstream inference error."""

    http_status = 502
    error_type = "api_error"
    code = "upstream_error"


class UpstreamTimeoutError(MaasError):
    """HTTP 504 upstream inference timeout."""

    http_status = 504
    error_type = "api_error"
    code = "upstream_timeout"


class ModelNotFoundError(NotFoundError):
    """HTTP 404 requested model is not registered."""

    code = "model_not_found"


class ModelNotAllowedError(MaasError):
    """HTTP 403 virtual key is not authorized for the requested model."""

    http_status = 403
    error_type = "invalid_request_error"
    code = "model_not_allowed"


class ModelUnavailableError(MaasError):
    """HTTP 503 requested model is disabled or unavailable."""

    http_status = 503
    error_type = "api_error"
    code = "model_unavailable"


class StreamingNotSupportedError(InvalidRequestError):
    """HTTP 400 streaming requested before SSE proxy support is enabled."""

    code = "streaming_not_supported"


class ToolsNotSupportedError(InvalidRequestError):
    """HTTP 400 tools requested against a model that does not support tool_calling."""

    code = "tools_not_supported"


class ResponseFormatNotSupportedError(InvalidRequestError):
    """HTTP 400 structured output response_format requested on a model without json_schema."""

    code = "response_format_not_supported"


class InvalidStructuredOutputError(UpstreamError):
    """HTTP 502 upstream returned invalid JSON for a structured output request."""

    code = "invalid_structured_output"


class InvalidRouteHeaderError(InvalidRequestError):
    """HTTP 400 invalid X-Maas-Scene / X-Maas-SLA / X-Maas-Compliance header value."""

    code = "invalid_route_header"


class ComplianceViolationError(PermissionDeniedError):
    """HTTP 403 target model does not satisfy required data compliance level."""

    code = "compliance_violation"


class NoAvailableModelError(ModelUnavailableError):
    """HTTP 503 no registered model satisfies routing hard filters."""

    code = "no_available_model"


class UpstreamBadRequestError(InvalidRequestError):
    """HTTP 400 upstream rejected request parameters."""

    code = "upstream_bad_request"


class SafetyViolationError(InvalidRequestError):
    """HTTP 400 request or response blocked by safety guardrails (SAF-01~05)."""

    code = "safety_policy_violation"


def _build_error_headers(
    request: Request,
    extra_headers: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Ensure X-Maas-Trace-Id is always present on error responses."""
    headers = dict(extra_headers) if extra_headers else {}
    trace_id = getattr(request.state, "trace_id", None)
    if not isinstance(trace_id, str) or not trace_id:
        trace_id = uuid4().hex
        request.state.trace_id = trace_id
    headers[TRACE_ID_HEADER] = trace_id
    return headers


def _extract_validation_param_and_message(
    errors: Sequence[Any],  # Any: FastAPI RequestValidationError.errors() returns untyped dicts
) -> tuple[str | None, str]:
    """Extract the first offending parameter name and a concise English message."""
    if not errors:
        return None, "Invalid request parameters"

    first = errors[0]
    loc = first.get("loc", ()) if isinstance(first, Mapping) else ()
    filtered_loc = [
        str(part) for part in loc if str(part) not in {"body", "query", "path", "header"}
    ]
    param = ".".join(filtered_loc) if filtered_loc else None

    raw_msg = first.get("msg", "Invalid request parameters") if isinstance(first, Mapping) else ""
    msg_text = str(raw_msg) if raw_msg else "Invalid request parameters"
    message = f"Invalid value for '{param}': {msg_text}" if param else msg_text
    return param, message


def register_exception_handlers(app: FastAPI) -> None:
    """Register global OpenAI-compatible exception handlers on the FastAPI app."""
    logger = get_logger("maas_gateway.errors")

    async def handle_maas_error(request: Request, exc: Exception) -> JSONResponse:
        assert isinstance(exc, MaasError)  # noqa: S101
        return JSONResponse(
            status_code=exc.http_status,
            content=exc.to_dict(),
            headers=_build_error_headers(request, exc.headers),
        )

    async def handle_validation_error(request: Request, exc: Exception) -> JSONResponse:
        assert isinstance(exc, RequestValidationError)  # noqa: S101
        param, message = _extract_validation_param_and_message(exc.errors())
        return JSONResponse(
            status_code=400,
            content=format_openai_error(
                message=message,
                error_type="invalid_request_error",
                code="invalid_request",
                param=param,
            ),
            headers=_build_error_headers(request),
        )

    async def handle_http_exception(request: Request, exc: Exception) -> JSONResponse:
        assert isinstance(exc, StarletteHTTPException)  # noqa: S101
        status = exc.status_code
        if status == 404:
            error_type = "invalid_request_error"
            code = "not_found"
            message = "Resource not found"
        elif status == 405:
            error_type = "invalid_request_error"
            code = "method_not_allowed"
            message = "Method not allowed"
        elif 400 <= status < 500:
            error_type = "invalid_request_error"
            code = "invalid_request"
            message = str(exc.detail) if exc.detail else "Invalid request"
        else:
            error_type = "server_error"
            code = "internal_error"
            message = "Internal server error"

        return JSONResponse(
            status_code=status,
            content=format_openai_error(
                message=message,
                error_type=error_type,
                code=code,
                param=None,
            ),
            headers=_build_error_headers(request, exc.headers),
        )

    async def handle_unexpected_exception(request: Request, exc: Exception) -> JSONResponse:
        headers = _build_error_headers(request)
        logger.error(
            "unhandled_exception",
            trace_id=headers[TRACE_ID_HEADER],
            path=request.url.path,
            method=request.method,
            exc_type=type(exc).__name__,
        )
        return JSONResponse(
            status_code=500,
            content=format_openai_error(
                message="Internal server error",
                error_type="server_error",
                code="internal_error",
                param=None,
            ),
            headers=headers,
        )

    app.add_exception_handler(MaasError, handle_maas_error)
    app.add_exception_handler(RequestValidationError, handle_validation_error)
    app.add_exception_handler(StarletteHTTPException, handle_http_exception)
    app.add_exception_handler(Exception, handle_unexpected_exception)
