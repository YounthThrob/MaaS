"""Asynchronous bypass BillingService for token metering and usage_ledger persistence."""

import asyncio
import contextlib
import csv
import io
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from maas_gateway.core.clock import Clock
from maas_gateway.core.errors import BudgetExceededError
from maas_gateway.core.logging import get_logger
from maas_gateway.modules.billing.alerts import BudgetAlertNotifier, BudgetAlertPayload
from maas_gateway.modules.billing.budget import (
    BudgetTracker,
    billing_period_for,
    month_bounds_utc,
)
from maas_gateway.modules.billing.repository import BillingRepository
from maas_gateway.modules.billing.schemas import (
    COST_QUANT,
    BillingFilterQuery,
    BillingLedgerItemResponse,
    BillingLedgerListResponse,
    BillingLedgerQuery,
    BillingSummaryQuery,
    BillingSummaryResponse,
    BudgetAlertEntry,
    UsageLedgerEntry,
    UsageRecordInput,
    calculate_token_cost,
    decode_ledger_cursor,
    encode_ledger_cursor,
)
from maas_gateway.modules.gateway import AuthContext

_DEFAULT_QUEUE_SIZE = 10000
_DEFAULT_ALERT_THRESHOLDS: tuple[int, ...] = (80, 95, 100)


@dataclass(frozen=True)
class _QueuedBillingEvent:
    entry: UsageLedgerEntry
    cost_center_monthly_budget: Decimal | None = None
    cost_center_alert_thresholds: tuple[int, ...] = ()


