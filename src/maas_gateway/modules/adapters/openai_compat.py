"""OpenAI-compatible adapter for vLLM, SGLang, OpenAI, DeepSeek, and compatible upstreams."""

import json
from typing import Any

from pydantic import ValidationError

from maas_gateway.core.errors import UpstreamError
from maas_gateway.core.logging import get_logger
from maas_gateway.modules.adapters.schemas import (
    ChatCompletionRequest,
    ChatCompletionResponse,
    NormalizedStreamChunk,
    UpstreamRequest,
    UsageInfo,
)
from maas_gateway.modules.adapters.streaming import encode_sse_data
from maas_gateway.modules.registry import ModelRecord

_logger = get_logger("maas_gateway.adapters.openai_compat")


class OpenAICompatibleAdapter:
    """Stateless adapter for OpenAI-compatible /v1/chat/completions endpoints."""

    def build_request(
        self,
        request: ChatCompletionRequest,
        model: ModelRecord,
        api_key: str | None,
    ) -> UpstreamRequest:
        """Build upstream POST /v1/chat/completions payload replacing model with upstream_model."""
        base = model.api_base.rstrip("/")
        url = f"{base}/chat/completions" if base.endswith("/v1") else f"{base}/v1/chat/completions"

        headers: dict[str, str] = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        body = request.model_dump(exclude_none=True)
        body["model"] = model.upstream_model
        body["stream"] = request.stream
        if request.stream:
            stream_options = dict(request.stream_options) if request.stream_options else {}
            stream_options["include_usage"] = True
            body["stream_options"] = stream_options

        return UpstreamRequest(url=url, headers=headers, json_body=body)

    def parse_response(
        self,
        raw_body: dict[str, Any],  # Any: raw JSON object from upstream
        model: ModelRecord,
    ) -> ChatCompletionResponse:
        """Validate upstream response and normalize the model field back to gateway model_id."""
        normalized = dict(raw_body)
        normalized["model"] = model.model_id
        try:
            return ChatCompletionResponse.model_validate(normalized)
        except ValidationError as exc:
            raise UpstreamError("Invalid response payload from upstream") from exc

    def normalize_stream_chunk(
        self,
        raw_data: str,
        model: ModelRecord,
    ) -> NormalizedStreamChunk:
        """Normalize an SSE data payload: rewrite model_id, extract usage & delta char count."""
        stripped = raw_data.strip()
        if stripped == "[DONE]":
            return NormalizedStreamChunk(
                sse_frame=encode_sse_data("[DONE]"),
                is_done=True,
            )

        try:
            payload = json.loads(stripped)
        except ValueError:
            _logger.warning("upstream_non_json_sse_chunk", model_id=model.model_id)
            return NormalizedStreamChunk(sse_frame=encode_sse_data(raw_data))

        if not isinstance(payload, dict):
            return NormalizedStreamChunk(sse_frame=encode_sse_data(raw_data))

        payload["model"] = model.model_id

        usage: UsageInfo | None = None
        raw_usage = payload.get("usage")
        if isinstance(raw_usage, dict):
            try:
                usage = UsageInfo.model_validate(raw_usage)
            except ValidationError:
                usage = None

        delta_chars = 0
        choices = payload.get("choices")
        if isinstance(choices, list):
            for choice in choices:
                if not isinstance(choice, dict):
                    continue
                delta = choice.get("delta")
                if not isinstance(delta, dict):
                    continue
                content = delta.get("content")
                if isinstance(content, str):
                    delta_chars += len(content)
                reasoning = delta.get("reasoning_content")
                if isinstance(reasoning, str):
                    delta_chars += len(reasoning)

        serialized = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
        return NormalizedStreamChunk(
            sse_frame=encode_sse_data(serialized),
            usage=usage,
            delta_chars=delta_chars,
        )
