"""Unit tests for ChatPipeline automatic upstream fallback (RTR-03)."""

from collections.abc import Sequence
from datetime import datetime, timezone
from typing import Any

import httpx
import pytest
import respx

from maas_gateway.core.errors import UpstreamBadRequestError, UpstreamError, UpstreamTimeoutError
from maas_gateway.modules.adapters import AdapterService, ChatCompletionRequest
from maas_gateway.modules.gateway import AuthContext
from maas_gateway.modules.registry import (
    ComplianceLevel,
    DeploymentType,
    HealthStatus,
    ModelCapabilities,
    ModelRecord,
    ProviderType,
)
from maas_gateway.modules.router import RouteIntent, RouterService
from maas_gateway.pipeline import ChatPipeline

URL_A = "http://127.0.0.1:8301/v1/chat/completions"
URL_B = "http://127.0.0.1:8302/v1/chat/completions"
URL_C = "http://127.0.0.1:8303/v1/chat/completions"


class _StubRegistry:
    def __init__(self, models: Sequence[ModelRecord]) -> None:
        self._models = tuple(models)
        self._by_id = {m.model_id: m for m in models}

    def get_model(self, model_id: str) -> ModelRecord | None:
        return self._by_id.get(model_id)

    def list_models(self) -> tuple[ModelRecord, ...]:
        return self._models


def _model(
    model_id: str,
    api_base: str,
    *,
    quality_tier: int,
    compliance: ComplianceLevel = ComplianceLevel.L3_CONFIDENTIAL,
) -> ModelRecord:
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return ModelRecord(
        model_id=model_id,
        provider=ProviderType.VLLM,
        upstream_model=model_id,
        api_base=api_base,
        context_window=8192,
        max_output_tokens=4096,
        capabilities=ModelCapabilities(streaming=True, tool_calling=True, json_schema=True),
        quality_tier=quality_tier,
        baseline_ttft_ms=200,
        deployment_region="cn-local",
        deployment_type=DeploymentType.PRIVATE_GPU,
        compliance_level=compliance,
        health_status=HealthStatus.ACTIVE,
        created_at=now,
        updated_at=now,
    )


