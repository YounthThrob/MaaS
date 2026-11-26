"""Asynchronous bypass BillingService for token metering and usage_ledger persistence."""

import asyncio
import contextlib
from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from maas_gateway.core.clock import Clock
from maas_gateway.core.logging import get_logger
from maas_gateway.modules.billing.repository import BillingRepository
from maas_gateway.modules.billing.schemas import (
    UsageLedgerEntry,
    UsageRecordInput,
    calculate_token_cost,
)

_DEFAULT_QUEUE_SIZE = 10000


class BillingService:
    """Public entrypoint for Billing & Metering with non-blocking async bypass writes."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        clock: Clock,
        *,
        max_queue_size: int = _DEFAULT_QUEUE_SIZE,
    ) -> None:
        self._repo = BillingRepository(session_factory)
        self._clock = clock
        self._queue: asyncio.Queue[UsageLedgerEntry] = asyncio.Queue(maxsize=max(1, max_queue_size))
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
            self._queue.put_nowait(entry)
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

    async def _persist_entry(self, entry: UsageLedgerEntry) -> None:
        try:
            await self._repo.insert_ledger(entry)
        except Exception as exc:  # noqa: BLE001
            self._logger.error(
                "billing_ledger_write_failed",
                ledger_id=entry.id,
                trace_id=entry.trace_id,
                tenant_id=entry.tenant_id,
                exc_type=type(exc).__name__,
            )

    async def _worker_loop(self) -> None:
        while True:
            entry = await self._queue.get()
            try:
                await self._persist_entry(entry)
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
                entry = self._queue.get_nowait()
                try:
                    await self._persist_entry(entry)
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

    async def list_tenant_ledger(self, tenant_id: str) -> list[UsageLedgerEntry]:
        """Return persisted usage ledger entries for a tenant."""
        return await self._repo.list_by_tenant(tenant_id)
