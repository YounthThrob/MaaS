"""Unit tests for non-streaming structured output JSON validation (ADP-04)."""

from datetime import datetime, timezone
from typing import Any

import pytest

from maas_gateway.core.errors import InvalidStructuredOutputError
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


def _make_model() -> ModelRecord:
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return ModelRecord(
        model_id="llama-3-8b",
        provider=ProviderType.VLLM,
        upstream_model="llama-3-8b",
        api_base="http://vllm.local:8000/v1",
        context_window=8192,
        max_output_tokens=4096,
        capabilities=ModelCapabilities(
            streaming=True,
            tool_calling=True,
            json_schema=True,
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


def _json_object_request() -> ChatCompletionRequest:
    return ChatCompletionRequest.model_validate(
        {
            "model": "llama-3-8b",
            "messages": [{"role": "user", "content": "Return JSON object"}],
            "response_format": {"type": "json_object"},
        }
    )


def _raw_response(
    *,
    content: str | None = '{"name":"Alice"}',
    finish_reason: str = "stop",
    tool_calls: list[dict[str, Any]] | None = None,
    refusal: str | None = None,
) -> dict[str, Any]:
    message: dict[str, Any] = {"role": "assistant", "content": content}
    if tool_calls is not None:
        message["tool_calls"] = tool_calls
    if refusal is not None:
        message["refusal"] = refusal
    return {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "created": 1730000000,
        "model": "llama-3-8b",
        "choices": [
            {
                "index": 0,
                "message": message,
                "finish_reason": finish_reason,
            }
        ],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }


def test_adp04_output_validation_passes_valid_json() -> None:
    """ADP-04: valid JSON object passes output validation when enabled."""
    adapter = OpenAICompatibleAdapter(
        structured_output_config=StructuredOutputConfig(validate_output=True)
    )
    resp = adapter.parse_response(
        _raw_response(content='{"name":"Alice","age":30}'),
        _make_model(),
        request=_json_object_request(),
    )
    assert resp.choices[0].message.content == '{"name":"Alice","age":30}'


@pytest.mark.parametrize(
    "bad_content",
    [
        "not valid json at all",
        "[1, 2, 3]",
        "",
        None,
    ],
)
def test_adp04_output_validation_rejects_invalid_json_with_502(bad_content: str | None) -> None:
    """ADP-04: malformed or non-object JSON triggers 502 invalid_structured_output."""
    adapter = OpenAICompatibleAdapter(
        structured_output_config=StructuredOutputConfig(validate_output=True)
    )
    with pytest.raises(InvalidStructuredOutputError) as exc_info:
        adapter.parse_response(
            _raw_response(content=bad_content),
            _make_model(),
            request=_json_object_request(),
        )
    assert exc_info.value.http_status == 502
    assert exc_info.value.error_type == "api_error"
    assert exc_info.value.code == "invalid_structured_output"


def test_adp04_output_validation_disabled_passes_through_raw_output() -> None:
    """ADP-04: when validate_output=False (default), invalid JSON is passed through untouched."""
    adapter = OpenAICompatibleAdapter(
        structured_output_config=StructuredOutputConfig(validate_output=False)
    )
    resp = adapter.parse_response(
        _raw_response(content="plain non-json text"),
        _make_model(),
        request=_json_object_request(),
    )
    assert resp.choices[0].message.content == "plain non-json text"


def test_adp04_output_validation_skips_tool_calls_and_refusal() -> None:
    """ADP-04: tool_calls choices and refusal messages bypass JSON content validation."""
    adapter = OpenAICompatibleAdapter(
        structured_output_config=StructuredOutputConfig(validate_output=True)
    )
    model = _make_model()
    req = _json_object_request()

    tool_resp = adapter.parse_response(
        _raw_response(
            content=None,
            finish_reason="tool_calls",
            tool_calls=[
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {"name": "get_weather", "arguments": '{"city":"Beijing"}'},
                }
            ],
        ),
        model,
        request=req,
    )
    assert tool_resp.choices[0].finish_reason == "tool_calls"

    refusal_resp = adapter.parse_response(
        _raw_response(
            content=None,
            finish_reason="stop",
            refusal="I cannot assist with that request.",
        ),
        model,
        request=req,
    )
    assert refusal_resp.choices[0].message.refusal == "I cannot assist with that request."
