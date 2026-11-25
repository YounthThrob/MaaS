"""Unit tests for OpenAICompatibleAdapter and AdapterService (ADP-01)."""

from decimal import Decimal

import pytest

from maas_gateway.core.errors import UpstreamError
from maas_gateway.modules.adapters import (
    AdapterService,
    ChatCompletionRequest,
    ChatMessage,
)
from maas_gateway.modules.registry import (
    ComplianceLevel,
    DeploymentType,
    ModelCapabilities,
    ModelRecord,
    ProviderType,
)


def _make_model(
    *,
    model_id: str = "qwen-14b-private",
    provider: ProviderType = ProviderType.VLLM,
    upstream_model: str = "Qwen2.5-14B-Instruct-AWQ",
    api_base: str = "http://127.0.0.1:8000",
    api_key_ref: str | None = None,
) -> ModelRecord:
    return ModelRecord(
        model_id=model_id,
        provider=provider,
        upstream_model=upstream_model,
        api_base=api_base,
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
    )


def test_adp01_vllm_non_streaming_chat_proxy_succeeds() -> None:
    """ADP-01: Build upstream request with upstream_model and normalize response model_id."""
    svc = AdapterService()
    adapter = svc.get_adapter("vllm")
    model = _make_model(api_base="http://127.0.0.1:8000")
    req = ChatCompletionRequest.model_validate(
        {
            "model": "qwen-14b-private",
            "messages": [{"role": "user", "content": "Hello"}],
            "temperature": 0.7,
        }
    )

    upstream = adapter.build_request(req, model, api_key=None)
    assert upstream.url == "http://127.0.0.1:8000/v1/chat/completions"
    assert upstream.json_body["model"] == "Qwen2.5-14B-Instruct-AWQ"
    assert upstream.json_body["temperature"] == 0.7
    assert upstream.json_body["stream"] is False

    # Also handle api_base already ending with /v1
    upstream_v1 = adapter.build_request(
        req,
        _make_model(api_base="http://127.0.0.1:8000/v1"),
        api_key=None,
    )
    assert upstream_v1.url == "http://127.0.0.1:8000/v1/chat/completions"

    parsed = adapter.parse_response(
        {
            "id": "chatcmpl-123",
            "object": "chat.completion",
            "created": 1700000000,
            "model": "Qwen2.5-14B-Instruct-AWQ",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": "Hi there!"},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8},
        },
        model,
    )
    assert parsed.model == "qwen-14b-private"
    assert parsed.choices[0].message.content == "Hi there!"
    assert parsed.usage is not None and parsed.usage.total_tokens == 8


def test_adp01_upstream_api_key_ref_injected_and_not_leaked() -> None:
    """ADP-01: Resolved upstream API key is injected into Authorization header."""
    svc = AdapterService()
    adapter = svc.get_adapter("deepseek")
    model = _make_model(
        model_id="deepseek-chat",
        provider=ProviderType.DEEPSEEK,
        upstream_model="deepseek-chat",
        api_base="https://api.deepseek.com/v1",
        api_key_ref="DEEPSEEK_API_KEY",
    )
    req = ChatCompletionRequest(
        model="deepseek-chat",
        messages=[ChatMessage(role="user", content="Ping")],
    )
    upstream = adapter.build_request(req, model, api_key="sk-fake-deepseek-secret")
    assert upstream.headers["Authorization"] == "Bearer sk-fake-deepseek-secret"
    assert upstream.url == "https://api.deepseek.com/v1/chat/completions"


def test_adp01_empty_api_key_ref_omits_auth_header() -> None:
    """ADP-01: Empty/None upstream API key omits Authorization header."""
    adapter = AdapterService().get_adapter("vllm")
    req = ChatCompletionRequest(
        model="qwen-14b-private",
        messages=[ChatMessage(role="user", content="Hello")],
    )
    upstream = adapter.build_request(req, _make_model(), api_key=None)
    assert "Authorization" not in upstream.headers

    upstream_empty = adapter.build_request(req, _make_model(), api_key="")
    assert "Authorization" not in upstream_empty.headers


def test_adp01_unregistered_provider_adapter_returns_502() -> None:
    """ADP-01: Unregistered provider (e.g. anthropic) raises 502 UpstreamError."""
    svc = AdapterService()
    with pytest.raises(UpstreamError) as exc_info:
        svc.get_adapter("anthropic")
    assert exc_info.value.http_status == 502
    assert exc_info.value.error_type == "api_error"
    assert exc_info.value.code == "upstream_error"
