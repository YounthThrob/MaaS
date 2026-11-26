"""Billing & Metering DTOs and pure-Decimal cost calculation (BIL-01, BIL-02)."""

from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal

from pydantic import BaseModel, ConfigDict, Field

COST_QUANT = Decimal("0.00000001")
_TOKENS_PER_MILLION = Decimal("1000000")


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
