"""Unit tests for ChatPipeline.stream_complete (ADP-06, NFR-Streaming)."""

import json
from collections.abc import AsyncIterator
from decimal import Decimal
from typing import Any

import httpx
import pytest
import respx

from maas_gateway.core.clock import SystemClock
from maas_gateway.core.errors import StreamingNotSupportedError
from maas_gateway.modules.adapters import (
    AdapterService,
    ChatCompletionRequest,
    ChatMessage,
    StreamUsageSummary,
)
from maas_gateway.modules.gateway import AuthContext
from maas_gateway.modules.gateway import ComplianceLevel as GwComplianceLevel
from maas_gateway.modules.registry import (
    ComplianceLevel,
    DeploymentType,
    ModelCapabilities,
    ModelRecord,
    ProviderType,
    RegistryService,
)
from maas_gateway.pipeline import ChatPipeline

UPSTREAM_URL = "http://127.0.0.1:8000/v1/chat/completions"


def _make_model(model_id: str = "qwen-14b-private", *, streaming: bool = True) -> ModelRecord:
    return ModelRecord(
        model_id=model_id,
        provider=ProviderType.VLLM,
        upstream_model="Qwen2.5-14B-Instruct-AWQ",
        api_base="http://127.0.0.1:8000/v1",
        context_window=8192,
        max_output_tokens=4096,
        capabilities=ModelCapabilities(streaming=streaming),
        quality_tier=4,
        baseline_ttft_ms=350,
        input_price_per_1m=Decimal("0"),
        output_price_per_1m=Decimal("0"),
        deployment_region="cn-xinjiang-private",
        deployment_type=DeploymentType.PRIVATE_GPU,
        compliance_level=ComplianceLevel.L3_CONFIDENTIAL,
    )


def _auth() -> AuthContext:
    return AuthContext(
        tenant_id="ten_1",
        cost_center_id="cc_1",
        key_id="key_1",
        allowed_models=("*",),
        max_compliance_level=GwComplianceLevel.L3_CONFIDENTIAL,
    )


def _req(model: str = "qwen-14b-private") -> ChatCompletionRequest:
    return ChatCompletionRequest(
        model=model,
        messages=[ChatMessage(role="user", content="Tell me a short story.")],
        stream=True,
    )


def _chunk_sse(content: str) -> bytes:
    payload = {
        "id": "chatcmpl-stream-1",
        "object": "chat.completion.chunk",
        "created": 1700000000,
        "model": "Qwen2.5-14B-Instruct-AWQ",
        "choices": [{"index": 0, "delta": {"content": content}, "finish_reason": None}],
    }
    return f"data: {json.dumps(payload)}\n\n".encode()


class _TrackingAsyncStream(httpx.AsyncByteStream):
    """Custom async byte stream that records emitted chunks and aclose() calls."""

    def __init__(self, chunks: list[bytes], *, fail_after: int | None = None) -> None:
        self._chunks = chunks
        self._fail_after = fail_after
        self.emitted = 0
        self.closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for idx, chunk in enumerate(self._chunks):
            if self._fail_after is not None and idx >= self._fail_after:
                raise httpx.ReadError("upstream socket dropped")
            self.emitted += 1
            yield chunk

    async def aclose(self) -> None:
        self.closed = True


async def test_adp06_model_without_streaming_returns_400() -> None:
    """ADP-06: Model with capabilities.streaming=False raises 400 without calling upstream."""
    with respx.mock(assert_all_called=False) as router:
        route = router.post(UPSTREAM_URL).mock(return_value=httpx.Response(200))
        async with httpx.AsyncClient() as client:
            dummy_sf: Any = None  # Any: snapshot-only unit test
            registry = RegistryService(dummy_sf, SystemClock())
            registry._replace_snapshot([_make_model("batch-only-model", streaming=False)])
            pipeline = ChatPipeline(registry, AdapterService(), client)

            with pytest.raises(StreamingNotSupportedError) as exc_info:
                await pipeline.stream_complete(_req("batch-only-model"), _auth())

        assert exc_info.value.http_status == 400
        assert exc_info.value.code == "streaming_not_supported"
        assert not route.called


async def test_nfr_streaming_client_disconnect_closes_upstream() -> None:
    """NFR-Streaming: Client disconnect stops consuming upstream and unconditionally acloses it."""
    upstream_stream = _TrackingAsyncStream(
        [
            _chunk_sse("tok1 "),
            _chunk_sse("tok2 "),
            _chunk_sse("tok3 "),
            _chunk_sse("tok4 "),
            b"data: [DONE]\n\n",
        ]
    )
    summaries: list[StreamUsageSummary] = []
    seen_frames = 0

    async def _is_disconnected() -> bool:
        return seen_frames >= 2

    with respx.mock as router:
        router.post(UPSTREAM_URL).mock(
            return_value=httpx.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                stream=upstream_stream,
            )
        )
        async with httpx.AsyncClient() as client:
            dummy_sf: Any = None  # Any: snapshot-only unit test
            registry = RegistryService(dummy_sf, SystemClock())
            registry._replace_snapshot([_make_model()])
            pipeline = ChatPipeline(registry, AdapterService(), client)

            result = await pipeline.stream_complete(
                _req(),
                _auth(),
                is_disconnected=_is_disconnected,
                on_complete=summaries.append,
            )
            received: list[str] = []
            async for frame in result.stream:
                received.append(frame)
                seen_frames += 1

    assert len(received) == 2
    assert upstream_stream.closed is True
    assert upstream_stream.emitted < 5
    assert len(summaries) == 1
    assert summaries[0].is_estimated is True
    assert summaries[0].completion_tokens > 0


async def test_adp06_mid_stream_upstream_error_emits_sse_error_and_closes() -> None:
    """ADP-06: Mid-stream upstream ReadError emits SSE error frame and closes upstream stream."""
    upstream_stream = _TrackingAsyncStream(
        [_chunk_sse("first "), _chunk_sse("never-reached")],
        fail_after=1,
    )
    summaries: list[StreamUsageSummary] = []

    with respx.mock as router:
        router.post(UPSTREAM_URL).mock(
            return_value=httpx.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                stream=upstream_stream,
            )
        )
        async with httpx.AsyncClient() as client:
            dummy_sf: Any = None  # Any: snapshot-only unit test
            registry = RegistryService(dummy_sf, SystemClock())
            registry._replace_snapshot([_make_model()])
            pipeline = ChatPipeline(registry, AdapterService(), client)

            result = await pipeline.stream_complete(_req(), _auth(), on_complete=summaries.append)
            frames = [frame async for frame in result.stream]

    assert len(frames) == 2
    assert upstream_stream.closed is True
    err_payload = json.loads(frames[1][len("data: ") :].strip())
    assert err_payload["error"]["type"] == "api_error"
    assert err_payload["error"]["code"] == "upstream_error"
    assert len(summaries) == 1
    assert summaries[0].is_estimated is True
