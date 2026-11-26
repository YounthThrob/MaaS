"""Billing & Metering DTOs and pure-Decimal cost calculation (BIL-01, BIL-02)."""

import base64
import binascii
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_serializer

from maas_gateway.core.errors import InvalidRequestError

COST_QUANT = Decimal("0.00000001")
_TOKENS_PER_MILLION = Decimal("1000000")
BillingGroupBy = Literal["tenant", "cost_center", "model"]


@dataclass(frozen=True)
class TokenCostBreakdown:
    """Exact Decimal cost breakdown (8 decimal places, never float)."""

    input_cost: Decimal
    output_cost: Decimal
    total_cost: Decimal


def calculate_token_cost(
    *,
    prompt_tokens: int,
    completion_tokens: int,
    input_price_per_1m: Decimal,
    output_price_per_1m: Decimal,
) -> TokenCostBreakdown:
    """Compute exact Decimal input/output/total cost using 1M-token pricing."""
    p_tokens = max(0, prompt_tokens)
    c_tokens = max(0, completion_tokens)
    input_cost = ((Decimal(p_tokens) * input_price_per_1m) / _TOKENS_PER_MILLION).quantize(
        COST_QUANT, rounding=ROUND_HALF_UP
    )
    output_cost = ((Decimal(c_tokens) * output_price_per_1m) / _TOKENS_PER_MILLION).quantize(
        COST_QUANT, rounding=ROUND_HALF_UP
    )
    total_cost = (input_cost + output_cost).quantize(COST_QUANT, rounding=ROUND_HALF_UP)
    return TokenCostBreakdown(
        input_cost=input_cost,
        output_cost=output_cost,
        total_cost=total_cost,
    )


class UsageRecordInput(BaseModel):
    """Input event enqueued by ChatPipeline upon request completion."""

    model_config = ConfigDict(frozen=True)

    trace_id: str = Field(min_length=1, max_length=64)
    tenant_id: str = Field(min_length=1, max_length=64)
    cost_center_id: str = Field(min_length=1, max_length=64)
    key_id: str = Field(min_length=1, max_length=64)
    model_id: str = Field(min_length=1, max_length=128)
    prompt_tokens: int = Field(ge=0)
    completion_tokens: int = Field(ge=0)
    input_price_per_1m: Decimal = Field(ge=Decimal("0"))
    output_price_per_1m: Decimal = Field(ge=Decimal("0"))
    currency: str = Field(default="CNY", min_length=1, max_length=8)
    is_estimated: bool = False
    cost_center_monthly_budget: Decimal | None = None
    cost_center_alert_thresholds: tuple[int, ...] = ()


class BudgetAlertEntry(BaseModel):
    """Persisted budget_alerts delivery record DTO."""

    model_config = ConfigDict(frozen=True)

    id: str
    cost_center_id: str
    billing_period: str
    threshold_pct: int
    spend_snapshot: Decimal
    delivery_status: str
    sent_at: datetime


class UsageLedgerEntry(BaseModel):
    """Persisted usage_ledger record DTO."""

    model_config = ConfigDict(frozen=True)

    id: str
    trace_id: str
    tenant_id: str
    cost_center_id: str
    key_id: str
    model_id: str
    prompt_tokens: int = Field(ge=0)
    completion_tokens: int = Field(ge=0)
    total_tokens: int = Field(ge=0)
    input_cost: Decimal
    output_cost: Decimal
    total_cost: Decimal
    currency: str = "CNY"
    is_estimated: bool = False
    created_at: datetime


def encode_ledger_cursor(created_at: datetime, ledger_id: str) -> str:
    """Encode a keyset pagination cursor for usage_ledger rows."""
    utc_dt = (
        created_at.astimezone(timezone.utc)
        if created_at.tzinfo is not None
        else created_at.replace(tzinfo=timezone.utc)
    )
    raw = f"{utc_dt.isoformat()}|{ledger_id}".encode()
    return base64.urlsafe_b64encode(raw).decode("ascii")


def decode_ledger_cursor(cursor: str) -> tuple[datetime, str]:
    """Decode and validate a Base64URL (created_at|id) billing ledger cursor."""
    if not cursor or not cursor.strip():
        raise InvalidRequestError(
            "Invalid pagination cursor",
            code="invalid_cursor",
            param="cursor",
        )
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        decoded = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
        ts_str, ledger_id = decoded.split("|", 1)
        parsed_dt = datetime.fromisoformat(ts_str)
    except (UnicodeEncodeError, UnicodeDecodeError, binascii.Error, ValueError) as exc:
        raise InvalidRequestError(
            "Invalid pagination cursor",
            code="invalid_cursor",
            param="cursor",
        ) from exc
    if not ledger_id:
        raise InvalidRequestError(
            "Invalid pagination cursor",
            code="invalid_cursor",
            param="cursor",
        )
    utc_dt = (
        parsed_dt.replace(tzinfo=timezone.utc)
        if parsed_dt.tzinfo is None
        else parsed_dt.astimezone(timezone.utc)
    )
    return utc_dt, ledger_id


class BillingFilterQuery(BaseModel):
    """Shared filter query parameters for /admin/v1/billing/* endpoints."""

    start_time: datetime | None = None
    end_time: datetime | None = None
    tenant_id: str | None = None
    cost_center_id: str | None = None
    model_id: str | None = None


class BillingSummaryQuery(BillingFilterQuery):
    """Query parameters for GET /admin/v1/billing/summary."""

    group_by: BillingGroupBy = "model"


class BillingLedgerQuery(BillingFilterQuery):
    """Query parameters for GET /admin/v1/billing/ledger."""

    limit: int = Field(default=20, ge=1, le=100)
    cursor: str | None = None


class BillingSummaryItem(BaseModel):
    """Single aggregated billing summary row."""

    model_config = ConfigDict(frozen=True)

    group_key: str
    currency: str
    request_count: int = Field(ge=0)
    prompt_tokens: int = Field(ge=0)
    completion_tokens: int = Field(ge=0)
    total_tokens: int = Field(ge=0)
    total_cost: Decimal

    @field_serializer("total_cost")
    def _serialize_cost(self, value: Decimal) -> str:
        return format(value.quantize(COST_QUANT), "f")


class BillingSummaryResponse(BaseModel):
    """Response envelope for GET /admin/v1/billing/summary."""

    model_config = ConfigDict(frozen=True)

    group_by: BillingGroupBy
    data: list[BillingSummaryItem]


class BillingLedgerItemResponse(BaseModel):
    """Serialized usage_ledger row for API listing and JSON export."""

    model_config = ConfigDict(frozen=True)

    id: str
    trace_id: str
    tenant_id: str
    cost_center_id: str
    key_id: str
    model_id: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    input_cost: Decimal
    output_cost: Decimal
    total_cost: Decimal
    currency: str
    is_estimated: bool
    created_at: datetime

    @field_serializer("input_cost", "output_cost", "total_cost")
    def _serialize_cost(self, value: Decimal) -> str:
        return format(value.quantize(COST_QUANT), "f")

    @classmethod
    def from_entry(cls, entry: UsageLedgerEntry) -> "BillingLedgerItemResponse":
        """Convert UsageLedgerEntry into serialized response DTO."""
        return cls(**entry.model_dump())


class BillingLedgerListResponse(BaseModel):
    """Cursor-paginated response envelope for GET /admin/v1/billing/ledger."""

    model_config = ConfigDict(frozen=True)

    data: list[BillingLedgerItemResponse]
    next_cursor: str | None = None
    has_more: bool
