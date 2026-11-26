"""Async TraceExporter protocol and OpenTelemetry OTLP/HTTP + Langfuse exporters (OBS-05)."""

import base64
import json
from typing import Any, Protocol

import httpx

from maas_gateway.modules.observability.schemas import RequestTraceRecord


class TraceExporter(Protocol):
    """Protocol implemented by external trace exporters (OTel, Langfuse, etc.)."""

    async def export(self, trace: RequestTraceRecord) -> None:
        """Asynchronously export a completed RequestTraceRecord (failures are isolated)."""
        ...


def _otlp_attr(key: str, value: str | int | float | bool) -> dict[str, Any]:
    if isinstance(value, bool):
        return {"key": key, "value": {"boolValue": value}}
    if isinstance(value, int):
        return {"key": key, "value": {"intValue": str(value)}}
    if isinstance(value, float):
        return {"key": key, "value": {"doubleValue": value}}
    return {"key": key, "value": {"stringValue": value}}


class OtlpHttpTraceExporter:
    """Zero-SDK async OpenTelemetry OTLP/HTTP JSON trace exporter (OBS-05)."""

    def __init__(
        self,
        http_client: httpx.AsyncClient,
        endpoint: str,
        *,
        api_key: str = "",
        timeout_seconds: float = 5.0,
        service_name: str = "maas-gateway",
    ) -> None:
        self._http_client = http_client
        cleaned = endpoint.rstrip("/")
        self._url = cleaned if cleaned.endswith("/v1/traces") else f"{cleaned}/v1/traces"
        self._api_key = api_key
        self._timeout = timeout_seconds
        self._service_name = service_name

    def build_payload(self, trace: RequestTraceRecord) -> dict[str, Any]:
        """Serialize a RequestTraceRecord into an OTLP/HTTP resourceSpans JSON envelope."""
        end_ns = int(trace.created_at.timestamp() * 1_000_000_000)
        start_ns = max(0, end_ns - int(trace.total_latency_ms * 1_000_000))
        attrs: list[dict[str, Any]] = [
            _otlp_attr("maas.tenant_id", trace.tenant_id),
            _otlp_attr("maas.key_id", trace.key_id),
            _otlp_attr("maas.requested_model", trace.requested_model),
            _otlp_attr("maas.fallback_used", trace.fallback_used),
            _otlp_attr("maas.gateway_overhead_ms", trace.gateway_overhead_ms),
            _otlp_attr("maas.total_latency_ms", trace.total_latency_ms),
            _otlp_attr("gen_ai.usage.input_tokens", trace.prompt_tokens),
            _otlp_attr("gen_ai.usage.output_tokens", trace.completion_tokens),
            _otlp_attr("http.status_code", trace.status_code),
            _otlp_attr("maas.safety_events_count", len(trace.safety_events)),
        ]
        if trace.selected_model is not None:
            attrs.append(_otlp_attr("maas.selected_model", trace.selected_model))
        if trace.ttft_ms is not None:
            attrs.append(_otlp_attr("maas.ttft_ms", trace.ttft_ms))
        if trace.tpot_ms is not None:
            attrs.append(_otlp_attr("maas.tpot_ms", trace.tpot_ms))
        if trace.error_type is not None:
            attrs.append(_otlp_attr("error.type", trace.error_type))
        if trace.route_reason is not None:
            attrs.append(
                _otlp_attr(
                    "maas.route_reason",
                    json.dumps(trace.route_reason, ensure_ascii=False, separators=(",", ":")),
                )
            )

        return {
            "resourceSpans": [
                {
                    "resource": {
                        "attributes": [_otlp_attr("service.name", self._service_name)],
                    },
                    "scopeSpans": [
                        {
                            "scope": {"name": "maas_gateway.observability"},
                            "spans": [
                                {
                                    "traceId": trace.trace_id,
                                    "spanId": trace.trace_id[:16],
                                    "name": "POST /v1/chat/completions",
                                    "kind": 2,
                                    "startTimeUnixNano": str(start_ns),
                                    "endTimeUnixNano": str(end_ns),
                                    "attributes": attrs,
                                    "status": {
                                        "code": 2 if trace.status_code >= 400 else 1,
                                    },
                                }
                            ],
                        }
                    ],
                }
            ]
        }

    async def export(self, trace: RequestTraceRecord) -> None:
        """POST OTLP JSON span payload to the configured collector endpoint."""
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        resp = await self._http_client.post(
            self._url,
            json=self.build_payload(trace),
            headers=headers,
            timeout=self._timeout,
        )
        resp.raise_for_status()


class LangfuseTraceExporter:
    """Zero-SDK async Langfuse Ingestion API trace exporter (OBS-05)."""

    def __init__(
        self,
        http_client: httpx.AsyncClient,
        host: str,
        *,
        public_key: str,
        secret_key: str,
        timeout_seconds: float = 5.0,
    ) -> None:
        self._http_client = http_client
        self._url = f"{host.rstrip('/')}/api/public/ingestion"
        token = base64.b64encode(f"{public_key}:{secret_key}".encode()).decode("ascii")
        self._auth_header = f"Basic {token}"
        self._timeout = timeout_seconds

    def build_payload(self, trace: RequestTraceRecord) -> dict[str, Any]:
        """Serialize a RequestTraceRecord into a Langfuse /api/public/ingestion batch."""
        ts = trace.created_at.isoformat()
        metadata = {
            "tenant_id": trace.tenant_id,
            "key_id": trace.key_id,
            "requested_model": trace.requested_model,
            "fallback_used": trace.fallback_used,
            "route_reason": trace.route_reason,
            "safety_events": trace.safety_events,
            "gateway_overhead_ms": trace.gateway_overhead_ms,
            "ttft_ms": trace.ttft_ms,
            "tpot_ms": trace.tpot_ms,
            "total_latency_ms": trace.total_latency_ms,
            "status_code": trace.status_code,
            "error_type": trace.error_type,
        }
        return {
            "batch": [
                {
                    "id": f"evt-trace-{trace.trace_id}",
                    "type": "trace-create",
                    "timestamp": ts,
                    "body": {
                        "id": trace.trace_id,
                        "name": "maas-chat-completion",
                        "userId": trace.tenant_id,
                        "metadata": metadata,
                    },
                },
                {
                    "id": f"evt-gen-{trace.trace_id}",
                    "type": "generation-create",
                    "timestamp": ts,
                    "body": {
                        "id": f"gen-{trace.trace_id}",
                        "traceId": trace.trace_id,
                        "name": "llm-inference",
                        "model": trace.selected_model or trace.requested_model,
                        "usage": {
                            "input": trace.prompt_tokens,
                            "output": trace.completion_tokens,
                            "total": trace.prompt_tokens + trace.completion_tokens,
                        },
                        "level": "ERROR" if trace.status_code >= 400 else "DEFAULT",
                    },
                },
            ]
        }

    async def export(self, trace: RequestTraceRecord) -> None:
        """POST Langfuse ingestion batch with Basic Auth to /api/public/ingestion."""
        resp = await self._http_client.post(
            self._url,
            json=self.build_payload(trace),
            headers={
                "Content-Type": "application/json",
                "Authorization": self._auth_header,
            },
            timeout=self._timeout,
        )
        resp.raise_for_status()
