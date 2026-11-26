"""In-memory monthly spend cache for zero-DB-overhead budget pre-checks (BIL-03, GW-05)."""

from datetime import datetime, timezone
from decimal import Decimal

from maas_gateway.modules.billing.schemas import COST_QUANT


def billing_period_for(dt: datetime) -> str:
    """Format a UTC timestamp as YYYY-MM billing period."""
    utc_dt = (
        dt.astimezone(timezone.utc) if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    )
    return utc_dt.strftime("%Y-%m")


def month_bounds_utc(dt: datetime) -> tuple[datetime, datetime]:
    """Return half-open [start, next_month_start) UTC bounds for dt's calendar month."""
    utc_dt = (
        dt.astimezone(timezone.utc) if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    )
    start = datetime(utc_dt.year, utc_dt.month, 1, tzinfo=timezone.utc)
    if utc_dt.month == 12:
        end = datetime(utc_dt.year + 1, 1, 1, tzinfo=timezone.utc)
    else:
        end = datetime(utc_dt.year, utc_dt.month + 1, 1, tzinfo=timezone.utc)
    return start, end


class BudgetTracker:
    """Tracks current billing period cumulative Decimal spend per (scope, target_id, period)."""

    def __init__(self) -> None:
        self._spend: dict[tuple[str, str, str], Decimal] = {}

    def get_spend(self, scope: str, target_id: str, period: str) -> Decimal | None:
        """Return cached Decimal spend for (scope, target_id, period) or None on miss."""
        return self._spend.get((scope, target_id, period))

    def set_spend(self, scope: str, target_id: str, period: str, amount: Decimal) -> Decimal:
        """Initialize or replace cached spend with exact Decimal precision."""
        normalized = amount.quantize(COST_QUANT)
        self._spend[(scope, target_id, period)] = normalized
        return normalized

    def add_spend(self, scope: str, target_id: str, period: str, delta: Decimal) -> Decimal | None:
        """Increment cached spend if initialized; returns updated Decimal or None on miss."""
        key = (scope, target_id, period)
        current = self._spend.get(key)
        if current is None:
            return None
        updated = (current + delta).quantize(COST_QUANT)
        self._spend[key] = updated
        return updated

    def reset(self) -> None:
        """Clear all cached spend entries."""
        self._spend.clear()
