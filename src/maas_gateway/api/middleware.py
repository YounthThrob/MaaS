"""Pure ASGI middleware for global 32-hex trace_id extraction, binding, and response echo."""

import re
from collections.abc import Iterable
from uuid import uuid4

import structlog
from starlette.types import ASGIApp, Message, Receive, Scope, Send

_TRACEPARENT_RE = re.compile(r"^00-([0-9a-fA-F]{32})-([0-9a-fA-F]{16})-[0-9a-fA-F]{2}$")
_HEX32_RE = re.compile(r"^[0-9a-fA-F]{32}$")
_ZERO_TRACE_ID = "0" * 32
_ZERO_SPAN_ID = "0" * 16
_TRACE_HEADER_BYTES = b"x-maas-trace-id"


def parse_traceparent(value: str | None) -> str | None:
    """Extract a valid lowercase 32-hex trace_id from a W3C traceparent header."""
    if not value:
        return None
    match = _TRACEPARENT_RE.match(value.strip())
    if not match:
        return None
    trace_id, span_id = match.group(1).lower(), match.group(2).lower()
    if trace_id == _ZERO_TRACE_ID or span_id == _ZERO_SPAN_ID:
        return None
    return trace_id


def parse_request_id(value: str | None) -> str | None:
    """Normalize a 32-hex or hyphenated UUID X-Request-Id to lowercase 32-hex."""
    if not value:
        return None
    candidate = value.strip().replace("-", "")
    if not _HEX32_RE.match(candidate):
        return None
    normalized = candidate.lower()
    if normalized == _ZERO_TRACE_ID:
        return None
    return normalized


def resolve_trace_id(
    *,
    traceparent: str | None = None,
    x_request_id: str | None = None,
) -> str:
    """Resolve trace_id preferring traceparent, then X-Request-Id, else generating a new one."""
    from_traceparent = parse_traceparent(traceparent)
    if from_traceparent is not None:
        return from_traceparent

    from_request_id = parse_request_id(x_request_id)
    if from_request_id is not None:
        return from_request_id

    return uuid4().hex


def _extract_header(headers: Iterable[tuple[bytes, bytes]], target: bytes) -> str | None:
    """Find the first matching HTTP header value decoded as latin-1."""
    for name, val in headers:
        if name.lower() == target:
            return val.decode("latin-1")
    return None


class TraceIdMiddleware:
    """Pure ASGI 3.0 middleware that binds trace_id to request state, logs, and response headers."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        raw_headers: Iterable[tuple[bytes, bytes]] = scope.get("headers", ())
        trace_id = resolve_trace_id(
            traceparent=_extract_header(raw_headers, b"traceparent"),
            x_request_id=_extract_header(raw_headers, b"x-request-id"),
        )

        state = scope.setdefault("state", {})
        state["trace_id"] = trace_id

        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(trace_id=trace_id)

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers: list[tuple[bytes, bytes]] = list(message.get("headers", ()))
                has_trace = any(k.lower() == _TRACE_HEADER_BYTES for k, _ in headers)
                if not has_trace:
                    headers.append((_TRACE_HEADER_BYTES, trace_id.encode("ascii")))
                    message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            structlog.contextvars.clear_contextvars()
