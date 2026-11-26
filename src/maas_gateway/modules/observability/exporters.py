"""Pluggable TraceExporter protocol reserved for Phase 3 OpenTelemetry/Langfuse (OBS-05)."""

from typing import Protocol

from maas_gateway.modules.observability.schemas import RequestTraceRecord


class TraceExporter(Protocol):
    """Protocol implemented by external trace exporters (OTel, Langfuse, etc.)."""

    async def export(self, trace: RequestTraceRecord) -> None:
        """Asynchronously export a completed RequestTraceRecord (failures are isolated)."""
        ...
