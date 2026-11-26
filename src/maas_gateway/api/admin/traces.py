"""Control-plane request trace and stats overview endpoints (/admin/v1/traces, /stats/overview)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from maas_gateway.api.deps import get_observability_service
from maas_gateway.modules.observability import (
    ObservabilityService,
    RequestTraceRecord,
    StatsOverviewResponse,
    TraceListQuery,
    TraceListResponse,
)

router = APIRouter(tags=["admin-observability"])


@router.get("/traces", response_model=TraceListResponse)
async def list_traces(
    query: Annotated[TraceListQuery, Query()],
    observability: Annotated[ObservabilityService, Depends(get_observability_service)],
) -> TraceListResponse:
    """List recorded request traces with filters and cursor pagination (OBS-03)."""
    return await observability.list_traces(query)


@router.get("/traces/{trace_id}", response_model=RequestTraceRecord)
async def get_trace_detail(
    trace_id: str,
    observability: Annotated[ObservabilityService, Depends(get_observability_service)],
) -> RequestTraceRecord:
    """Retrieve full trace metadata by trace_id (OBS-03)."""
    return await observability.get_trace(trace_id)


@router.get("/stats/overview", response_model=StatsOverviewResponse)
async def get_stats_overview(
    observability: Annotated[ObservabilityService, Depends(get_observability_service)],
    tenant_id: str | None = None,
) -> StatsOverviewResponse:
    """Retrieve aggregate request, error, fallback, latency, and token overview (PRD §5.2)."""
    return await observability.get_stats_overview(tenant_id=tenant_id)
