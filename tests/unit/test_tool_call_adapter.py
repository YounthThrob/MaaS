"""Unit tests for ToolCallAdapter validation, normalization, and Prompt JSON fallback (ADP-03)."""

import json
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from maas_gateway.core.errors import ToolsNotSupportedError, UpstreamError
from maas_gateway.modules.adapters.schemas import ChatCompletionRequest
from maas_gateway.modules.adapters.tools import ToolCallAdapter
from maas_gateway.modules.registry import (
    ComplianceLevel,
    DeploymentType,
    ModelCapabilities,
    ModelRecord,
    ProviderType,
)

SAMPLE_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "get_weather",
            "description": "Get weather for a city",
            "parameters": {
                "type": "object",
                "properties": {"city": {"type": "string"}},
                "required": ["city"],
            },
        },
    }
]


def _model(*, tool_calling: bool = True) -> ModelRecord:
    return ModelRecord(
        model_id="qwen-14b-private",
        provider=ProviderType.VLLM,
        upstream_model="Qwen2.5-14B-Instruct-AWQ",
        api_base="http://127.0.0.1:8000/v1",
        context_window=8192,
        max_output_tokens=4096,
        capabilities=ModelCapabilities(tool_calling=tool_calling),
        quality_tier=4,
        baseline_ttft_ms=350,
        input_price_per_1m=Decimal("0"),
        output_price_per_1m=Decimal("0"),
        deployment_region="cn-xinjiang-private",
        deployment_type=DeploymentType.PRIVATE_GPU,
        compliance_level=ComplianceLevel.L3_CONFIDENTIAL,
    )


def _request_with_tools(tool_choice: Any = "auto") -> ChatCompletionRequest:  # Any: tool_choice
    return ChatCompletionRequest.model_validate(
        {
            "model": "qwen-14b-private",
            "messages": [{"role": "user", "content": "Weather in Beijing?"}],
            "tools": SAMPLE_TOOLS,
            "tool_choice": tool_choice,
        }
    )


def test_adp03_tools_not_supported_returns_400() -> None:
    """ADP-03: Model with tool_calling=False raises 400 tools_not_supported in error mode."""
    adapter = ToolCallAdapter()
    with pytest.raises(ToolsNotSupportedError) as exc_info:
        adapter.prepare_request(
            _request_with_tools(),
            _model(tool_calling=False),
            fallback_mode="error",
        )
    assert exc_info.value.http_status == 400
    assert exc_info.value.error_type == "invalid_request_error"
    assert exc_info.value.code == "tools_not_supported"


def test_adp03_invalid_tools_format_returns_400() -> None:
    """ADP-03: Tools missing function.name or with non-function type fail schema validation."""
    with pytest.raises(ValidationError):
        ChatCompletionRequest.model_validate(
            {
                "model": "qwen-14b-private",
                "messages": [{"role": "user", "content": "hi"}],
                "tools": [{"type": "function", "function": {"description": "missing name"}}],
            }
        )
    with pytest.raises(ValidationError):
        ChatCompletionRequest.model_validate(
            {
                "model": "qwen-14b-private",
                "messages": [{"role": "user", "content": "hi"}],
                "tools": [{"type": "code_interpreter", "function": {"name": "run"}}],
            }
        )


def test_adp03_native_tools_and_tool_choice_passthrough() -> None:
    """ADP-03: Model with tool_calling=True passes tools & tool_choice through natively."""
    adapter = ToolCallAdapter()
    prep = adapter.prepare_request(_request_with_tools("auto"), _model(tool_calling=True))
    assert prep.include_native_tools is True
    assert prep.fallback_active is False
    assert prep.fallback_prompt is None


def test_adp03_normalize_tool_calls_id_and_dict_arguments() -> None:
    """ADP-03: Generate call_ id, serialize dict args to JSON, and set finish_reason."""
    adapter = ToolCallAdapter()
    raw = {
        "id": "chatcmpl-t1",
        "object": "chat.completion",
        "created": 1700000000,
        "model": "qwen-14b-private",
        "choices": [
            {
                "index": 0,
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "function": {
                                "name": "get_weather",
                                "arguments": {"city": "Beijing"},
                            }
                        }
                    ],
                },
                "finish_reason": "stop",
            }
        ],
    }
    normalized = adapter.normalize_response(raw)
    choice = normalized["choices"][0]
    tc = choice["message"]["tool_calls"][0]
    assert tc["id"].startswith("call_")
    assert tc["type"] == "function"
    assert tc["function"]["name"] == "get_weather"
    assert tc["function"]["arguments"] == '{"city":"Beijing"}'
    assert choice["finish_reason"] == "tool_calls"


@pytest.mark.parametrize(
    "bad_call",
    [
        {"id": "call_1", "type": "function", "function": {"name": "f", "arguments": "{invalid"}},
        {"id": "call_2", "type": "function", "function": {"arguments": "{}"}},
        {"id": "call_3", "type": "invalid_type", "function": {"name": "f", "arguments": "{}"}},
    ],
)
def test_adp03_malformed_tool_call_arguments_returns_502(
    bad_call: dict[str, Any],  # Any: malformed upstream tool call fixtures
) -> None:
    """ADP-03: Malformed tool_calls JSON or missing function.name maps to 502 upstream_error."""
    adapter = ToolCallAdapter()
    raw = {
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": None, "tool_calls": [bad_call]},
                "finish_reason": "tool_calls",
            }
        ]
    }
    with pytest.raises(UpstreamError) as exc_info:
        adapter.normalize_response(raw)
    assert exc_info.value.http_status == 502
    assert exc_info.value.code == "upstream_error"


def test_adp03_prompt_json_fallback_parses_tool_calls() -> None:
    """ADP-03: Prompt JSON fallback builds instruction and parses JSON tool_calls response."""
    adapter = ToolCallAdapter()
    prep = adapter.prepare_request(
        _request_with_tools(),
        _model(tool_calling=False),
        fallback_mode="prompt_json",
    )
    assert prep.include_native_tools is False
    assert prep.fallback_active is True
    assert prep.fallback_prompt is not None and "get_weather" in prep.fallback_prompt

    raw = {
        "choices": [
            {
                "index": 0,
                "message": {
                    "role": "assistant",
                    "content": (
                        "```json\n"
                        '{"tool_calls":[{"name":"get_weather","arguments":{"city":"Urumqi"}}]}'
                        "\n```"
                    ),
                },
                "finish_reason": "stop",
            }
        ]
    }
    normalized = adapter.normalize_response(raw, fallback_active=True)
    choice = normalized["choices"][0]
    assert choice["finish_reason"] == "tool_calls"
    assert choice["message"]["content"] is None
    tc = choice["message"]["tool_calls"][0]
    assert tc["id"].startswith("call_")
    assert tc["function"]["name"] == "get_weather"
    assert json.loads(tc["function"]["arguments"]) == {"city": "Urumqi"}


def test_adp03_prompt_json_fallback_returns_plain_text() -> None:
    """ADP-03: Prompt JSON fallback preserves plain text answer when model does not invoke tools."""
    adapter = ToolCallAdapter()
    raw = {
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": "当前无需调用任何工具。"},
                "finish_reason": "stop",
            }
        ]
    }
    normalized = adapter.normalize_response(raw, fallback_active=True)
    choice = normalized["choices"][0]
    assert choice["message"]["content"] == "当前无需调用任何工具。"
    assert "tool_calls" not in choice["message"]
    assert choice["finish_reason"] == "stop"
