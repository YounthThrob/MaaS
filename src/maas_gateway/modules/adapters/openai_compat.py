"""OpenAI-compatible adapter for vLLM, SGLang, OpenAI, DeepSeek, and compatible upstreams."""

from typing import Any

from pydantic import ValidationError

from maas_gateway.core.errors import UpstreamError
from maas_gateway.modules.adapters.schemas import (
    ChatCompletionRequest,
    ChatCompletionResponse,
    UpstreamRequest,
)
from maas_gateway.modules.registry import ModelRecord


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
        body["stream"] = False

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
