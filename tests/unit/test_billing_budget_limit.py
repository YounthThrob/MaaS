"""Unit tests for BudgetTracker and month bounds (BIL-03, GW-05)."""

from datetime import datetime, timezone
from decimal import Decimal

from maas_gateway.modules.billing.budget import (
    BudgetTracker,
    billing_period_for,
    month_bounds_utc,
)


def test_bil03_budget_tracker_decimal_precision_and_period_bounds() -> None:
    """BIL-03: BudgetTracker maintains exact Decimal spend and handles December rollover."""
    tracker = BudgetTracker()
    period = billing_period_for(datetime(2026, 12, 15, 10, 30, tzinfo=timezone.utc))
    assert period == "2026-12"

    start, end = month_bounds_utc(datetime(2026, 12, 15, 10, 30, tzinfo=timezone.utc))
    assert start == datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
    assert end == datetime(2027, 1, 1, 0, 0, tzinfo=timezone.utc)

    assert tracker.get_spend("cost_center", "cc_1", period) is None
    assert tracker.add_spend("cost_center", "cc_1", period, Decimal("0.10")) is None

    tracker.set_spend("cost_center", "cc_1", period, Decimal("99.95"))
    updated = tracker.add_spend("cost_center", "cc_1", period, Decimal("0.10"))
    assert updated == Decimal("100.05000000")
    assert tracker.get_spend("cost_center", "cc_1", period) == Decimal("100.05000000")
