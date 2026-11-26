"""Unit tests for ChatPipeline orchestration and respx-mocked upstream error mapping."""

import json
from decimal import Decimal
from typing import Any

import httpx
import pytest
import respx

from maas_gateway.core.clock import SystemClock
from maas_gateway.core.errors import (
    ModelNotAllowedError,
    ModelNotFoundError,
    ModelUnavailableError,
    StreamingNotSupportedError,
    UpstreamBadRequestError,
    UpstreamError,
    UpstreamTimeoutError,
)
from maas_gateway.modules.adapters import AdapterService, ChatCompletionRequest, ChatMessage
from maas_gateway.modules.gateway import AuthContext
from maas_gateway.modules.gateway import ComplianceLevel as GwComplianceLevel
from maas_gateway.modules.registry import (
    ComplianceLevel,
    DeploymentType,
    HealthStatus,
    ModelCapabilities,
    ModelRecord,
    ProviderType,
    RegistryService,
)
from maas_gateway.pipeline import ChatPipeline

UPSTREAM_URL = "http://127.0.0.1:8000/v1/chat/completions"


def _make_model(
    model_id: str = "qwen-14b-private",
    *,
    provider: ProviderType = ProviderType.VLLM,
    health_status: HealthStatus = HealthStatus.ACTIVE,
    api_key_ref: str | None = None,
) -> ModelRecord:
    return ModelRecord(
        model_id=model_id,
        provider=provider,
        upstream_model="Qwen2.5-14B-Instruct-AWQ",
        api_base="http://127.0.0.1:8000",
        api_key_ref=api_key_ref,
        context_window=8192,
        max_output_tokens=4096,
        capabilities=ModelCapabilities(),
        quality_tier=4,
        baseline_ttft_ms=350,
        input_price_per_1m=Decimal("0"),
        output_price_per_1m=Decimal("0"),
        deployment_region="cn-xinjiang-private",
        deployment_type=(
            DeploymentType.PRIVATE_GPU
            if provider is ProviderType.VLLM
            else DeploymentType.PUBLIC_API
        ),
        compliance_level=(
            ComplianceLevel.L3_CONFIDENTIAL
            if provider is ProviderType.VLLM
            else ComplianceLevel.L1_PUBLIC
        ),
        health_status=health_status,
    )


def _make_pipeline(
    models: list[ModelRecord],
    client: httpx.AsyncClient,
) -> ChatPipeline:
    dummy_sf: Any = None  # Any: snapshot-only unit test
    registry = RegistryService(dummy_sf, SystemClock())
    registry._replace_snapshot(models)
    return ChatPipeline(registry, AdapterService(), client)


def _auth(allowed_models: tuple[str, ...] = ("*",)) -> AuthContext:
    return AuthContext(
        tenant_id="ten_1",
        cost_center_id="cc_1",
        key_id="key_1",
        allowed_models=allowed_models,
        max_compliance_level=GwComplianceLevel.L3_CONFIDENTIAL,
    )


def _req(model: str = "qwen-14b-private", *, stream: bool = False) -> ChatCompletionRequest:
    return ChatCompletionRequest(
        model=model,
        messages=[ChatMessage(role="user", content="Hi")],
        stream=stream,
    )


def _ok_body() -> dict[str, Any]:  # Any: mock JSON payload
    return {
        "id": "chatcmpl-001",
        "object": "chat.completion",
        "created": 1700000000,
        "model": "Qwen2.5-14B-Instruct-AWQ",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": "Hello!"},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 4, "completion_tokens": 2, "total_tokens": 6},
    }


async def test_prd51_chat_streaming_not_supported_returns_400() -> None:
    """PRD §5.1: stream=true raises 400 streaming_not_supported without calling upstream."""
    with respx.mock(assert_all_called=False) as router:
        route = router.post(UPSTREAM_URL).mock(return_value=httpx.Response(200, json=_ok_body()))
        async with httpx.AsyncClient() as client:
            pipeline = _make_pipeline([_make_model()], client)
            with pytest.raises(StreamingNotSupportedError) as exc_info:
                await pipeline.complete(_req(stream=True), _auth())
        assert exc_info.value.http_status == 400
        assert exc_info.value.code == "streaming_not_supported"
        assert not route.called


async def test_prd51_chat_unregistered_or_auto_model_returns_404() -> None:
    """PRD §5.1: Unregistered model raises 404 model_not_found without calling upstream."""
    with respx.mock(assert_all_called=False) as router:
        route = router.post(UPSTREAM_URL).mock(return_value=httpx.Response(200, json=_ok_body()))
        async with httpx.AsyncClient() as client:
            pipeline = _make_pipeline([_make_model()], client)
            with pytest.raises(ModelNotFoundError) as exc_info:
                await pipeline.complete(_req(model="unknown-model"), _auth())
            assert exc_info.value.http_status == 404
            assert exc_info.value.code == "model_not_found"
        assert not route.called


