"""Asynchronous bypass ObservabilityService for request_traces and exporters (OBS-02~03)."""

import asyncio
import contextlib
from collections.abc import Sequence

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from maas_gateway.core.clock import Clock
from maas_gateway.core.errors import NotFoundError
from maas_gateway.core.logging import get_logger
from maas_gateway.modules.observability.exporters import TraceExporter
from maas_gateway.modules.observability.metrics import MaasMetrics
from maas_gateway.modules.observability.repository import ObservabilityRepository
from maas_gateway.modules.observability.schemas import (
    RequestTraceInput,
    RequestTraceRecord,
    StatsOverviewResponse,
    TraceListQuery,
    TraceListResponse,
    decode_trace_cursor,
    encode_trace_cursor,
)

_DEFAULT_QUEUE_SIZE = 10000


class ObservabilityService:
    """Public entrypoint for async bypass trace persistence, export, and admin queries."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        clock: Clock,
        *,
        metrics: MaasMetrics | None = None,
        exporters: Sequence[TraceExporter] | None = None,
        max_queue_size: int = _DEFAULT_QUEUE_SIZE,
    ) -> None:
        self._repo = ObservabilityRepository(session_factory)
        self._clock = clock
        self._metrics = metrics
        self._exporters: list[TraceExporter] = list(exporters) if exporters else []
        self._queue: asyncio.Queue[RequestTraceRecord] = asyncio.Queue(
            maxsize=max(1, max_queue_size)
        )
        self._worker_task: asyncio.Task[None] | None = None
        self._logger = get_logger("maas_gateway.observability")

    def register_exporter(self, exporter: TraceExporter) -> None:
        """Register an async TraceExporter (e.g., OpenTelemetry / Langfuse in Phase 3)."""
        self._exporters.append(exporter)

    def enqueue_trace(self, trace_input: RequestTraceInput) -> RequestTraceRecord | None:
        """Non-blocking enqueue of a trace record + instant Prometheus metric update."""
        if self._metrics is not None:
            model_label = trace_input.selected_model or trace_input.requested_model
            self._metrics.record_request(
                tenant=trace_input.tenant_id,
                model=model_label,
                status_code=trace_input.status_code,
                fallback_used=trace_input.fallback_used,
                ttft_ms=trace_input.ttft_ms,
                tpot_ms=trace_input.tpot_ms,
                prompt_tokens=trace_input.prompt_tokens,
                completion_tokens=trace_input.completion_tokens,
            )
            for attempt in trace_input.fallback_attempts:
                att_model = str(attempt.get("model_id", model_label))
                att_err = str(attempt.get("error_code", "upstream_error"))
                self._metrics.record_upstream_error(model=att_model, error_type=att_err)
            if trace_input.status_code >= 500 and not trace_input.fallback_attempts:
                self._metrics.record_upstream_error(
                    model=model_label,
                    error_type=trace_input.error_type or f"http_{trace_input.status_code}",
                )
            for safety_event in trace_input.safety_events:
                if safety_event.get("action") == "block":
                    self._metrics.record_safety_block(
                        tenant=trace_input.tenant_id,
                        rule_type=str(safety_event.get("rule_type", "safety_blocked")),
                    )
        try:
            record = RequestTraceRecord(
                **trace_input.model_dump(),
                created_at=self._clock.now(),
            )
            self._queue.put_nowait(record)
            return record
        except asyncio.QueueFull:
            self._logger.error(
                "trace_queue_full",
                trace_id=trace_input.trace_id,
                tenant_id=trace_input.tenant_id,
            )
            return None
        except Exception as exc:  # noqa: BLE001
            self._logger.error(
                "trace_enqueue_failed",
                trace_id=trace_input.trace_id,
                exc_type=type(exc).__name__,
            )
            return None

    async def _process_record(self, record: RequestTraceRecord) -> None:
        try:
            await self._repo.insert_trace(record)
        except Exception as exc:  # noqa: BLE001
            self._logger.error(
                "trace_db_write_failed",
                trace_id=record.trace_id,
                tenant_id=record.tenant_id,
                exc_type=type(exc).__name__,
            )

        for exporter in self._exporters:
            try:
                await exporter.export(record)
            except Exception as exc:  # noqa: BLE001
                self._logger.warning(
                    "trace_exporter_failed",
                    trace_id=record.trace_id,
                    exporter=type(exporter).__name__,
                    exc_type=type(exc).__name__,
                )

    async def _worker_loop(self) -> None:
        while True:
            record = await self._queue.get()
            try:
                await self._process_record(record)
            finally:
                self._queue.task_done()

    def start(self) -> None:
        """Start the background trace persistence worker."""
        if self._worker_task is not None and not self._worker_task.done():
            return
        self._worker_task = asyncio.create_task(self._worker_loop(), name="maas-trace-worker")

    async def flush(self) -> None:
        """Wait until all currently queued trace records have been persisted."""
        if self._worker_task is None or self._worker_task.done():
            while not self._queue.empty():
                record = self._queue.get_nowait()
                try:
                    await self._process_record(record)
                finally:
                    self._queue.task_done()
            return
        await self._queue.join()

    async def stop(self) -> None:
        """Drain queued trace records and gracefully cancel the background worker."""
        await self.flush()
        if self._worker_task is not None:
            self._worker_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._worker_task
            self._worker_task = None

    async def get_trace(self, trace_id: str) -> RequestTraceRecord:
        """Fetch a single trace record or raise 404 NotFoundError."""
        record = await self._repo.get_by_trace_id(trace_id)
        if record is None:
            raise NotFoundError(f"Trace '{trace_id}' not found", code="trace_not_found")
        return record

    async def list_traces(self, query: TraceListQuery) -> TraceListResponse:
        """Return cursor-paginated trace records matching filters."""
        decoded = decode_trace_cursor(query.cursor) if query.cursor is not None else None
        items, has_more = await self._repo.list_paginated(query, cursor=decoded)
        next_cursor = (
            encode_trace_cursor(items[-1].created_at, items[-1].trace_id)
            if has_more and items
            else None
        )
        return TraceListResponse(data=items, next_cursor=next_cursor, has_more=has_more)

    async def get_stats_overview(self, *, tenant_id: str | None = None) -> StatsOverviewResponse:
        """Return aggregate request, error, fallback, latency, and token overview."""
        return await self._repo.get_stats_overview(tenant_id=tenant_id)
