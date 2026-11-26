"""Pluggable ChatAdapter protocol for upstream model protocol translation (ADP-01)."""

from typing import Any, Protocol

from maas_gateway.modules.adapters.reasoning import ReasoningStreamParser
from maas_gateway.modules.adapters.schemas import (
    AdapterContext,
    ChatCompletionRequest,
    ChatCompletionResponse,
    NormalizedStreamChunk,
    UpstreamRequest,
)
from maas_gateway.modules.registry import ModelRecord


class ChatAdapter(Protocol):
    """Protocol implemented by every provider/model chat adapter."""

    def build_request(
        self,
        request: ChatCompletionRequest,
        model: ModelRecord,
        api_key: str | None,
        *,
        context: AdapterContext | None = None,
    ) -> UpstreamRequest:
        """Translate a gateway chat request into an upstream HTTP request."""
        ...

    def parse_response(
        self,
        raw_body: dict[str, Any],  # Any: raw JSON object from upstream
        model: ModelRecord,
        *,
        context: AdapterContext | None = None,
        request: ChatCompletionRequest | None = None,
    ) -> ChatCompletionResponse:
        """Normalize an upstream JSON response into OpenAI ChatCompletionResponse."""
        ...

    def normalize_stream_chunk(
        self,
        raw_data: str,
        model: ModelRecord,
        *,
        reasoning_parser: ReasoningStreamParser | None = None,
    ) -> NormalizedStreamChunk:
        """Normalize a single upstream SSE data payload into a downstream SSE frame."""
        ...
