"""Async repository for request_traces persistence and overview stats (internal)."""

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from maas_gateway.modules.observability.models import RequestTraceORM
from maas_gateway.modules.observability.schemas import (
    RequestTraceRecord,
    StatsOverviewResponse,
    TraceListQuery,
)


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _orm_to_record(row: RequestTraceORM) -> RequestTraceRecord:
    return RequestTraceRecord(
        trace_id=row.trace_id,
        tenant_id=row.tenant_id,
        key_id=row.key_id,
        requested_model=row.requested_model,
        selected_model=row.selected_model,
        route_reason=row.route_reason,
        fallback_used=bool(row.fallback_used),
        fallback_attempts=list(row.fallback_attempts),
        safety_events=list(row.safety_events),
        gateway_overhead_ms=float(row.gateway_overhead_ms),
        ttft_ms=float(row.ttft_ms) if row.ttft_ms is not None else None,
        tpot_ms=float(row.tpot_ms) if row.tpot_ms is not None else None,
        total_latency_ms=float(row.total_latency_ms),
        prompt_tokens=int(row.prompt_tokens),
        completion_tokens=int(row.completion_tokens),
        status_code=int(row.status_code),
        error_type=row.error_type,
        created_at=_ensure_utc(row.created_at),
    )


class ObservabilityRepository:
    """Data access layer for request_traces."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def insert_trace(self, record: RequestTraceRecord) -> RequestTraceRecord:
        """Persist a single request_traces record."""
        async with self._session_factory() as session, session.begin():
            row = RequestTraceORM(
                trace_id=record.trace_id,
                tenant_id=record.tenant_id,
                key_id=record.key_id,
                requested_model=record.requested_model,
                selected_model=record.selected_model,
                route_reason=record.route_reason,
                fallback_used=record.fallback_used,
                fallback_attempts=record.fallback_attempts,
                safety_events=record.safety_events,
                gateway_overhead_ms=record.gateway_overhead_ms,
                ttft_ms=record.ttft_ms,
                tpot_ms=record.tpot_ms,
                total_latency_ms=record.total_latency_ms,
                prompt_tokens=record.prompt_tokens,
                completion_tokens=record.completion_tokens,
                status_code=record.status_code,
                error_type=record.error_type,
                created_at=record.created_at,
            )
            session.add(row)
            await session.flush()
            return _orm_to_record(row)

    async def get_by_trace_id(self, trace_id: str) -> RequestTraceRecord | None:
        """Fetch a single trace record by primary key."""
        async with self._session_factory() as session:
            row = await session.get(RequestTraceORM, trace_id)
            return _orm_to_record(row) if row is not None else None

    @staticmethod
    def _apply_filters(stmt: Any, query: TraceListQuery) -> Any:  # Any: SQLAlchemy Select
        if query.tenant_id is not None:
            stmt = stmt.where(RequestTraceORM.tenant_id == query.tenant_id)
        if query.selected_model is not None:
            stmt = stmt.where(RequestTraceORM.selected_model == query.selected_model)
        if query.status_code is not None:
            stmt = stmt.where(RequestTraceORM.status_code == query.status_code)
        if query.fallback_used is not None:
            stmt = stmt.where(RequestTraceORM.fallback_used == query.fallback_used)
        if query.start_time is not None:
            stmt = stmt.where(RequestTraceORM.created_at >= _ensure_utc(query.start_time))
        if query.end_time is not None:
            stmt = stmt.where(RequestTraceORM.created_at <= _ensure_utc(query.end_time))
        return stmt

    async def list_paginated(
        self,
        query: TraceListQuery,
        *,
        cursor: tuple[datetime, str] | None = None,
    ) -> tuple[list[RequestTraceRecord], bool]:
        """Return cursor-paginated traces ordered by created_at DESC, trace_id DESC."""
        async with self._session_factory() as session:
            stmt = self._apply_filters(select(RequestTraceORM), query)
            if cursor is not None:
                c_dt, c_id = cursor
                stmt = stmt.where(
                    or_(
                        RequestTraceORM.created_at < c_dt,
                        and_(RequestTraceORM.created_at == c_dt, RequestTraceORM.trace_id < c_id),
                    )
                )
            stmt = stmt.order_by(
                RequestTraceORM.created_at.desc(),
                RequestTraceORM.trace_id.desc(),
            ).limit(query.limit + 1)
            rows = list((await session.execute(stmt)).scalars().all())
            has_more = len(rows) > query.limit
            return [_orm_to_record(r) for r in rows[: query.limit]], has_more

    async def get_stats_overview(self, *, tenant_id: str | None = None) -> StatsOverviewResponse:
        """Compute aggregate request counts, error/fallback rates, latencies, and token totals."""
        async with self._session_factory() as session:
            stmt = select(
                func.count(RequestTraceORM.trace_id).label("total_requests"),
                func.coalesce(
                    func.sum(case((RequestTraceORM.status_code >= 400, 1), else_=0)), 0
                ).label("error_requests"),
                func.coalesce(
                    func.sum(case((RequestTraceORM.fallback_used.is_(True), 1), else_=0)), 0
                ).label("fallback_requests"),
                func.avg(RequestTraceORM.gateway_overhead_ms).label("avg_overhead"),
                func.avg(RequestTraceORM.ttft_ms).label("avg_ttft"),
                func.avg(RequestTraceORM.tpot_ms).label("avg_tpot"),
                func.avg(RequestTraceORM.total_latency_ms).label("avg_total"),
                func.coalesce(func.sum(RequestTraceORM.prompt_tokens), 0).label("prompt_tokens"),
                func.coalesce(func.sum(RequestTraceORM.completion_tokens), 0).label(
                    "completion_tokens"
                ),
            )
            if tenant_id is not None:
                stmt = stmt.where(RequestTraceORM.tenant_id == tenant_id)
            row = (await session.execute(stmt)).one()

            total = int(row.total_requests or 0)
            errors = int(row.error_requests or 0)
            fallbacks = int(row.fallback_requests or 0)
            return StatsOverviewResponse(
                total_requests=total,
                error_requests=errors,
                error_rate=round(errors / total, 4) if total > 0 else 0.0,
                fallback_requests=fallbacks,
                fallback_rate=round(fallbacks / total, 4) if total > 0 else 0.0,
                avg_gateway_overhead_ms=round(float(row.avg_overhead or 0.0), 3),
                avg_ttft_ms=(round(float(row.avg_ttft), 3) if row.avg_ttft is not None else None),
                avg_tpot_ms=(round(float(row.avg_tpot), 3) if row.avg_tpot is not None else None),
                avg_total_latency_ms=round(float(row.avg_total or 0.0), 3),
                total_prompt_tokens=int(row.prompt_tokens or 0),
                total_completion_tokens=int(row.completion_tokens or 0),
            )
