"""Unit tests for structured output capability checks and guided decoding adaptation (ADP-04)."""

from datetime import datetime, timezone
from typing import Any

import pytest

from maas_gateway.core.errors import ResponseFormatNotSupportedError
from maas_gateway.modules.adapters.openai_compat import OpenAICompatibleAdapter
from maas_gateway.modules.adapters.schemas import ChatCompletionRequest
from maas_gateway.modules.adapters.structured_output import StructuredOutputConfig
from maas_gateway.modules.registry import (
    ComplianceLevel,
    DeploymentType,
    HealthStatus,
    ModelCapabilities,
    ModelRecord,
    ProviderType,
)


def _make_model(
    *,
    model_id: str = "llama-3-8b",
    provider: ProviderType = ProviderType.VLLM,
    json_schema: bool = True,
) -> ModelRecord:
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return ModelRecord(
        model_id=model_id,
        provider=provider,
        upstream_model=model_id,
        api_base="http://vllm.local:8000/v1",
        context_window=8192,
        max_output_tokens=4096,
        capabilities=ModelCapabilities(
            streaming=True,
            tool_calling=True,
            json_schema=json_schema,
            vision=False,
        ),
        quality_tier=4,
        baseline_ttft_ms=300,
        deployment_region="cn-local",
        deployment_type=DeploymentType.PRIVATE_GPU,
        compliance_level=ComplianceLevel.L3_CONFIDENTIAL,
        health_status=HealthStatus.ACTIVE,
        created_at=now,
        updated_at=now,
    )


def _schema_request(model_id: str = "llama-3-8b") -> ChatCompletionRequest:
    return ChatCompletionRequest.model_validate(
        {
            "model": model_id,
            "messages": [{"role": "user", "content": "Return JSON"}],
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "person_info",
                    "schema": {
                        "type": "object",
                        "properties": {"name": {"type": "string"}},
                        "required": ["name"],
                    },
                    "strict": True,
                },
            },
        }
    )


def test_adp04_unsupported_model_response_format_returns_400() -> None:
    """ADP-04: model with json_schema=False rejects json_object and json_schema with 400."""
    model = _make_model(model_id="plain-model", json_schema=False)
    adapter = OpenAICompatibleAdapter()

    for rf in (
        {"type": "json_object"},
        {
            "type": "json_schema",
            "json_schema": {"name": "s", "schema": {"type": "object"}},
        },
    ):
        req = ChatCompletionRequest.model_validate(
            {
                "model": "plain-model",
                "messages": [{"role": "user", "content": "hi"}],
                "response_format": rf,
            }
        )
        with pytest.raises(ResponseFormatNotSupportedError) as exc_info:
            adapter.build_request(req, model, api_key=None)
        assert exc_info.value.http_status == 400
        assert exc_info.value.code == "response_format_not_supported"
        assert exc_info.value.param == "response_format"


def test_adp04_unsupported_model_allows_text_response_format() -> None:
    """ADP-04: model with json_schema=False still accepts response_format.type='text'."""
    model = _make_model(model_id="plain-model", json_schema=False)
    adapter = OpenAICompatibleAdapter()
    req = ChatCompletionRequest.model_validate(
        {
            "model": "plain-model",
            "messages": [{"role": "user", "content": "hi"}],
            "response_format": {"type": "text"},
        }
    )

    upstream = adapter.build_request(req, model, api_key=None)
    assert upstream.json_body["response_format"] == {"type": "text"}


def test_adp04_vllm_default_passthrough_json_schema() -> None:
    """ADP-04: default vLLM mode preserves OpenAI response_format with 'schema' key."""
    model = _make_model(model_id="llama-3-8b", provider=ProviderType.VLLM, json_schema=True)
    adapter = OpenAICompatibleAdapter(
        structured_output_config=StructuredOutputConfig(
            validate_output=False,
            vllm_guided_decoding_mode="response_format",
        )
    )

    upstream = adapter.build_request(_schema_request("llama-3-8b"), model, api_key=None)
    assert "guided_json" not in upstream.json_body
    rf: dict[str, Any] = upstream.json_body["response_format"]
    assert rf["type"] == "json_schema"
    assert rf["json_schema"]["name"] == "person_info"
    assert rf["json_schema"]["schema"] == {
        "type": "object",
        "properties": {"name": {"type": "string"}},
        "required": ["name"],
    }
    assert rf["json_schema"]["strict"] is True


def test_adp04_openai_compat_passthrough_json_object() -> None:
    """ADP-04: cloud OpenAI-compatible provider (DeepSeek) passes through json_object unchanged."""
    model = _make_model(model_id="deepseek-chat", provider=ProviderType.DEEPSEEK, json_schema=True)
    adapter = OpenAICompatibleAdapter(
        structured_output_config=StructuredOutputConfig(
            vllm_guided_decoding_mode="guided_json",
        )
    )
    req = ChatCompletionRequest.model_validate(
        {
            "model": "deepseek-chat",
            "messages": [{"role": "user", "content": "Return JSON"}],
            "response_format": {"type": "json_object"},
        }
    )

    upstream = adapter.build_request(req, model, api_key="sk-test")
    assert upstream.json_body["response_format"] == {"type": "json_object"}
    assert "guided_json" not in upstream.json_body


def test_adp04_vllm_guided_json_mode_maps_schema() -> None:
    """ADP-04: vLLM guided_json mode maps json_schema.schema to top-level guided_json."""
    model = _make_model(model_id="llama-3-8b", provider=ProviderType.VLLM, json_schema=True)
    adapter = OpenAICompatibleAdapter(
        structured_output_config=StructuredOutputConfig(
            validate_output=False,
            vllm_guided_decoding_mode="guided_json",
        )
    )

    upstream = adapter.build_request(_schema_request("llama-3-8b"), model, api_key=None)
    assert "response_format" not in upstream.json_body
    assert upstream.json_body["guided_json"] == {
        "type": "object",
        "properties": {"name": {"type": "string"}},
        "required": ["name"],
    }