def _ok_body(model_id: str) -> dict[str, Any]:
    return {
        "id": "chatcmpl-fb-1",
        "object": "chat.completion",
        "created": 1730000000,
        "model": model_id,
        "choices": [
            {"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}
        ],
        "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7},
    }


def _auth() -> AuthContext:
    return AuthContext(
        tenant_id="ten_1",
        cost_center_id="cc_1",
        key_id="key_1",
        allowed_models=["*"],
        max_compliance_level="L3_CONFIDENTIAL",
    )


def _req(model: str = "auto") -> ChatCompletionRequest:
    return ChatCompletionRequest.model_validate(
        {"model": model, "messages": [{"role": "user", "content": "hi"}]}
    )


async def test_rtr03_fallback_on_timeout_and_5xx_and_429() -> None:
    """RTR-03: timeout and 429/5xx trigger ordered fallback up to max_fallback_retries."""
    models = [
        _model("model-a", "http://127.0.0.1:8301/v1", quality_tier=5),
        _model("model-b", "http://127.0.0.1:8302/v1", quality_tier=4),
        _model("model-c", "http://127.0.0.1:8303/v1", quality_tier=3),
    ]
    reg = _StubRegistry(models)
    with respx.mock(assert_all_called=True) as mock:
        mock.post(URL_A).mock(side_effect=httpx.ReadTimeout("slow"))
        mock.post(URL_B).mock(return_value=httpx.Response(429, text="rate limited"))
        mock.post(URL_C).mock(return_value=httpx.Response(200, json=_ok_body("model-c")))
        async with httpx.AsyncClient() as client:
            pipeline = ChatPipeline(
                reg,  # type: ignore[arg-type]
                AdapterService(),
                client,
                max_fallback_retries=2,
            )
            result = await pipeline.complete(
                _req("auto"),
                _auth(),
                route_intent=RouteIntent(compliance=ComplianceLevel.L3_CONFIDENTIAL),
            )

    assert result.fallback_used is True
    assert result.headers["X-Maas-Model-Used"] == "model-c"
    assert result.headers["X-Maas-Fallback-Used"] == "true"
    assert [a.model_id for a in result.fallback_attempts] == ["model-a", "model-b"]
    assert result.fallback_attempts[0].error_code == "upstream_timeout"
    assert result.fallback_attempts[1].error_code == "upstream_http_429"


async def test_rtr03_fallback_respects_max_retries_limit() -> None:
    """RTR-03: max_fallback_retries=1 stops after 2 total attempts (primary + 1 backup)."""
    models = [
        _model("model-a", "http://127.0.0.1:8301/v1", quality_tier=5),
        _model("model-b", "http://127.0.0.1:8302/v1", quality_tier=4),
        _model("model-c", "http://127.0.0.1:8303/v1", quality_tier=3),
    ]
    reg = _StubRegistry(models)
    with respx.mock(assert_all_called=False) as mock:
        mock.post(URL_A).mock(return_value=httpx.Response(503))
        mock.post(URL_B).mock(side_effect=httpx.ReadTimeout("timeout"))
        route_c = mock.post(URL_C).mock(return_value=httpx.Response(200, json=_ok_body("model-c")))
        async with httpx.AsyncClient() as client:
            pipeline = ChatPipeline(
                reg,  # type: ignore[arg-type]
                AdapterService(),
                client,
                max_fallback_retries=1,
            )
            with pytest.raises(UpstreamTimeoutError):
                await pipeline.complete(_req("auto"), _auth())
        assert route_c.call_count == 0


async def test_rtr03_upstream_400_does_not_fallback() -> None:
    """RTR-03: client parameter error (HTTP 400) does not retry secondary candidates."""
    models = [
        _model("model-a", "http://127.0.0.1:8301/v1", quality_tier=5),
        _model("model-b", "http://127.0.0.1:8302/v1", quality_tier=4),
    ]
    reg = _StubRegistry(models)
    with respx.mock(assert_all_called=False) as mock:
        mock.post(URL_A).mock(
            return_value=httpx.Response(400, json={"error": {"message": "bad param"}})
        )
        route_b = mock.post(URL_B).mock(return_value=httpx.Response(200, json=_ok_body("model-b")))
        async with httpx.AsyncClient() as client:
            pipeline = ChatPipeline(reg, AdapterService(), client)  # type: ignore[arg-type]
            with pytest.raises(UpstreamBadRequestError):
                await pipeline.complete(_req("auto"), _auth())
        assert route_b.call_count == 0


async def test_rtr03_explicit_fallback_preserves_compliance_floor() -> None:
    """RTR-03: explicit fallback never falls back from L3_CONFIDENTIAL to L1_PUBLIC."""
    models = [
        _model(
            "private-a",
            "http://127.0.0.1:8301/v1",
            quality_tier=5,
            compliance=ComplianceLevel.L3_CONFIDENTIAL,
        ),
        _model(
            "cloud-b",
            "http://127.0.0.1:8302/v1",
            quality_tier=5,
            compliance=ComplianceLevel.L1_PUBLIC,
        ),
    ]
    reg = _StubRegistry(models)
    router = RouterService(reg, explicit_fallback_enabled=True)  # type: ignore[arg-type]
    with respx.mock(assert_all_called=False) as mock:
        mock.post(URL_A).mock(return_value=httpx.Response(503))
        route_cloud = mock.post(URL_B).mock(
            return_value=httpx.Response(200, json=_ok_body("cloud-b"))
        )
        async with httpx.AsyncClient() as client:
            pipeline = ChatPipeline(
                reg,  # type: ignore[arg-type]
                AdapterService(),
                client,
                router=router,
            )
            with pytest.raises(UpstreamError):
                await pipeline.complete(_req("private-a"), _auth())
        assert route_cloud.call_count == 0
