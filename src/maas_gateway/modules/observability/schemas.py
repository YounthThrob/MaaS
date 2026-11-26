"""Observability DTOs, latency computation helpers, and cursor codecs (OBS-02, OBS-03)."""

import base64
import binascii
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from maas_gateway.core.errors import InvalidRequestError


def compute_tpot_ms(
    *,
    total_llm_ms: float,
    ttft_ms: float,
    completion_tokens: int,
) -> float:
    """Compute TPOT (ms): (total_llm_ms - ttft_ms) / max(completion_tokens - 1, 1)."""
    gen_ms = max(0.0, total_llm_ms - ttft_ms)
    denom = max(completion_tokens - 1, 1)
    return round(gen_ms / denom, 3)


def encode_trace_cursor(created_at: datetime, trace_id: str) -> str:
    """Encode a keyset pagination cursor for request_traces rows."""
    utc_dt = (
        created_at.astimezone(timezone.utc)
        if created_at.tzinfo is not None
        else created_at.replace(tzinfo=timezone.utc)
    )
    return base64.urlsafe_b64encode(f"{utc_dt.isoformat()}|{trace_id}".encode()).decode("ascii")


def decode_trace_cursor(cursor: str) -> tuple[datetime, str]:
    """Decode and validate a Base64URL (created_at|trace_id) trace pagination cursor."""
    if not cursor or not cursor.strip():
        raise InvalidRequestError(
            "Invalid pagination cursor", code="invalid_cursor", param="cursor"
        )
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        decoded = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
        ts_str, trace_id = decoded.split("|", 1)
        parsed_dt = datetime.fromisoformat(ts_str)
    except (UnicodeEncodeError, UnicodeDecodeError, binascii.Error, ValueError) as exc:
        raise InvalidRequestError(
            "Invalid pagination cursor",
            code="invalid_cursor",
            param="cursor",
        ) from exc
    if not trace_id:
        raise InvalidRequestError(
            "Invalid pagination cursor", code="invalid_cursor", param="cursor"
        )
    utc_dt = (
        parsed_dt.replace(tzinfo=timezone.utc)
        if parsed_dt.tzinfo is None
        else parsed_dt.astimezone(timezone.utc)
    )
    return utc_dt, trace_id


class RequestTraceInput(BaseModel):
    """Input event enqueued asynchronously by ChatPipeline for request_traces persistence."""

    model_config = ConfigDict(frozen=True)

    trace_id: str = Field(min_length=1, max_length=64)
    tenant_id: str = Field(min_length=1, max_length=64)
    key_id: str = Field(min_length=1, max_length=64)
    requested_model: str = Field(min_length=1, max_length=128)
    selected_model: str | None = None
    route_reason: dict[str, Any] | None = None  # Any: structured RouteReason JSON
    fallback_used: bool = False
    fallback_attempts: list[dict[str, Any]] = Field(default_factory=list)  # Any: JSON attempts
    safety_events: list[dict[str, Any]] = Field(default_factory=list)  # Any: JSON safety events
    gateway_overhead_ms: float = Field(default=0.0, ge=0.0)
    ttft_ms: float | None = Field(default=None, ge=0.0)
    tpot_ms: float | None = Field(default=None, ge=0.0)
    total_latency_ms: float = Field(default=0.0, ge=0.0)
    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    status_code: int = 200
    error_type: str | None = None


class RequestTraceRecord(RequestTraceInput):
    """Persisted request_traces DTO returned by /admin/v1/traces endpoints."""

    created_at: datetime


class TraceListQuery(BaseModel):
    """Query parameters for GET /admin/v1/traces."""

    tenant_id: str | None = None
    selected_model: str | None = None
    status_code: int | None = None
    fallback_used: bool | None = None
    start_time: datetime | None = None
    end_time: datetime | None = None
    limit: int = Field(default=20, ge=1, le=100)
    cursor: str | None = None


class TraceListResponse(BaseModel):
    """Cursor-paginated list response for GET /admin/v1/traces."""

    model_config = ConfigDict(frozen=True)

    data: list[RequestTraceRecord]
    next_cursor: str | None = None
    has_more: bool


class StatsOverviewResponse(BaseModel):
    """Aggregated gateway observability overview for GET /admin/v1/stats/overview."""

    model_config = ConfigDict(frozen=True)

    total_requests: int = Field(ge=0)
    error_requests: int = Field(ge=0)
    error_rate: float = Field(ge=0.0, le=1.0)
    fallback_requests: int = Field(ge=0)
    fallback_rate: float = Field(ge=0.0, le=1.0)
    avg_gateway_overhead_ms: float = Field(ge=0.0)
    avg_ttft_ms: float | None = None
    avg_tpot_ms: float | None = None
    avg_total_latency_ms: float = Field(ge=0.0)
    total_prompt_tokens: int = Field(ge=0)
    total_completion_tokens: int = Field(ge=0)
