"""Unit tests for OpenAICompatibleAdapter streaming request/chunk normalization (ADP-06)."""

import json
from decimal import Decimal

from maas_gateway.modules.adapters import (
    AdapterService,
    ChatCompletionRequest,
    ChatMessage,
)
from maas_gateway.modules.adapters.streaming import estimate_tokens_from_char_count
from maas_gateway.modules.registry import (
    ComplianceLevel,
    DeploymentType,
    ModelCapabilities,
    ModelRecord,
    ProviderType,
)


def _model() -> ModelRecord:
    return ModelRecord(
        model_id="qwen-14b-private",
        provider=ProviderType.VLLM,
        upstream_model="Qwen2.5-14B-Instruct-AWQ",
        api_base="http://127.0.0.1:8000/v1",
        context_window=8192,
        max_output_tokens=4096,
        capabilities=ModelCapabilities(streaming=True),
        quality_tier=4,
        baseline_ttft_ms=350,
        input_price_per_1m=Decimal("0"),
        output_price_per_1m=Decimal("0"),
        deployment_region="cn-xinjiang-private",
        deployment_type=DeploymentType.PRIVATE_GPU,
        compliance_level=ComplianceLevel.L3_CONFIDENTIAL,
    )


def test_adp06_injects_stream_options_include_usage() -> None:
    """ADP-06: stream=True automatically injects stream_options.include_usage=True."""
    adapter = AdapterService().get_adapter("vllm")
    req = ChatCompletionRequest(
        model="qwen-14b-private",
        messages=[ChatMessage(role="user", content="Hi")],
        stream=True,
    )
    upstream = adapter.build_request(req, _model(), api_key=None)
    assert upstream.json_body["stream"] is True
    assert upstream.json_body["stream_options"] == {"include_usage": True}


def test_adp06_preserves_existing_stream_options_fields() -> None:
    """ADP-06: Existing stream_options fields are preserved while enforcing include_usage=True."""
    adapter = AdapterService().get_adapter("vllm")
    req = ChatCompletionRequest(
        model="qwen-14b-private",
        messages=[ChatMessage(role="user", content="Hi")],
        stream=True,
        stream_options={"continuous_usage_stats": False},
    )
    upstream = adapter.build_request(req, _model(), api_key=None)
    assert upstream.json_body["stream_options"] == {
        "continuous_usage_stats": False,
        "include_usage": True,
    }


def test_adp06_missing_usage_estimates_tokens() -> None:
    """ADP-06: Chunks rewrite model_id, count delta chars, and estimate tokens when usage absent."""
    adapter = AdapterService().get_adapter("vllm")
    model = _model()

    c1 = adapter.normalize_stream_chunk(
        json.dumps(
            {
                "id": "chatcmpl-s1",
                "object": "chat.completion.chunk",
                "created": 1700000000,
                "model": "Qwen2.5-14B-Instruct-AWQ",
                "choices": [{"index": 0, "delta": {"content": "Hello "}, "finish_reason": None}],
            }
        ),
        model,
    )
    c2 = adapter.normalize_stream_chunk(
        json.dumps(
            {
                "id": "chatcmpl-s1",
                "object": "chat.completion.chunk",
                "created": 1700000000,
                "model": "Qwen2.5-14B-Instruct-AWQ",
                "choices": [{"index": 0, "delta": {"content": "world!"}, "finish_reason": "stop"}],
            }
        ),
        model,
    )
    done = adapter.normalize_stream_chunk("[DONE]", model)

    assert json.loads(c1.sse_frame[len("data: ") :].strip())["model"] == "qwen-14b-private"
    assert c1.usage is None and c2.usage is None
    assert estimate_tokens_from_char_count(c1.delta_chars + c2.delta_chars) == 3
    assert done.is_done is True
    assert done.sse_frame == "data: [DONE]\n\n"