async def test_prd51_chat_disabled_model_returns_503() -> None:
    """PRD §5.1: Disabled model raises 503 model_unavailable without calling upstream."""
    with respx.mock(assert_all_called=False) as router:
        route = router.post(UPSTREAM_URL).mock(return_value=httpx.Response(200, json=_ok_body()))
        async with httpx.AsyncClient() as client:
            pipeline = _make_pipeline(
                [_make_model("qwen-14b-disabled", health_status=HealthStatus.DISABLED)],
                client,
            )
            with pytest.raises(ModelUnavailableError) as exc_info:
                await pipeline.complete(_req(model="qwen-14b-disabled"), _auth())
        assert exc_info.value.http_status == 503
        assert exc_info.value.code == "model_unavailable"
        assert not route.called


async def test_gw03_model_not_allowed_returns_403() -> None:
    """GW-03: Key without permission for target model raises 403 without calling upstream."""
    with respx.mock(assert_all_called=False) as router:
        route = router.post(UPSTREAM_URL).mock(return_value=httpx.Response(200, json=_ok_body()))
        async with httpx.AsyncClient() as client:
            pipeline = _make_pipeline(
                [_make_model("qwen-14b"), _make_model("deepseek-r1")],
                client,
            )
            with pytest.raises(ModelNotAllowedError) as exc_info:
                await pipeline.complete(_req(model="deepseek-r1"), _auth(("qwen-14b",)))
        assert exc_info.value.http_status == 403
        assert exc_info.value.code == "model_not_allowed"
        assert not route.called


async def test_gw03_wildcard_allowed_models_succeeds() -> None:
    """GW-03: Wildcard '*' allowed_models succeeds and sets X-Maas-* headers."""
    with respx.mock as router:
        router.post(UPSTREAM_URL).mock(return_value=httpx.Response(200, json=_ok_body()))
        async with httpx.AsyncClient() as client:
            pipeline = _make_pipeline([_make_model()], client)
            result = await pipeline.complete(_req(), _auth(("*",)))

    assert result.response.model == "qwen-14b-private"
    assert result.headers["X-Maas-Model-Used"] == "qwen-14b-private"
    assert result.headers["X-Maas-Fallback-Used"] == "false"
    assert json.loads(result.headers["X-Maas-Route-Reason"]) == {
        "strategy": "explicit",
        "selected": "qwen-14b-private",
        "compliance": "L1_PUBLIC",
        "candidates": 1,
        "fallback_chain": ["qwen-14b-private"],
    }


async def test_adp01_upstream_5xx_or_connect_error_returns_502() -> None:
    """ADP-01: Upstream 500 or network ConnectError maps to 502 upstream_error."""
    with respx.mock as router:
        router.post(UPSTREAM_URL).mock(return_value=httpx.Response(500, text="boom"))
        async with httpx.AsyncClient() as client:
            pipeline = _make_pipeline([_make_model()], client)
            with pytest.raises(UpstreamError) as exc_500:
                await pipeline.complete(_req(), _auth())
            assert exc_500.value.http_status == 502
            assert exc_500.value.code == "upstream_error"

    with respx.mock as router:
        router.post(UPSTREAM_URL).mock(side_effect=httpx.ConnectError("refused"))
        async with httpx.AsyncClient() as client:
            pipeline = _make_pipeline([_make_model()], client)
            with pytest.raises(UpstreamError) as exc_net:
                await pipeline.complete(_req(), _auth())
            assert exc_net.value.http_status == 502
            assert exc_net.value.code == "upstream_error"


async def test_adp01_upstream_timeout_returns_504() -> None:
    """ADP-01: Upstream ReadTimeout maps to 504 upstream_timeout."""
    with respx.mock as router:
        router.post(UPSTREAM_URL).mock(side_effect=httpx.ReadTimeout("timed out"))
        async with httpx.AsyncClient() as client:
            pipeline = _make_pipeline([_make_model()], client)
            with pytest.raises(UpstreamTimeoutError) as exc_info:
                await pipeline.complete(_req(), _auth())
            assert exc_info.value.http_status == 504
            assert exc_info.value.code == "upstream_timeout"


async def test_adp01_upstream_400_returns_400_without_leaking_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADP-01: Upstream 400 maps to 400 upstream_bad_request without leaking secrets."""
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-secret-deepseek-do-not-leak")
    with respx.mock as router:
        router.post(UPSTREAM_URL).mock(
            return_value=httpx.Response(
                400,
                json={"error": {"message": "max_tokens exceeds context length"}},
            )
        )
        async with httpx.AsyncClient() as client:
            pipeline = _make_pipeline(
                [
                    _make_model(
                        "deepseek-chat",
                        provider=ProviderType.DEEPSEEK,
                        api_key_ref="DEEPSEEK_API_KEY",
                    )
                ],
                client,
            )
            with pytest.raises(UpstreamBadRequestError) as exc_info:
                await pipeline.complete(_req("deepseek-chat"), _auth())
            assert exc_info.value.http_status == 400
            assert exc_info.value.code == "upstream_bad_request"
            assert "max_tokens exceeds context length" in exc_info.value.message
            assert "sk-secret-deepseek-do-not-leak" not in exc_info.value.message
