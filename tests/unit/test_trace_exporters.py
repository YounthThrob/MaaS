"""Unit tests for OtlpHttpTraceExporter and LangfuseTraceExporter (OBS-05)."""

import base64
import json
from datetime import datetime, timezone

import httpx
import pytest
import respx

from maas_gateway.modules.observability import (
    LangfuseTraceExporter,
    OtlpHttpTraceExporter,
    RequestTraceRecord,
)


def _sample_trace() -> RequestTraceRecord:
    return RequestTraceRecord(
        trace_id="0123456789abcdef0123456789abcdef",
        tenant_id="ten_01",
        key_id="key_01",
        requested_model="auto",
        selected_model="qwen-14b-private",
        route_reason={"strategy": "low_cost", "selected": "qwen-14b-private"},
        fallback_used=False,
        gateway_overhead_ms=4.2,
        ttft_ms=120.5,
        tpot_ms=18.3,
        total_latency_ms=450.0,
        prompt_tokens=20,
        completion_tokens=15,
        status_code=200,
        created_at=datetime(2026, 11, 26, 12, 0, 0, tzinfo=timezone.utc),
    )


@pytest.mark.asyncio
@respx.mock
async def test_obs05_otlp_http_trace_exporter_payload_and_headers() -> None:
    """OBS-05: OtlpHttpTraceExporter POSTs valid OTLP resourceSpans JSON with Bearer auth."""
    captured: list[httpx.Request] = []

    def _capture(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json={"partialSuccess": {}})

    respx.post("https://otel.example.com/v1/traces").mock(side_effect=_capture)
    async with httpx.AsyncClient() as client:
        exporter = OtlpHttpTraceExporter(
            client,
            "https://otel.example.com",
            api_key="otlp-secret-token",
            timeout_seconds=2.0,
        )
        await exporter.export(_sample_trace())

    assert len(captured) == 1
    assert captured[0].headers["Authorization"] == "Bearer otlp-secret-token"
    body = json.loads(captured[0].content.decode("utf-8"))
    span = body["resourceSpans"][0]["scopeSpans"][0]["spans"][0]
    assert span["traceId"] == "0123456789abcdef0123456789abcdef"
    attr_keys = {a["key"] for a in span["attributes"]}
    assert {"maas.selected_model", "maas.ttft_ms", "maas.tpot_ms", "gen_ai.usage.input_tokens"} <= (
        attr_keys
    )


@pytest.mark.asyncio
@respx.mock
async def test_obs05_langfuse_trace_exporter_basic_auth_and_batch() -> None:
    """OBS-05: LangfuseTraceExporter POSTs trace-create + generation-create with Basic Auth."""
    captured: list[httpx.Request] = []

    def _capture(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(207, json={"successes": [], "errors": []})

    respx.post("https://langfuse.example.com/api/public/ingestion").mock(side_effect=_capture)
    async with httpx.AsyncClient() as client:
        exporter = LangfuseTraceExporter(
            client,
            "https://langfuse.example.com",
            public_key="pk-lf-test",
            secret_key="sk-lf-test",
        )
        await exporter.export(_sample_trace())

    assert len(captured) == 1
    expected_basic = base64.b64encode(b"pk-lf-test:sk-lf-test").decode("ascii")
    assert captured[0].headers["Authorization"] == f"Basic {expected_basic}"
    body = json.loads(captured[0].content.decode("utf-8"))
    assert [evt["type"] for evt in body["batch"]] == ["trace-create", "generation-create"]
    assert body["batch"][1]["body"]["model"] == "qwen-14b-private"
    assert body["batch"][1]["body"]["usage"]["total"] == 35