class BillingService:
    """Public entrypoint for Billing & Metering with non-blocking async bypass writes."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        clock: Clock,
        *,
        max_queue_size: int = _DEFAULT_QUEUE_SIZE,
        alert_notifier: BudgetAlertNotifier | None = None,
        alert_thresholds: Sequence[int] | None = None,
    ) -> None:
        self._repo = BillingRepository(session_factory)
        self._clock = clock
        self._budget_tracker = BudgetTracker()
        self._alert_notifier = alert_notifier
        self._alert_thresholds: tuple[int, ...] = (
            tuple(sorted({t for t in alert_thresholds if t > 0}))
            if alert_thresholds is not None
            else _DEFAULT_ALERT_THRESHOLDS
        )
        self._queue: asyncio.Queue[_QueuedBillingEvent] = asyncio.Queue(
            maxsize=max(1, max_queue_size)
        )
        self._worker_task: asyncio.Task[None] | None = None
        self._logger = get_logger("maas_gateway.billing")

    def build_ledger_entry(self, record: UsageRecordInput) -> UsageLedgerEntry:
        """Compute exact Decimal costs and build an immutable UsageLedgerEntry."""
        costs = calculate_token_cost(
            prompt_tokens=record.prompt_tokens,
            completion_tokens=record.completion_tokens,
            input_price_per_1m=record.input_price_per_1m,
            output_price_per_1m=record.output_price_per_1m,
        )
        return UsageLedgerEntry(
            id=f"led_{uuid4().hex}",
            trace_id=record.trace_id,
            tenant_id=record.tenant_id,
            cost_center_id=record.cost_center_id,
            key_id=record.key_id,
            model_id=record.model_id,
            prompt_tokens=record.prompt_tokens,
            completion_tokens=record.completion_tokens,
            total_tokens=record.prompt_tokens + record.completion_tokens,
            input_cost=costs.input_cost,
            output_cost=costs.output_cost,
            total_cost=costs.total_cost,
            currency=record.currency,
            is_estimated=record.is_estimated,
            created_at=self._clock.now(),
        )

    def enqueue_usage(self, record: UsageRecordInput) -> UsageLedgerEntry | None:
        """Non-blocking enqueue of a usage event; never raises to protect the main request."""
        try:
            entry = self.build_ledger_entry(record)
            period = billing_period_for(entry.created_at)
            self._budget_tracker.add_spend(
                "cost_center", entry.cost_center_id, period, entry.total_cost
            )
            self._budget_tracker.add_spend("key", entry.key_id, period, entry.total_cost)
            self._queue.put_nowait(
                _QueuedBillingEvent(
                    entry=entry,
                    cost_center_monthly_budget=record.cost_center_monthly_budget,
                    cost_center_alert_thresholds=record.cost_center_alert_thresholds,
                )
            )
            return entry
        except asyncio.QueueFull:
            self._logger.error(
                "billing_queue_full",
                trace_id=record.trace_id,
                tenant_id=record.tenant_id,
                model_id=record.model_id,
            )
            return None
        except Exception as exc:  # noqa: BLE001
            self._logger.error(
                "billing_enqueue_failed",
                trace_id=record.trace_id,
                tenant_id=record.tenant_id,
                exc_type=type(exc).__name__,
            )
            return None

    async def _evaluate_and_send_alerts(self, event: _QueuedBillingEvent) -> None:
        monthly_budget = event.cost_center_monthly_budget
        if monthly_budget is None or monthly_budget <= Decimal("0"):
            return

        entry = event.entry
        period = billing_period_for(entry.created_at)
        start, end = month_bounds_utc(entry.created_at)
        spend = await self._repo.sum_spend_for_cost_center(
            entry.cost_center_id,
            start=start,
            end=end,
        )
        self._budget_tracker.set_spend("cost_center", entry.cost_center_id, period, spend)

        pct = (spend * Decimal("100")) / monthly_budget
        thresholds = sorted(
            {
                t
                for t in (*self._alert_thresholds, *event.cost_center_alert_thresholds, 100)
                if t > 0
            }
        )
        for threshold in thresholds:
            if pct < Decimal(threshold):
                continue
            alert_id = f"alt_{uuid4().hex}"
            sent_at = self._clock.now()
            initial_status = "pending" if self._alert_notifier is not None else "skipped"
            inserted = await self._repo.try_insert_alert(
                BudgetAlertEntry(
                    id=alert_id,
                    cost_center_id=entry.cost_center_id,
                    billing_period=period,
                    threshold_pct=threshold,
                    spend_snapshot=spend.quantize(COST_QUANT),
                    delivery_status=initial_status,
                    sent_at=sent_at,
                )
            )
            if not inserted or self._alert_notifier is None:
                continue

            payload = BudgetAlertPayload(
                alert_id=alert_id,
                tenant_id=entry.tenant_id,
                cost_center_id=entry.cost_center_id,
                billing_period=period,
                threshold_pct=threshold,
                monthly_budget=format(monthly_budget.quantize(COST_QUANT), "f"),
                spend_snapshot=format(spend.quantize(COST_QUANT), "f"),
                currency=entry.currency,
                sent_at=sent_at.isoformat(),
            )
            try:
                ok = await self._alert_notifier.send(payload)
                status = "sent" if ok else "failed"
            except Exception as exc:  # noqa: BLE001
                self._logger.error(
                    "budget_alert_delivery_exception",
                    alert_id=alert_id,
                    cost_center_id=entry.cost_center_id,
                    threshold_pct=threshold,
                    exc_type=type(exc).__name__,
                )
                status = "failed"
            await self._repo.update_alert_status(alert_id, status)

    async def _persist_event(self, event: _QueuedBillingEvent) -> None:
        try:
            await self._repo.insert_ledger(event.entry)
            await self._evaluate_and_send_alerts(event)
        except Exception as exc:  # noqa: BLE001
            self._logger.error(
                "billing_ledger_write_failed",
                ledger_id=event.entry.id,
                trace_id=event.entry.trace_id,
                tenant_id=event.entry.tenant_id,
                exc_type=type(exc).__name__,
            )

    async def _worker_loop(self) -> None:
        while True:
            event = await self._queue.get()
            try:
                await self._persist_event(event)
            finally:
                self._queue.task_done()

    def start(self) -> None:
        """Start the background billing persistence worker task."""
        if self._worker_task is not None and not self._worker_task.done():
            return
        self._worker_task = asyncio.create_task(self._worker_loop(), name="maas-billing-worker")

    async def flush(self) -> None:
        """Wait until all currently queued billing events have been processed."""
        if self._worker_task is None or self._worker_task.done():
            while not self._queue.empty():
                event = self._queue.get_nowait()
                try:
                    await self._persist_event(event)
                finally:
                    self._queue.task_done()
            return
        await self._queue.join()

    async def stop(self) -> None:
        """Drain queued billing events and gracefully cancel the background worker."""
        await self.flush()
        if self._worker_task is not None:
            self._worker_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._worker_task
            self._worker_task = None

    async def _get_or_load_spend(self, scope: str, target_id: str) -> Decimal:
        now = self._clock.now()
        period = billing_period_for(now)
        cached = self._budget_tracker.get_spend(scope, target_id, period)
        if cached is not None:
            return cached
        start, end = month_bounds_utc(now)
        if scope == "cost_center":
            total = await self._repo.sum_spend_for_cost_center(target_id, start=start, end=end)
        else:
            total = await self._repo.sum_spend_for_key(target_id, start=start, end=end)
        return self._budget_tracker.set_spend(scope, target_id, period, total)

    async def check_budget(self, auth: AuthContext) -> None:
        """Enforce cost center and virtual key hard budget limits (HTTP 402 on >= 100%)."""
        if (
            auth.cost_center_monthly_budget is not None
            and auth.cost_center_limit_action == "hard_limit"
        ):
            cc_spend = await self._get_or_load_spend("cost_center", auth.cost_center_id)
            if cc_spend >= auth.cost_center_monthly_budget:
                raise BudgetExceededError(
                    "Cost center monthly budget exceeded",
                    code="budget_exceeded",
                )

        if auth.key_budget is not None and auth.key_budget_action == "hard_limit":
            key_spend = await self._get_or_load_spend("key", auth.key_id)
            if key_spend >= auth.key_budget:
                raise BudgetExceededError(
                    "Virtual key budget exceeded",
                    code="budget_exceeded",
                )

    async def list_tenant_ledger(self, tenant_id: str) -> list[UsageLedgerEntry]:
        """Return persisted usage ledger entries for a tenant."""
        return await self._repo.list_by_tenant(tenant_id)

    async def list_cost_center_alerts(self, cost_center_id: str) -> list[BudgetAlertEntry]:
        """Return persisted budget alert records for a cost center."""
        return await self._repo.list_alerts_for_cost_center(cost_center_id)

    async def get_summary(self, query: BillingSummaryQuery) -> BillingSummaryResponse:
        """Aggregate token usage and Decimal cost by tenant, cost_center, or model (BIL-04)."""
        items = await self._repo.aggregate_summary(query)
        return BillingSummaryResponse(group_by=query.group_by, data=items)

    async def list_ledger(self, query: BillingLedgerQuery) -> BillingLedgerListResponse:
        """Return cursor-paginated usage_ledger rows matching filters (BIL-04)."""
        decoded = decode_ledger_cursor(query.cursor) if query.cursor is not None else None
        entries, has_more = await self._repo.list_ledger_paginated(query, cursor=decoded)
        next_cursor = (
            encode_ledger_cursor(entries[-1].created_at, entries[-1].id)
            if has_more and entries
            else None
        )
        return BillingLedgerListResponse(
            data=[BillingLedgerItemResponse.from_entry(e) for e in entries],
            next_cursor=next_cursor,
            has_more=has_more,
        )

    async def export_json(self, query: BillingFilterQuery) -> list[BillingLedgerItemResponse]:
        """Return filtered ledger records serialized for JSON export (BIL-04)."""
        entries = await self._repo.list_ledger_for_export(query)
        return [BillingLedgerItemResponse.from_entry(e) for e in entries]

    async def export_csv(self, query: BillingFilterQuery) -> str:
        """Render filtered ledger records as RFC 4180 UTF-8 CSV with header row (BIL-04)."""
        entries = await self._repo.list_ledger_for_export(query)
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "id",
                "trace_id",
                "tenant_id",
                "cost_center_id",
                "key_id",
                "model_id",
                "prompt_tokens",
                "completion_tokens",
                "total_tokens",
                "input_cost",
                "output_cost",
                "total_cost",
                "currency",
                "is_estimated",
                "created_at",
            ]
        )
        for e in entries:
            writer.writerow(
                [
                    e.id,
                    e.trace_id,
                    e.tenant_id,
                    e.cost_center_id,
                    e.key_id,
                    e.model_id,
                    e.prompt_tokens,
                    e.completion_tokens,
                    e.total_tokens,
                    format(e.input_cost.quantize(COST_QUANT), "f"),
                    format(e.output_cost.quantize(COST_QUANT), "f"),
                    format(e.total_cost.quantize(COST_QUANT), "f"),
                    e.currency,
                    "true" if e.is_estimated else "false",
                    e.created_at.isoformat(),
                ]
            )
        return buf.getvalue()
