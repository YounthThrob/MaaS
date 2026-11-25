"""Prompt & Tool Adapter module public exports (prompt-tool-adapter)."""

from maas_gateway.modules.adapters.base import ChatAdapter
from maas_gateway.modules.adapters.openai_compat import OpenAICompatibleAdapter
from maas_gateway.modules.adapters.schemas import (
    ChatChoice,
    ChatCompletionRequest,
    ChatCompletionResponse,
    ChatMessage,
    NormalizedStreamChunk,
    StreamUsageSummary,
    UpstreamRequest,
    UsageInfo,
)
from maas_gateway.modules.adapters.service import AdapterService

__all__ = [
    "AdapterService",
    "ChatAdapter",
    "ChatChoice",
    "ChatCompletionRequest",
    "ChatCompletionResponse",
    "ChatMessage",
    "NormalizedStreamChunk",
    "OpenAICompatibleAdapter",
    "StreamUsageSummary",
    "UpstreamRequest",
    "UsageInfo",
]
