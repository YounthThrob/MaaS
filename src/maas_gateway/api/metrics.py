"""Prometheus /metrics scrape endpoint (OBS-04, PRD §5.1)."""

from typing import cast

from fastapi import APIRouter, Request, Response

from maas_gateway.modules.observability import MaasMetrics

router = APIRouter(tags=["observability"])


@router.get("/metrics", include_in_schema=False)
async def get_metrics(request: Request) -> Response:
    """Expose standard Prometheus metrics in text exposition format."""
    metrics = cast(MaasMetrics, request.app.state.metrics)
    payload, content_type = metrics.render_prometheus()
    return Response(content=payload, media_type=content_type)
